from flask import Flask, render_template, request, redirect, url_for, session, jsonify
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash
from playwright.sync_api import sync_playwright
from datetime import datetime
import os
import re

app = Flask(__name__)
app.secret_key = 'clave_secreta_sena_ctpi'

# Credenciales de acceso a SOFIA Plus (puedes sobrescribirlas con variables de entorno)
SOFIA_USUARIO = os.getenv("SOFIA_USUARIO", "34567979")
SOFIA_PASSWORD = os.getenv("SOFIA_PASSWORD", "12345678910111Aj$")


def obtener_conexion():
    conexion = sqlite3.connect("sgfc_database.db")
    conexion.row_factory = sqlite3.Row
    return conexion


def inicializar_db():
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tipo_documento TEXT,
            numero_documento TEXT UNIQUE,
            nombres_apellidos TEXT,
            correo TEXT UNIQUE,
            celular TEXT,
            tipo_vinculo_laboral TEXT,
            password_hash TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS formaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER,
            codigo_programa TEXT,
            programa TEXT,
            version TEXT,
            duracion TEXT,
            ficha TEXT,
            jornada TEXT,
            empresa TEXT,
            empresa_nit TEXT,
            estado TEXT DEFAULT 'programada',
            FOREIGN KEY (usuario_id) REFERENCES usuarios (id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS empresas_sofia (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            razon_social TEXT UNIQUE NOT NULL,
            sucursal TEXT DEFAULT '',
            funcionario TEXT DEFAULT '',
            actualizado_en TEXT
        )
    """)

    # Migración segura si la tabla formaciones ya existía sin columnas de empresa
    cursor.execute("PRAGMA table_info(formaciones)")
    columnas_existentes = {fila["name"] for fila in cursor.fetchall()}
    if "empresa" not in columnas_existentes:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN empresa TEXT")
    if "empresa_nit" not in columnas_existentes:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN empresa_nit TEXT")

    # Migración segura para roles y coordinación/jefe inmediato en usuarios
    cursor.execute("PRAGMA table_info(usuarios)")
    cols_usuarios = {fila["name"] for fila in cursor.fetchall()}
    if "rol" not in cols_usuarios:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN rol TEXT DEFAULT 'instructor'")
    if "jefe_inmediato" not in cols_usuarios:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN jefe_inmediato TEXT DEFAULT ''")
    if "coordinacion_asignada" not in cols_usuarios:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN coordinacion_asignada TEXT DEFAULT ''")

    # Migración segura para coordinación / jefe inmediato en formaciones (solicitudes)
    cursor.execute("PRAGMA table_info(formaciones)")
    cols_formaciones = {fila["name"] for fila in cursor.fetchall()}
    if "coordinacion" not in cols_formaciones:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN coordinacion TEXT DEFAULT ''")
    if "jefe_inmediato" not in cols_formaciones:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN jefe_inmediato TEXT DEFAULT ''")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS parametros_sistema (
            clave TEXT PRIMARY KEY,
            valor TEXT NOT NULL,
            actualizado_por INTEGER,
            actualizado_en TEXT
        )
    """)
    cursor.execute("""
        INSERT OR IGNORE INTO parametros_sistema (clave, valor)
        VALUES ('permitir_programa_especial', '0')
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS cronograma (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            formacion_id INTEGER,
            fecha TEXT,
            hora_inicio TEXT,
            hora_fin TEXT,
            horas_sesion REAL,
            FOREIGN KEY (formacion_id) REFERENCES formaciones (id) ON DELETE CASCADE
        )
    """)
    conexion.commit()
    conexion.close()


inicializar_db()


def iniciar_sesion_sofiaplus(page, rol_label):
    print(f"[SOFIA LOGIN] Enviando usuario='{SOFIA_USUARIO}' y clave='{SOFIA_PASSWORD}' (longitud: {len(SOFIA_PASSWORD)})")
    page.goto("http://senasofiaplus.edu.co/sofia-public/", wait_until="domcontentloaded")
    frame = page.frame_locator("iframe")

    input_usuario = frame.locator('input[name="ingreso"]')
    input_pass = frame.locator('input[name="josso_password"]')
    input_usuario.wait_for(state="visible", timeout=15000)

    input_usuario.fill(SOFIA_USUARIO)
    input_pass.fill(SOFIA_PASSWORD)
    frame.locator('button:has-text("INGRESAR"), input[value="Ingresar"]').click()

    page.wait_for_load_state('networkidle')

    # Intentar seleccionar rol en page o dentro del iframe si aplica
    try:
        selector_rol = page.locator('#seleccionRol\\:roles')
        selector_rol.wait_for(state="visible", timeout=15000)
        selector_rol.select_option(label=rol_label)
        page.evaluate("document.querySelector('#seleccionRol\\\\:roles').dispatchEvent(new Event('change', { bubbles: true }))")
    except Exception:
        selector_rol_frame = frame.locator('select[id$=":roles"]')
        selector_rol_frame.wait_for(state="visible", timeout=15000)
        selector_rol_frame.select_option(label=rol_label)

    page.wait_for_load_state('networkidle')


def cambiar_a_promocion_y_planeacion(page):
    """Cambia al rol 'Promoción y Rel. Corp.' (value='19') y navega hasta 'Registrar Solicitudes de Empresas'."""
    print("[SOFIA EMPRESAS] Cambiando al rol 'Promoción y Rel. Corp.'...")
    selector_rol = 'select#seleccionRol\\:roles, select[name="seleccionRol:roles"]'
    try:
        rol_loc = page.locator(selector_rol).first
        rol_loc.wait_for(state="visible", timeout=10000)
        rol_loc.select_option(value="19")
        page.evaluate("""() => {
            const sel = document.getElementById('seleccionRol:roles') || document.querySelector('select[name="seleccionRol:roles"]');
            if (sel) {
                sel.value = '19';
                sel.dispatchEvent(new Event('change', { bubbles: true }));
            }
        }""")
    except Exception:
        frame_rol = page.frame_locator('iframe[name="contenido"], iframe').first
        rol_loc = frame_rol.locator(selector_rol).first
        rol_loc.wait_for(state="visible", timeout=10000)
        rol_loc.select_option(value="19")

    page.wait_for_load_state('networkidle')
    page.wait_for_timeout(1500)

    print("[SOFIA EMPRESAS] Desplegando 'Planeación de la Formación'...")
    try:
        menu_planeacion = page.locator(
            '#side-menu a:has-text("Planeación de la Formación"), '
            '#menu_lateral a:has-text("Planeación de la Formación")'
        ).locator("visible=true").first
        menu_planeacion.wait_for(state="visible", timeout=5000)
        menu_planeacion.scroll_into_view_if_needed()
        menu_planeacion.click(force=True)
    except Exception:
        page.evaluate("""() => {
            const nodes = Array.from(document.querySelectorAll('#side-menu a, #menu_lateral a, #side-menu span.menuPrimario'));
            const target = nodes.find(el => el.offsetParent !== null && el.textContent.includes('Planeación de la Formación'));
            if (target) target.click();
        }""")
    page.wait_for_timeout(1000)

    print("[SOFIA EMPRESAS] Abriendo 'Consolidado de Necesidades'...")
    try:
        submenu_consolidado = page.locator(
            '#side-menu a:has-text("Consolidado de Necesidades"), '
            '#menu_lateral a:has-text("Consolidado de Necesidades")'
        ).locator("visible=true").first
        submenu_consolidado.wait_for(state="visible", timeout=3000)
        submenu_consolidado.scroll_into_view_if_needed()
        submenu_consolidado.click(force=True)
    except Exception:
        page.evaluate("""() => {
            const nodes = Array.from(document.querySelectorAll('#side-menu a, #menu_lateral a'));
            const target = nodes.find(el => el.offsetParent !== null && el.textContent.trim().startsWith('Consolidado de Necesidades'));
            if (target) target.click();
        }""")
    page.wait_for_timeout(1000)

    print("[SOFIA EMPRESAS] Pulsando 'Registrar Solicitudes de Empresas'...")
    page.evaluate("""() => {
        const linkById = document.getElementById('85523Opcion');
        if (linkById) {
            linkById.scrollIntoView({ behavior: 'instant', block: 'center' });
            linkById.click();
            return;
        }
        const links = Array.from(document.querySelectorAll('a[href*="crearsolicitudservicio.faces"], a'));
        const match = links.reverse().find(el => el.textContent.includes('Registrar Solicitudes de Empresas'));
        if (match) {
            match.scrollIntoView({ behavior: 'instant', block: 'center' });
            match.click();
        }
    }""")
    page.wait_for_load_state('networkidle')
    page.wait_for_timeout(1500)


# Función de automatización con Playwright para consultar Sofia Plus
def consultar_sofiaplus(codigo_programa):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()

        try:
            iniciar_sesion_sofiaplus(page, "Asesor de Red")

            page.click('#menu_lateral a:has-text("Diseño Curricular")')
            page.click('#menu_lateral ul.nav-second-level a:has(span)')
            page.click('#menu_lateral a:has-text("Administracion de programas")')

            selector_tipo = '[id$="selTipoPrograma"]'
            try:
                page.wait_for_selector(selector_tipo, timeout=5000)
                page.select_option(selector_tipo, value="C")
                page.evaluate(f"document.querySelector('{selector_tipo}').dispatchEvent(new Event('change', {{ bubbles: true }}))")
            except Exception:
                frame_contenido = page.frame_locator('iframe[name="contenido"], iframe[src*="disenocurricular"]')
                frame_contenido.locator(selector_tipo).wait_for(timeout=10000)
                frame_contenido.locator(selector_tipo).select_option("C")

            page.wait_for_load_state('networkidle')

            selector_estado = '[id$="selEstado"]'
            try:
                page.wait_for_selector(selector_estado, timeout=5000)
                page.select_option(selector_estado, value="3")
                page.evaluate(f"document.querySelector('{selector_estado}').dispatchEvent(new Event('change', {{ bubbles: true }}))")
            except Exception:
                frame_contenido.locator(selector_estado).wait_for(timeout=10000)
                frame_contenido.locator(selector_estado).select_option("3")

            page.wait_for_load_state('networkidle')

            selector_nivel = '[id$="selNivelPrograma"]'
            try:
                page.wait_for_selector(selector_nivel, timeout=5000)
                page.select_option(selector_nivel, value="8")
                page.evaluate(f"document.querySelector('{selector_nivel}').dispatchEvent(new Event('change', {{ bubbles: true }}))")
            except Exception:
                frame_contenido.locator(selector_nivel).wait_for(timeout=10000)
                frame_contenido.locator(selector_nivel).select_option("8")

            page.wait_for_load_state('networkidle')

            selector_codigo = '[id$="codigoPrograma"]'
            try:
                page.wait_for_selector(selector_codigo, timeout=5000)
                page.fill(selector_codigo, codigo_programa)
            except Exception:
                frame_contenido.locator(selector_codigo).wait_for(timeout=10000)
                frame_contenido.locator(selector_codigo).fill(codigo_programa)

            selector_boton = '[id$="formAdmin:cmdlnkBuscar"]'
            try:
                page.wait_for_selector(selector_boton, timeout=5000)
                page.click(selector_boton)
            except Exception:
                frame_contenido.locator(selector_boton).wait_for(timeout=10000)
                frame_contenido.locator(selector_boton).click()

            selector_detalle = '[id$="formTabla:dtProgramas:0:clConsultar"]'
            try:
                page.wait_for_selector(selector_detalle, timeout=5000)
                page.click(selector_detalle)
            except Exception:
                frame_contenido.locator(selector_detalle).wait_for(timeout=10000)
                frame_contenido.locator(selector_detalle).click()

            page.wait_for_load_state('networkidle')

            try:
                page.wait_for_selector('[id$="denominacion"]', timeout=10000)
                nombre_val = page.locator('[id$="denominacion"]').inner_text()
                version_val = page.locator('[id$="version"]').inner_text()
                duracion_val = page.locator('[id$="duracionMaximaC"]').inner_text() + " Horas"
            except Exception:
                frame_detalle = page.frame_locator('iframe[name="contenido"]')
                nombre_val = frame_detalle.locator('[id$="denominacion"]').inner_text()
                version_val = frame_detalle.locator('[id$="version"]').inner_text()
                duracion_val = frame_detalle.locator('[id$="duracionMaximaC"]').inner_text() + " Horas"

            info = {
                "nombre": nombre_val.strip(),
                "version": version_val.strip(),
                "duracion": duracion_val.strip()
            }

            browser.close()
            return info

        except Exception as e:
            print(f"Error en la automatización con Playwright: {e}")
            browser.close()
            return None




def resolver_coordinacion_y_jefe(cursor, usuario_id, jefe_extraido=""):
    """Obtiene o asocia el jefe inmediato / coordinación del instructor para que sus solicitudes vayan a ese coordinador."""
    cursor.execute(
        "SELECT id, nombres_apellidos, rol, jefe_inmediato, coordinacion_asignada FROM usuarios WHERE id = ?",
        (usuario_id,)
    )
    usr = cursor.fetchone()
    jefe_actual = (usr["jefe_inmediato"] or "").strip() if usr else ""
    coord_actual = (usr["coordinacion_asignada"] or "").strip() if usr else ""

    jefe_final = (jefe_extraido or "").strip() or jefe_actual
    coord_final = coord_actual or jefe_final

    # Si ya existe un usuario coordinador cuyo nombre coincide con el jefe inmediato, usar su coordinación/nombre canónico
    coordinador_usuario_id = None
    if jefe_final:
        cursor.execute(
            "SELECT id, nombres_apellidos, coordinacion_asignada FROM usuarios WHERE LOWER(TRIM(nombres_apellidos)) = LOWER(TRIM(?))",
            (jefe_final,)
        )
        coord_row = cursor.fetchone()
        if coord_row:
            coordinador_usuario_id = coord_row["id"]
            coord_final = (coord_row["coordinacion_asignada"] or coord_row["nombres_apellidos"] or jefe_final).strip()

    if usuario_id and (jefe_final or coord_final):
        cursor.execute(
            """UPDATE usuarios
               SET jefe_inmediato = COALESCE(NULLIF(?, ''), jefe_inmediato),
                   coordinacion_asignada = COALESCE(NULLIF(?, ''), coordinacion_asignada)
               WHERE id = ?""",
            (jefe_final, coord_final, usuario_id)
        )

    return {
        "jefe_inmediato": jefe_final,
        "coordinacion": coord_final,
        "coordinador_usuario_id": coordinador_usuario_id
    }


# Función de Playwright para verificar cruces de horarios y vigencia de contrato en Sofia Plus
def verificar_cruce_sofiaplus(nuevas_sesiones, usuario_id):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()

        try:
            conexion = obtener_conexion()
            cursor = conexion.cursor()
            cursor.execute("SELECT numero_documento FROM usuarios WHERE id = ?", (usuario_id,))
            usuario_db = cursor.fetchone()
            conexion.close()

            if not usuario_db or not usuario_db['numero_documento']:
                print("Error: No se encontró el número de documento del usuario en la base de datos.")
                browser.close()
                return []

            cedula_instructor = usuario_db['numero_documento'].strip()

            iniciar_sesion_sofiaplus(page, "Gestión Desarrollo Curricular")

            # 1. Nivel 1: Menú principal "Gestión de Ambientes"
            page.locator('#menu_lateral a:has-text("Gestión de Ambientes")').last.click()
            page.wait_for_timeout(500)

            # 2. Nivel 2: Submenú "Gestion Ambientes"
            page.locator('#menu_lateral a:has-text("Gestion Ambientes")').last.click(force=True)
            page.wait_for_timeout(500)

            # 3. Nivel 3: Clic exacto en "Instructores" mediante JavaScript
            page.evaluate("""() => {
                const links = document.querySelectorAll('#menu_lateral ul.nav-third-level li > a');
                for (let link of links) {
                    if (link.textContent.trim() === 'Instructores') {
                        link.click();
                        break;
                    }
                }
            }""")
            page.wait_for_timeout(500)

            # 4. Nivel 4: Clic en la opción final por su URL característica
            page.evaluate("""() => {
                const links = document.querySelectorAll('a[href*="actualizarVigenciaDedicacionInstructores.faces"]');
                if (links.length > 0) {
                    links[links.length - 1].click();
                }
            }""")

            page.wait_for_load_state('networkidle')

            frame_contenido = page.frame_locator('iframe[name="contenido"], iframe[src*="disenocurricular"], iframe[src*="gesambiente"]')

            # 5. Hacer clic en el botón de búsqueda del instructor usando el selector seguro
            selector_pop = 'a[id$="popFuncionario"]'
            try:
                page.wait_for_selector(selector_pop, timeout=5000)
                page.click(selector_pop)
            except Exception:
                frame_contenido.locator(selector_pop).wait_for(timeout=10000)
                frame_contenido.locator(selector_pop).click(force=True)

            page.wait_for_timeout(1500)

            # 6. Buscar el iframe anidado del modal y rellenar la cédula
            selector_doc = 'input[id$="inputIdentificacion"]'
            selector_btn_buscar = 'input[id$="btnSearch"], input[id$="btnsearch"], input[value="Consultar"]'

            frame_modal_encontrado = None
            for f in page.frames:
                try:
                    if f.locator(selector_doc).count() > 0:
                        frame_modal_encontrado = f
                        break
                except Exception:
                    continue

            if frame_modal_encontrado:
                frame_modal_encontrado.locator(selector_doc).fill(cedula_instructor)
                frame_modal_encontrado.locator(selector_btn_buscar).first.click(force=True)
            else:
                frame_modal = frame_contenido.frame_locator('iframe[id*="funcDialog"], iframe[name*="funcDialog"], iframe')
                frame_modal.locator(selector_doc).wait_for(timeout=10000)
                frame_modal.locator(selector_doc).fill(cedula_instructor)
                frame_modal.locator(selector_btn_buscar).first.click(force=True)

            page.wait_for_timeout(2000)

            # 7. Hacer clic en el botón de selección del instructor en la tabla resultante
            selector_seleccionar = 'a[id$=":cmdlnkShow"], img[id$=":imgSelec"]'
            try:
                if frame_modal_encontrado:
                    frame_modal_encontrado.locator(selector_seleccionar).first.click(force=True)
                else:
                    frame_modal.locator(selector_seleccionar).first.click(force=True)
            except Exception:
                page.click(selector_seleccionar)

            page.wait_for_timeout(2000)

            # 7b. Extraer 'Jefe Inmediato*' en la pantalla 'Datos del Instructor' para asociar la coordinación
            jefe_inmediato_detectado = ""
            try:
                jefe_inmediato_detectado = (frame_contenido.evaluate("""() => {
                    const inputs = Array.from(document.querySelectorAll('input[type="text"], input:not([type])'));
                    for (const inp of inputs) {
                        const idOrName = ((inp.id || '') + ' ' + (inp.name || '')).toLowerCase();
                        const rowText = (inp.closest('tr') ? inp.closest('tr').innerText : '').toLowerCase();
                        if (idOrName.includes('jefe') || rowText.includes('jefe inmediato')) {
                            return (inp.value || '').trim();
                        }
                    }
                    // Fallback: buscar etiqueta con texto 'Jefe Inmediato' y leer input/texto cercano
                    const allEls = Array.from(document.querySelectorAll('label, span, td, th'));
                    const lbl = allEls.find(el => (el.textContent || '').trim().toLowerCase().includes('jefe inmediato'));
                    if (lbl) {
                        const tr = lbl.closest('tr');
                        if (tr) {
                            const inp = tr.querySelector('input');
                            if (inp && inp.value && inp.value.trim()) return inp.value.trim();
                            const tds = Array.from(tr.querySelectorAll('td'));
                            for (const td of tds) {
                                const txt = (td.innerText || '').trim();
                                if (txt && !txt.toLowerCase().includes('jefe inmediato') && txt !== '*') {
                                    return txt;
                                }
                            }
                        }
                    }
                    return '';
                }""") or "").strip()
                if jefe_inmediato_detectado:
                    print(f"[SOFIA CRONOGRAMA] Jefe Inmediato detectado: {jefe_inmediato_detectado!r}")
                    con_jefe = obtener_conexion()
                    cur_jefe = con_jefe.cursor()
                    resolver_coordinacion_y_jefe(cur_jefe, usuario_id, jefe_inmediato_detectado)
                    con_jefe.commit()
                    con_jefe.close()
            except Exception as je:
                print(f"[SOFIA CRONOGRAMA] Aviso al extraer Jefe Inmediato: {je}")

            # 8. Hacer clic en el botón "Gestionar Tiempo"
            selector_gestionar_tiempo = 'input[id$="btoCrearContratoAction"], input[value="Gestionar Tiempo"]'
            try:
                frame_contenido.locator(selector_gestionar_tiempo).first.wait_for(timeout=10000)
                frame_contenido.locator(selector_gestionar_tiempo).first.click(force=True)
            except Exception:
                page.locator(selector_gestionar_tiempo).first.wait_for(timeout=10000)
                page.locator(selector_gestionar_tiempo).first.click(force=True)

            page.wait_for_load_state('networkidle')
            page.wait_for_timeout(2000)

            cruces_encontrados = []

            # 9. Ubicar la tabla de contratos dtContratos, saltar a la última hoja y buscar "En Ejecución"
            target_scope = None
            if frame_contenido.locator('table[id$="dtContratos"]').count() > 0:
                target_scope = frame_contenido
            else:
                for f in page.frames:
                    try:
                        if f.locator('table[id$="dtContratos"]').count() > 0:
                            target_scope = f
                            break
                    except Exception:
                        continue

            if not target_scope:
                target_scope = frame_contenido

            tabla_contratos = target_scope.locator('table[id$="dtContratos"]').first
            tabla_contratos.wait_for(timeout=10000)

            saltó_ultima = False
            btn_last = target_scope.locator('a[id$="dsContratoslast"]').first
            if btn_last.count() > 0:
                try:
                    prev_last_snap = target_scope.locator('table[id$="dtContratos"] tbody').inner_text()
                    btn_last.scroll_into_view_if_needed()
                    btn_last.click(force=True)
                    page.wait_for_timeout(1200)
                    curr_last_snap = target_scope.locator('table[id$="dtContratos"] tbody').inner_text()
                    saltó_ultima = (curr_last_snap != prev_last_snap)
                    print(f"[DEBUG PAGINACION] Clic en dsContratoslast -> cambió={saltó_ultima}")
                except Exception as pe:
                    print(f"[DEBUG PAGINACION] Error al pulsar dsContratoslast: {pe}")

            def buscar_contrato_en_ejecucion(scope, pagina_num):
                filas = scope.locator('table[id$="dtContratos"] tbody tr')
                total_filas = filas.count()
                print(f"[DEBUG CONTRATO] Revisando página/iteración {pagina_num} ({total_filas} filas)")
                for idx in range(total_filas):
                    celdas = filas.nth(idx).locator('td')
                    if celdas.count() >= 5:
                        num_contrato = (celdas.nth(0).text_content() or "").strip()
                        fecha_ini_str = (celdas.nth(2).text_content() or "").strip()
                        fecha_fin_str = (celdas.nth(3).text_content() or "").strip()
                        estado_raw = (celdas.nth(4).text_content() or "").strip()
                        estado_norm = re.sub(r'\s+', ' ', estado_raw.lower())
                        print(f"   Fila {idx}: contrato={num_contrato!r} | ini={fecha_ini_str!r} | fin={fecha_fin_str!r} | estado={estado_raw!r}")
                        if "ejecuci" in estado_norm or "ejecucion" in estado_norm:
                            return {
                                "contrato": num_contrato,
                                "fecha_inicio": fecha_ini_str,
                                "fecha_fin": fecha_fin_str,
                                "estado": estado_raw
                            }
                return None

            contrato_activo = None
            for vuelta in range(15):
                contrato_activo = buscar_contrato_en_ejecucion(target_scope, vuelta + 1)
                if contrato_activo:
                    break

                avanzado = False
                btn_prev = target_scope.locator('a[id$="dsContratosprevious"]').first
                if btn_prev.count() > 0:
                    try:
                        prev_snapshot = target_scope.locator('table[id$="dtContratos"] tbody').inner_text()
                        btn_prev.scroll_into_view_if_needed()
                        btn_prev.click(force=True)
                        page.wait_for_timeout(1200)
                        curr_snapshot = target_scope.locator('table[id$="dtContratos"] tbody').inner_text()
                        if curr_snapshot != prev_snapshot:
                            avanzado = True
                        else:
                            print("[DEBUG PAGINACION] dsContratosprevious no cambió la tabla (posible primera hoja).")
                    except Exception as pre:
                        print(f"[DEBUG PAGINACION] Error al pulsar dsContratosprevious: {pre}")
                if not avanzado:
                    break

            print(f"[DEBUG CONTRATO] Resultado contrato_activo: {contrato_activo}")

            if not contrato_activo:
                for sesion in nuevas_sesiones:
                    cruces_encontrados.append({
                        "fecha": sesion["fecha"],
                        "horario": f"{sesion['hora_inicio']} - {sesion['hora_fin']} (Sin contrato 'En Ejecución' en Sofia Plus)"
                    })
            else:
                try:
                    f_ini = datetime.strptime(contrato_activo["fecha_inicio"], "%d/%m/%Y").date()
                    f_fin = datetime.strptime(contrato_activo["fecha_fin"], "%d/%m/%Y").date()

                    for sesion in nuevas_sesiones:
                        f_ses = datetime.strptime(sesion["fecha"], "%Y-%m-%d").date()
                        if not (f_ini <= f_ses <= f_fin):
                            cruces_encontrados.append({
                                "fecha": sesion["fecha"],
                                "horario": (
                                    f"{sesion['hora_inicio']} - {sesion['hora_fin']} "
                                    f"(Fuera del contrato {contrato_activo['contrato']}: "
                                    f"{contrato_activo['fecha_inicio']} al {contrato_activo['fecha_fin']})"
                                )
                            })
                except ValueError as ve:
                    print(f"Error parseando fechas del contrato: {ve}")

            # 10. Sin cerrar Chromium, ir a "Consultar Disponibilidad de Instructor" y pegar la cédula
            page.evaluate("""() => {
                const linkById = document.getElementById('7642110pcion');
                if (linkById) {
                    linkById.click();
                    return;
                }
                const links = document.querySelectorAll('a[href*="consultarDisponibilidadInstructor.faces"]');
                if (links.length > 0) {
                    links[links.length - 1].click();
                }
            }""")

            page.wait_for_load_state('networkidle')
            page.wait_for_timeout(1500)

            frame_disponibilidad = page.frame_locator('iframe#contenido, iframe[name="contenido"], iframe[src*="consultardisponibilidad"]')
            selector_doc_disp = 'input#formConsultarDisponibilidad\\:inputIdentificacion, input[id$="inputIdentificacion"]'
            frame_disponibilidad.locator(selector_doc_disp).first.wait_for(state="visible", timeout=10000)
            frame_disponibilidad.locator(selector_doc_disp).first.fill(cedula_instructor)

            # Calcular fecha inicio (más temprana) y fecha fin (más tardía) del cronograma en formato dd/MM/yyyy
            if nuevas_sesiones:
                fechas_ordenadas = sorted(
                    datetime.strptime(s["fecha"], "%Y-%m-%d").date()
                    for s in nuevas_sesiones
                )
                fecha_inicio_sofia = fechas_ordenadas[0].strftime("%d/%m/%Y")
                fecha_fin_sofia = fechas_ordenadas[-1].strftime("%d/%m/%Y")

                input_fecha_ini = frame_disponibilidad.locator('input#fechaInicio, input[name="fechaInicio"]').first
                input_fecha_fin = frame_disponibilidad.locator('input#fechaFin, input[name="fechaFin"]').first

                input_fecha_ini.wait_for(state="visible", timeout=10000)
                input_fecha_ini.fill(fecha_inicio_sofia)

                input_fecha_fin.wait_for(state="visible", timeout=10000)
                input_fecha_fin.fill(fecha_fin_sofia)

            # 11. Pulsar "Consultar Instructor" usando su ID exacto
            btn_consultar_inst = frame_disponibilidad.locator(
                'input[id$="consultarDisponibilidad"], input[name="formConsultarDisponibilidad:consultarDisponibilidad"]'
            ).first
            btn_consultar_inst.wait_for(state="visible", timeout=10000)
            btn_consultar_inst.scroll_into_view_if_needed()
            btn_consultar_inst.click(force=True)
            page.wait_for_timeout(2000)

            # Verificar si Sofía Plus devolvió un error de servidor/consulta antes de buscar la tabla
            panel_msg_text = (frame_disponibilidad.locator('[id$="panelMessages"]').text_content() or "").strip()
            if "EJBTransactionRolledbackException" in panel_msg_text or "could not execute query" in panel_msg_text or "SystemException" in panel_msg_text:
                print(f"[DEBUG DISPONIBILIDAD] Error en Sofía Plus al consultar: {panel_msg_text}")

            # 12. Hacer clic en el botón/enlace de detalle de disponibilidad en la tabla de resultados
            btn_detalle = frame_disponibilidad.locator(
                'a[id$="lstDisponibilidad:0:detalleCL"], a[id$=":detalleCL"]'
            ).first
            btn_detalle.wait_for(state="visible", timeout=10000)
            btn_detalle.scroll_into_view_if_needed()
            btn_detalle.click(force=True)
            page.wait_for_timeout(1500)

            # 13. Leer la vista mensual del horario (id con sufijo _YYYYMMDD) y validar cruces por fecha y hora
            frame_horario = page.frame_locator(
                'iframe#contenido, iframe[name="contenido"], iframe[src*="consultardisponibilidad"], iframe[src*="horario"]'
            )
            frame_horario.locator('[id^="horarioForm:schedule1_body_"], [id*=":schedule1_body_"]').first.wait_for(
                state="visible", timeout=10000
            )

            def parse_minutos(hhmm_str):
                partes = hhmm_str.strip().split(":")
                if len(partes) != 2:
                    return None
                try:
                    h = int(partes[0])
                    m = int(partes[1])
                    return h * 60 + m
                except ValueError:
                    return None

            for sesion in nuevas_sesiones:
                fecha_iso = sesion["fecha"]  # 'YYYY-MM-DD'
                sufijo_fecha = fecha_iso.replace("-", "")  # 'YYYYMMDD'
                hi_nueva = parse_minutos(sesion["hora_inicio"])
                hf_nueva = parse_minutos(sesion["hora_fin"])

                if hi_nueva is None or hf_nueva is None or hf_nueva <= hi_nueva:
                    continue

                dia_locator = frame_horario.locator(f'div[id$="_{sufijo_fecha}"]').first
                if dia_locator.count() == 0:
                    print(f"[DEBUG CRUCE] No se encontró bloque del día {fecha_iso} (_{sufijo_fecha}) en el calendario.")
                    continue

                texto_dia = (dia_locator.inner_text() or "").strip()
                print(f"[DEBUG CRUCE] Día {fecha_iso} -> {texto_dia!r}")

                # Buscar todos los rangos HH:MM - HH:MM presentes en el día
                rangos_en_dia = re.findall(r'(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})', texto_dia)

                for r_ini, r_fin in rangos_en_dia:
                    # Ubicar el fragmento de texto asociado a este rango para saber si es "Disponible" o un evento asignado
                    patron_bloque = re.compile(
                        rf'{re.escape(r_ini)}\s*-\s*{re.escape(r_fin)}\s*:?\s*(.*?)(?=(?:\d{{1,2}}:\d{{2}}\s*-\s*\d{{1,2}}:\d{{2}})|$)',
                        re.DOTALL | re.IGNORECASE
                    )
                    match_bloque = patron_bloque.search(texto_dia)
                    detalle_bloque = re.sub(r'\s+', ' ', match_bloque.group(1)).strip() if match_bloque else ""

                    # Si el bloque dice "disponible" (y no menciona ficha/evento), no es cruce
                    if "disponible" in detalle_bloque.lower() and "(" not in detalle_bloque:
                        continue

                    ini_oc = parse_minutos(r_ini)
                    fin_oc = parse_minutos(r_fin)
                    if ini_oc is None or fin_oc is None:
                        continue

                    # Hay cruce si los intervalos [hi_nueva, hf_nueva) y [ini_oc, fin_oc) se solapan
                    if hi_nueva < fin_oc and hf_nueva > ini_oc:
                        cruces_encontrados.append({
                            "fecha": fecha_iso,
                            "horario": (
                                f"{sesion['hora_inicio']} - {sesion['hora_fin']} "
                                f"(Choca con {r_ini} - {r_fin}: {detalle_bloque or 'Evento asignado'})"
                            )
                        })

            browser.close()
            return cruces_encontrados

        except Exception as e:
            print(f"Error verificando cruces en Sofia Plus: {e}")
            browser.close()
            return []


def obtener_empresas_cacheadas():
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("""
        SELECT razon_social, sucursal, funcionario
        FROM empresas_sofia
        ORDER BY razon_social ASC
    """)
    filas = cursor.fetchall()
    conexion.close()
    return [
        {
            "nombre": f["razon_social"],
            "nit": "",
            "sucursal": f["sucursal"] or "",
            "funcionario": f["funcionario"] or ""
        }
        for f in filas
    ]


def guardar_empresas_en_cache(empresas):
    if not empresas:
        return
    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    for emp in empresas:
        razon = (emp.get("nombre") or "").strip()
        if not razon:
            continue
        sucursal = (emp.get("sucursal") or "").strip()
        funcionario = (emp.get("funcionario") or "").strip()
        cursor.execute("""
            INSERT INTO empresas_sofia (razon_social, sucursal, funcionario, actualizado_en)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(razon_social) DO UPDATE SET
                sucursal = excluded.sucursal,
                funcionario = excluded.funcionario,
                actualizado_en = excluded.actualizado_en
        """, (razon, sucursal, funcionario, ahora))
    conexion.commit()
    conexion.close()


def consultar_empresas_sofiaplus():
    """Recorre todas las páginas de 'Empresas Asociadas al Funcionario' y extrae las razones sociales."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()

        try:
            iniciar_sesion_sofiaplus(page, "Promoción y Rel. Corp.")
            cambiar_a_promocion_y_planeacion(page)

            print("[SOFIA EMPRESAS] Seleccionando 'Especial Empresarial' (value='3')...")
            frame_oferta = page.frame_locator('iframe[name="contenido"], iframe').first
            selector_tipo_oferta = 'select#tipoOferta, select[name="tipoOferta"]'

            try:
                loc_oferta = page.locator(selector_tipo_oferta).first
                loc_oferta.wait_for(state="visible", timeout=8000)
                loc_oferta.select_option(value="3")
            except Exception:
                loc_oferta_frame = frame_oferta.locator(selector_tipo_oferta).first
                loc_oferta_frame.wait_for(state="visible", timeout=8000)
                loc_oferta_frame.select_option(value="3")

            try:
                page.wait_for_load_state("domcontentloaded", timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(2000)

            print("[SOFIA EMPRESAS] Seleccionando 'EMPRESA' (value='1') en Tipo de Solicitud...")
            selector_tipo_solicitud = 'select#tipoSolicitud, select[name="tipoSolicitud"]'

            try:
                loc_solicitud = page.locator(selector_tipo_solicitud).first
                loc_solicitud.wait_for(state="visible", timeout=10000)
                loc_solicitud.select_option(value="1")
            except Exception:
                loc_solicitud_frame = frame_oferta.locator(selector_tipo_solicitud).first
                loc_solicitud_frame.wait_for(state="visible", timeout=10000)
                loc_solicitud_frame.select_option(value="1")

            try:
                page.wait_for_load_state("domcontentloaded", timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(2000)

            print("[SOFIA EMPRESAS] Abriendo diálogo de búsqueda de empresas ('form1:empresaOLK')...")
            selector_lupa_empresa = 'a[id$="empresaOLK"], a[name="form1:empresaOLK"]'

            try:
                loc_lupa = page.locator(selector_lupa_empresa).first
                loc_lupa.wait_for(state="visible", timeout=10000)
                loc_lupa.scroll_into_view_if_needed()
                loc_lupa.click(force=True)
            except Exception:
                loc_lupa_frame = frame_oferta.locator(selector_lupa_empresa).first
                loc_lupa_frame.wait_for(state="visible", timeout=10000)
                loc_lupa_frame.scroll_into_view_if_needed()
                loc_lupa_frame.click(force=True)

            page.wait_for_timeout(2000)

            # Ubicar el scope donde está la tabla dtEmpresas (página principal o iframe)
            scope_tabla = None
            if page.locator('table[id$="dtEmpresas"]').count() > 0:
                scope_tabla = page
            elif frame_oferta.locator('table[id$="dtEmpresas"]').count() > 0:
                scope_tabla = frame_oferta
            else:
                for f in page.frames:
                    try:
                        if f.locator('table[id$="dtEmpresas"]').count() > 0:
                            scope_tabla = f
                            break
                    except Exception:
                        continue

            if not scope_tabla:
                scope_tabla = frame_oferta

            tabla_empresas = scope_tabla.locator('table[id$="dtEmpresas"]').first
            tabla_empresas.wait_for(state="visible", timeout=15000)

            empresas_extraidas = []
            razones_vistas = set()

            def leer_pagina_actual(scope):
                datos = scope.evaluate("""() => {
                    const tbody = document.querySelector('tbody[id$="dtEmpresas:tbody_element"]')
                        || document.querySelector('table[id$="dtEmpresas"] tbody');
                    if (!tbody) return [];
                    const rows = Array.from(tbody.querySelectorAll('tr'));
                    const resultado = [];
                    for (const tr of rows) {
                        const tds = Array.from(tr.children).filter(el => el.tagName === 'TD');
                        if (tds.length === 0) continue;
                        let razon = '';
                        let sucursal = '';
                        let funcionario = '';
                        const textos = tds.map(td => (td.innerText || td.textContent || '').replace(/\\s+/g, ' ').trim());
                        const noVacios = textos.filter(t => t.length > 0);
                        if (noVacios.length >= 1) razon = noVacios[0];
                        if (noVacios.length >= 2) sucursal = noVacios[1];
                        if (noVacios.length >= 3) funcionario = noVacios[2];
                        if (razon) {
                            resultado.push({ razon, sucursal, funcionario });
                        }
                    }
                    return resultado;
                }""")
                return datos or []

            for num_pag in range(1, 26):
                filas_pag = leer_pagina_actual(scope_tabla)
                nuevas_en_pag = 0
                for item in filas_pag:
                    r_norm = item["razon"].strip()
                    if r_norm and r_norm not in razones_vistas:
                        razones_vistas.add(r_norm)
                        empresas_extraidas.append({
                            "nombre": r_norm,
                            "nit": "",
                            "sucursal": item["sucursal"],
                            "funcionario": item["funcionario"]
                        })
                        nuevas_en_pag += 1

                print(f"[SOFIA EMPRESAS] Página {num_pag}: {len(filas_pag)} filas leídas, {nuevas_en_pag} razones sociales nuevas (total: {len(empresas_extraidas)}).")

                btn_next = scope_tabla.locator('a[id$="dsEmpresasnext"]').first
                if btn_next.count() == 0 or not btn_next.is_visible():
                    break

                snap_antes = scope_tabla.locator('table[id$="dtEmpresas"] tbody').inner_text()
                try:
                    btn_next.scroll_into_view_if_needed()
                    btn_next.click(force=True)
                except Exception:
                    scope_tabla.evaluate("""() => {
                        const nextLink = document.querySelector('a[id$="dsEmpresasnext"]');
                        if (nextLink) nextLink.click();
                    }""")

                page.wait_for_timeout(1500)
                snap_despues = scope_tabla.locator('table[id$="dtEmpresas"] tbody').inner_text()
                if snap_despues == snap_antes:
                    print("[SOFIA EMPRESAS] No hubo más cambios al pulsar 'Siguiente'. Fin de paginación.")
                    break

            browser.close()
            return empresas_extraidas

        except Exception as e:
            print(f"[SOFIA EMPRESAS] Error en flujo de empresas: {e}")
            browser.close()
            return []


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/registrar', methods=['POST'])
def registrar():
    tipo_doc = request.form.get('tipo_documento')
    num_doc = request.form.get('numero_documento')
    nombres = request.form.get('nombres_apellidos')
    correo = (request.form.get('correo') or '').strip().lower()
    celular = request.form.get('celular')
    vinculo = request.form.get('tipo_vinculo_laboral')
    rol = (request.form.get('rol') or 'instructor').strip().lower()
    password = request.form.get('password')

    roles_validos = {'coordinador', 'instructor', 'administrativo'}
    if rol not in roles_validos:
        return "Error: Rol no válido. Debe ser coordinador, instructor o administrativo.", 400

    if not correo.endswith('@sena.edu.co'):
        return "Error: Solo se permite el registro con correos institucionales del SENA (@sena.edu.co).", 400

    password_hash = generate_password_hash(password)

    try:
        conexion = obtener_conexion()
        cursor = conexion.cursor()
        cursor.execute("""
            INSERT INTO usuarios (tipo_documento, numero_documento, nombres_apellidos, correo, celular, tipo_vinculo_laboral, rol, password_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (tipo_doc, num_doc, nombres, correo, celular, vinculo, rol, password_hash))
        conexion.commit()
        conexion.close()
        return redirect(url_for('index'))
    except sqlite3.IntegrityError:
        return "Error: El número de documento o correo ya se encuentran registrados.", 400


@app.route('/login', methods=['POST'])
def login():
    correo = request.form.get('correo').strip().lower()
    password = request.form.get('password')

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE correo = ?", (correo,))
    usuario = cursor.fetchone()
    conexion.close()

    if usuario and check_password_hash(usuario['password_hash'], password):
        session['usuario_id'] = usuario['id']
        session['nombres'] = usuario['nombres_apellidos']
        session['rol'] = usuario['rol'] if 'rol' in usuario.keys() and usuario['rol'] else 'instructor'
        session['coordinacion_asignada'] = usuario['coordinacion_asignada'] if 'coordinacion_asignada' in usuario.keys() else ''
        return redirect(url_for('board'))
    else:
        return "Error: Correo o contraseña incorrectos.", 401


@app.route('/board')
def board():
    if 'usuario_id' not in session:
        return redirect(url_for('index'))

    conexion = obtener_conexion()
    cursor = conexion.cursor()

    cursor.execute("SELECT rol, coordinacion_asignada, jefe_inmediato FROM usuarios WHERE id = ?", (session['usuario_id'],))
    u_row = cursor.fetchone()
    rol_actual = (u_row['rol'] if u_row and u_row['rol'] else session.get('rol') or 'instructor').strip().lower()
    coord_actual = (u_row['coordinacion_asignada'] if u_row and u_row['coordinacion_asignada'] else '').strip()
    jefe_actual = (u_row['jefe_inmediato'] if u_row and u_row['jefe_inmediato'] else '').strip()
    session['rol'] = rol_actual
    session['coordinacion_asignada'] = coord_actual

    cursor.execute("SELECT valor FROM parametros_sistema WHERE clave = 'permitir_programa_especial'")
    param_row = cursor.fetchone()
    permitir_programa_especial = (param_row['valor'] == '1') if param_row else False

    if rol_actual == 'coordinador':
        if coord_actual:
            cursor.execute(
                """SELECT f.*, u.nombres_apellidos AS instructor_nombre
                   FROM formaciones f
                   LEFT JOIN usuarios u ON f.usuario_id = u.id
                   WHERE LOWER(TRIM(COALESCE(f.coordinacion, ''))) = LOWER(TRIM(?))
                      OR LOWER(TRIM(COALESCE(f.jefe_inmediato, ''))) = LOWER(TRIM(?))
                      OR f.usuario_id = ?
                   ORDER BY f.id DESC""",
                (coord_actual, session['nombres'], session['usuario_id'])
            )
        else:
            cursor.execute(
                """SELECT f.*, u.nombres_apellidos AS instructor_nombre
                   FROM formaciones f
                   LEFT JOIN usuarios u ON f.usuario_id = u.id
                   ORDER BY f.id DESC"""
            )
    else:
        cursor.execute(
            """SELECT f.*, u.nombres_apellidos AS instructor_nombre
               FROM formaciones f
               LEFT JOIN usuarios u ON f.usuario_id = u.id
               WHERE f.usuario_id = ?
               ORDER BY f.id DESC""",
            (session['usuario_id'],)
        )

    formaciones_rows = cursor.fetchall()

    formaciones = []
    for f in formaciones_rows:
        f_dict = dict(f)
        cursor.execute("SELECT * FROM cronograma WHERE formacion_id = ? ORDER BY fecha ASC", (f['id'],))
        f_dict['sesiones'] = cursor.fetchall()
        formaciones.append(f_dict)

    conexion.close()

    return render_template(
        'board.html',
        formaciones=formaciones,
        nombres=session['nombres'],
        rol=rol_actual,
        coordinacion_asignada=coord_actual,
        jefe_inmediato=jefe_actual,
        permitir_programa_especial=permitir_programa_especial
    )


@app.route('/registrar_formacion', methods=['POST'])
def registrar_formacion():
    if 'usuario_id' not in session:
        return redirect(url_for('index'))

    codigo_programa = request.form.get('codigo_programa')
    if codigo_programa:
        codigo_programa = codigo_programa.strip()

    jornada = request.form.get('jornada', 'Diurna')

    info_programa = consultar_sofiaplus(codigo_programa)

    if codigo_programa and info_programa:
        conexion = obtener_conexion()
        cursor = conexion.cursor()
        cursor.execute("""
            INSERT INTO formaciones (usuario_id, codigo_programa, programa, version, duracion, ficha, jornada, estado)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'programada')
        """, (
            session['usuario_id'],
            codigo_programa,
            info_programa["nombre"],
            info_programa["version"],
            info_programa["duracion"],
            "Asignada por Sofia",
            jornada
        ))
        conexion.commit()
        conexion.close()

    return redirect(url_for('board'))


@app.route('/guardar_cronograma/<int:formacion_id>', methods=['POST'])
def guardar_cronograma(formacion_id):
    if 'usuario_id' not in session:
        return redirect(url_for('index'))

    fechas = request.form.getlist('fecha[]')
    horas_inicio = request.form.getlist('hora_inicio[]')
    horas_fin = request.form.getlist('hora_fin[]')
    horas_sesion = request.form.getlist('horas_sesion[]')
    empresa_nombre = (request.form.get('empresa_nombre') or '').strip()
    empresa_nit = (request.form.get('empresa_nit') or '').strip()

    nuevas_sesiones = []
    for f, hi, hf, hs in zip(fechas, horas_inicio, horas_fin, horas_sesion):
        if f and hi and hf and hs:
            nuevas_sesiones.append({
                "fecha": f,
                "hora_inicio": hi,
                "hora_fin": hf,
                "horas_sesion": float(hs)
            })

    cruces = verificar_cruce_sofiaplus(nuevas_sesiones, session['usuario_id'])

    if cruces:
        detalle_cruces = ", ".join([f"Fecha: {c['fecha']} ({c['horario']})" for c in cruces])
        return f"""
            <script>
                alert('¡Cruce de horario detectado en Sofia Plus! El instructor ya tiene ocupado en:\n{detalle_cruces}');
                window.location.href = '/board';
            </script>
        """

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("DELETE FROM cronograma WHERE formacion_id = ?", (formacion_id,))

    for sesion in nuevas_sesiones:
        cursor.execute("""
            INSERT INTO cronograma (formacion_id, fecha, hora_inicio, hora_fin, horas_sesion)
            VALUES (?, ?, ?, ?, ?)
        """, (formacion_id, sesion["fecha"], sesion["hora_inicio"], sesion["hora_fin"], sesion["horas_sesion"]))

    info_coord = resolver_coordinacion_y_jefe(cursor, session['usuario_id'])
    coord_asignada = info_coord["coordinacion"]
    jefe_asignado = info_coord["jefe_inmediato"]

    if empresa_nombre:
        cursor.execute("""
            UPDATE formaciones
            SET empresa = ?, empresa_nit = ?, coordinacion = ?, jefe_inmediato = ?
            WHERE id = ? AND usuario_id = ?
        """, (empresa_nombre, empresa_nit, coord_asignada, jefe_asignado, formacion_id, session['usuario_id']))
    else:
        cursor.execute("""
            UPDATE formaciones
            SET coordinacion = ?, jefe_inmediato = ?
            WHERE id = ? AND usuario_id = ?
        """, (coord_asignada, jefe_asignado, formacion_id, session['usuario_id']))

    conexion.commit()
    conexion.close()

    return redirect(url_for('board'))


@app.route('/consultar_empresas_sofia', methods=['POST'])
def consultar_empresas_sofia():
    if 'usuario_id' not in session:
        return jsonify({"ok": False, "error": "Sesión no iniciada."}), 401

    payload = request.get_json(silent=True) or {}
    forzar_sincronizacion = bool(payload.get("forzar_sincronizacion", False))

    if not forzar_sincronizacion:
        cacheadas = obtener_empresas_cacheadas()
        if cacheadas:
            return jsonify({
                "ok": True,
                "empresas": cacheadas,
                "desde_cache": True,
                "mensaje": f"Se cargaron {len(cacheadas)} empresas guardadas en el sistema sin consultar SOFIA Plus nuevamente."
            })

    empresas = consultar_empresas_sofiaplus()
    if empresas:
        guardar_empresas_en_cache(empresas)
        empresas_guardadas = obtener_empresas_cacheadas()
        return jsonify({
            "ok": True,
            "empresas": empresas_guardadas,
            "desde_cache": False,
            "mensaje": f"Se extrajeron y guardaron {len(empresas_guardadas)} empresas desde SOFIA Plus."
        })

    return jsonify({
        "ok": False,
        "empresas": [],
        "mensaje": "No se pudieron extraer empresas desde SOFIA Plus. Revisa la consola para más detalle."
    })


@app.route('/guardar_empresa/<int:formacion_id>', methods=['POST'])
def guardar_empresa(formacion_id):
    if 'usuario_id' not in session:
        return jsonify({"ok": False, "error": "Sesión no iniciada."}), 401

    data = request.get_json(silent=True) or {}
    empresa_nombre = (data.get('empresa_nombre') or '').strip()
    empresa_nit = (data.get('empresa_nit') or '').strip()

    if not empresa_nombre:
        return jsonify({"ok": False, "error": "Debes seleccionar o escribir el nombre de la empresa."}), 400

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("""
        UPDATE formaciones
        SET empresa = ?, empresa_nit = ?
        WHERE id = ? AND usuario_id = ?
    """, (empresa_nombre, empresa_nit, formacion_id, session['usuario_id']))
    conexion.commit()
    conexion.close()

    return jsonify({"ok": True, "empresa": empresa_nombre, "empresa_nit": empresa_nit})


@app.route('/actualizar_estado/<int:id>/<estado>')
def actualizar_estado(id, estado):
    if 'usuario_id' not in session:
        return redirect(url_for('index'))

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    estados_validos = {'programada', 'en_ejecucion', 'finalizada'}
    if estado not in estados_validos:
        conexion.close()
        return "Error: Estado no válido.", 400

    cursor.execute("SELECT duracion FROM formaciones WHERE id = ? AND usuario_id = ?", (id, session['usuario_id']))
    formacion = cursor.fetchone()
    if not formacion:
        conexion.close()
        return "Error: Formación no encontrada.", 404

    if estado == 'en_ejecucion':
        coincidencia_duracion = re.search(r'(\d+(?:[.,]\d+)?)', formacion['duracion'])
        meta_horas = float(coincidencia_duracion.group(1).replace(',', '.')) if coincidencia_duracion else 0
        cursor.execute("SELECT COALESCE(SUM(horas_sesion), 0) AS total FROM cronograma WHERE formacion_id = ?", (id,))
        total_horas = cursor.fetchone()['total']
        if meta_horas <= 0 or abs(total_horas - meta_horas) >= 0.01:
            conexion.close()
            return "Error: Debe completar el cronograma antes de iniciar la formación.", 400

    cursor.execute("UPDATE formaciones SET estado = ? WHERE id = ? AND usuario_id = ?", (estado, id, session['usuario_id']))
    conexion.commit()
    conexion.close()
    return redirect(url_for('board'))




@app.route('/configurar_programa_especial', methods=['POST'])
def configurar_programa_especial():
    if 'usuario_id' not in session:
        return redirect(url_for('index'))

    rol_actual = (session.get('rol') or 'instructor').strip().lower()
    if rol_actual != 'coordinador':
        return "Error: Solo un usuario con rol coordinador puede modificar este parámetro.", 403

    habilitado = request.form.get('permitir_programa_especial') in ('1', 'true', 'on', 'True')
    valor_str = '1' if habilitado else '0'
    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("""
        INSERT INTO parametros_sistema (clave, valor, actualizado_por, actualizado_en)
        VALUES ('permitir_programa_especial', ?, ?, ?)
        ON CONFLICT(clave) DO UPDATE SET
            valor = excluded.valor,
            actualizado_por = excluded.actualizado_por,
            actualizado_en = excluded.actualizado_en
    """, (valor_str, session['usuario_id'], ahora))
    conexion.commit()
    conexion.close()

    return redirect(url_for('board'))


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))


if __name__ == '__main__':
    app.run(debug=True)
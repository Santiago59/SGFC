from flask import Flask, render_template, request, redirect, url_for, session, jsonify
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from playwright.sync_api import sync_playwright
from datetime import datetime
import base64
import hashlib
import uuid
import os
import re

app = Flask(__name__)
app.secret_key = 'clave_secreta_sena_ctpi'

CARPETA_FIRMAS = os.path.join(app.root_path, "static", "firmas")
os.makedirs(CARPETA_FIRMAS, exist_ok=True)
EXTENSIONES_FIRMA = {"png", "jpg", "jpeg", "webp"}

# Credenciales de acceso a SOFIA Plus (puedes sobrescribirlas con variables de entorno)
SOFIA_USUARIO = os.getenv("SOFIA_USUARIO", "34567979")
SOFIA_PASSWORD = os.getenv("SOFIA_PASSWORD", "12345678910111Aj$")

PROGRAMAS_ESPECIALES_BASE = [
    "NINGUNO",
    "AULA MOVIL- TECNOACADEMIA",
    "ALIANZAS ESTRATEGICAS",
    "ALTA GERENCIA",
    "AMBIENTES VIRTUALES DE APRENDIZAJE",
    "ATENCION A INSTITUCIONES",
    "AULA MÓVIL",
    "AULAS ABIERTAS",
    "CAMPESENA",
    "CAMPESENA- AULA MÓVIL",
    "AMPESENA FEDEGAN",
    "CAMPESENA RADIAL",
    "CAMPESENA- TECNOACADÉMIA",
    "CAMPESENA-TECNOACADÉMIA_AULA MÓVIL",
    "CAPACIDAD GESTION DE EXPORTACIONES",
    "CATEDRA VIRTUAL DE PENSAMIENTO EMPRESARIAL",
    "CATEDRA VIRUTAL DE PRODUCTIVIDAD COMPETITIVIDAD Y GERENCIA",
    "CIUDADANIA DIGITAL",
    "FEC - FORMACIÓN ESPECIAL CAMPESINA - CONSTRUCCIÓN",
    "FEC - FORMACIÓN ESPECIAL CAMPESINA - PLACA HUELLA",
    "FEC - FORMACIÓN ESPECIAL CAMPESINA - TRANSFORMACIÓN",
    "FEP - FORMACIÓN ESPECIAL POPULAR",
    "FORMACIÓN ESPECIAL MIPYMES-PND",
    "FORMACIÓN ESTRATEGIA DUAL",
    "FULL POPULAR",
    "FULL POPULAR- AULA MÓVIL",
    "IMPACTANDO JOVENES",
    "INTEGRACIÓN CON LA EDUCACIÓN MEDIA ACADÉMICA",
    "INTEGRACIÓN CON LA EDUCACIÓN MEDIA GRADO 9",
    "INTEGRACIÓN CON LA EDUCACIÓN MEDIA TÉCNICA",
    "JÓVENES EN PAZ",
    "LEOS-LABORATORIOS EXPERIMENTALES DE ORGANIZACION SOCIOEMPRESARIAL",
    "POLITICA ANTICICLICA",
    "POSCONFLICTO",
    "PROGRAMA DE BILINGUISMO",
    "PROGRAMA DE EMPRENDIMIENTO",
    "SENATEC",
    "TecnoAcademia - SENNOVA",
    "TV WEB",
    "100 MIL OPORTUNIDADES PARA LOS JÓVENES",
]


def obtener_conexion():
    conexion = sqlite3.connect("sgfc_database.db")
    conexion.row_factory = sqlite3.Row
    return conexion


def _guardar_data_url_firma(data_url, usuario_id):
    if not data_url or "," not in data_url:
        return None
    _, b64 = data_url.split(",", 1)
    try:
        raw = base64.b64decode(b64)
    except Exception:
        return None
    nombre = f"firma_u{usuario_id}_{uuid.uuid4().hex[:10]}.png"
    ruta_abs = os.path.join(CARPETA_FIRMAS, nombre)
    with open(ruta_abs, "wb") as fh:
        fh.write(raw)
    return f"firmas/{nombre}"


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
            programa_especial TEXT DEFAULT 'NINGUNO',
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

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS programas_especiales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT UNIQUE NOT NULL,
            habilitado INTEGER DEFAULT 0,
            actualizado_por INTEGER,
            actualizado_en TEXT
        )
    """)

    for nombre_prog in PROGRAMAS_ESPECIALES_BASE:
        habilitado_inicial = 1 if nombre_prog == "NINGUNO" else 0
        cursor.execute("""
            INSERT OR IGNORE INTO programas_especiales (nombre, habilitado)
            VALUES (?, ?)
        """, (nombre_prog, habilitado_inicial))

    # Migración segura en formaciones
    cursor.execute("PRAGMA table_info(formaciones)")
    columnas_existentes = {fila["name"] for fila in cursor.fetchall()}
    if "empresa" not in columnas_existentes:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN empresa TEXT")
    if "empresa_nit" not in columnas_existentes:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN empresa_nit TEXT")
    if "coordinacion" not in columnas_existentes:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN coordinacion TEXT DEFAULT ''")
    if "jefe_inmediato" not in columnas_existentes:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN jefe_inmediato TEXT DEFAULT ''")
    if "programa_especial" not in columnas_existentes:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN programa_especial TEXT DEFAULT 'NINGUNO'")
    if "firmada" not in columnas_existentes:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN firmada INTEGER DEFAULT 0")
    if "firma_snapshot" not in columnas_existentes:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN firma_snapshot TEXT DEFAULT ''")
    if "firmada_en" not in columnas_existentes:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN firmada_en TEXT DEFAULT ''")
    if "firma_hash" not in columnas_existentes:
        cursor.execute("ALTER TABLE formaciones ADD COLUMN firma_hash TEXT DEFAULT ''")

    # Migración segura para roles, coordinación y firma en usuarios
    cursor.execute("PRAGMA table_info(usuarios)")
    cols_usuarios = {fila["name"] for fila in cursor.fetchall()}
    if "rol" not in cols_usuarios:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN rol TEXT DEFAULT 'instructor'")
    if "jefe_inmediato" not in cols_usuarios:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN jefe_inmediato TEXT DEFAULT ''")
    if "coordinacion_asignada" not in cols_usuarios:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN coordinacion_asignada TEXT DEFAULT ''")
    if "firma_ruta" not in cols_usuarios:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN firma_ruta TEXT DEFAULT ''")
    if "firma_actualizada_en" not in cols_usuarios:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN firma_actualizada_en TEXT DEFAULT ''")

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
        VALUES ('permitir_programa_especial', '1')
    """)
    cursor.execute("""
        INSERT OR IGNORE INTO parametros_sistema (clave, valor)
        VALUES ('exigir_empresa_obligatoria', '0')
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

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS aspirantes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            formacion_id INTEGER NOT NULL,
            tipo_documento TEXT DEFAULT 'CC',
            numero_documento TEXT NOT NULL,
            nombres_apellidos TEXT NOT NULL,
            correo TEXT DEFAULT '',
            telefono TEXT DEFAULT '',
            estado TEXT DEFAULT 'inscrito',
            creado_en TEXT,
            FOREIGN KEY (formacion_id) REFERENCES formaciones (id) ON DELETE CASCADE
        )
    """)
    conexion.commit()
    conexion.close()


inicializar_db()


def obtener_parametros_sistema(cursor):
    cursor.execute("SELECT clave, valor FROM parametros_sistema")
    return {fila["clave"]: fila["valor"] for fila in cursor.fetchall()}


def obtener_programas_especiales(cursor, solo_habilitados=False):
    if solo_habilitados:
        cursor.execute("""
            SELECT id, nombre, habilitado, actualizado_en
            FROM programas_especiales
            WHERE habilitado = 1
            ORDER BY CASE WHEN nombre = 'NINGUNO' THEN 0 ELSE 1 END, nombre ASC
        """)
    else:
        cursor.execute("""
            SELECT id, nombre, habilitado, actualizado_en
            FROM programas_especiales
            ORDER BY CASE WHEN nombre = 'NINGUNO' THEN 0 ELSE 1 END, id ASC
        """)
    return [dict(f) for f in cursor.fetchall()]


def _resolver_contexto_con_selector(page, selectores, timeout_ms=10000):
    import time
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    candidatos = [page]

    for idx in range(page.locator("iframe").count()):
        try:
            candidatos.append(page.frame_locator("iframe").nth(idx))
        except Exception:
            pass

    for fr in page.frames:
        if fr != page.main_frame and fr not in candidatos:
            candidatos.append(fr)

    while time.monotonic() < deadline:
        for ctx in candidatos:
            try:
                loc = ctx.locator(selectores)
                if loc.count() > 0:
                    return ctx, loc.first
            except Exception:
                continue
        page.wait_for_timeout(250)

    return None, None


def iniciar_sesion_sofiaplus(page, rol_label):
    print(f"[SOFIA LOGIN] Enviando usuario='{SOFIA_USUARIO}' y clave='{SOFIA_PASSWORD}' (longitud: {len(SOFIA_PASSWORD)})")
    page.goto("http://senasofiaplus.edu.co/sofia-public/", wait_until="domcontentloaded")

    _, input_usuario = _resolver_contexto_con_selector(page, 'input[name="ingreso"]', timeout_ms=15000)
    _, input_pass = _resolver_contexto_con_selector(page, 'input[name="josso_password"]', timeout_ms=15000)
    if not input_usuario or not input_pass:
        raise RuntimeError("No se encontraron los campos de usuario o contraseña en SOFIA Plus.")

    input_usuario.wait_for(state="visible", timeout=15000)
    input_usuario.fill(SOFIA_USUARIO)
    input_pass.fill(SOFIA_PASSWORD)

    _, btn_ingresar = _resolver_contexto_con_selector(page, 'button:has-text("INGRESAR"), input[value="Ingresar"]', timeout_ms=10000)
    if not btn_ingresar:
        raise RuntimeError("No se encontró el botón INGRESAR en SOFIA Plus.")
    btn_ingresar.click()

    try:
        page.wait_for_load_state('networkidle', timeout=15000)
    except Exception:
        pass
    page.wait_for_timeout(1500)

    ctx_rol, selector_rol = _resolver_contexto_con_selector(
        page,
        '#seleccionRol\\:roles, select[id$=":roles"]',
        timeout_ms=15000
    )
    if not selector_rol:
        raise RuntimeError("No se encontró el selector de roles tras iniciar sesión en SOFIA Plus.")

    selector_rol.wait_for(state="visible", timeout=15000)
    selector_rol.select_option(label=rol_label)
    try:
        ctx_rol.evaluate("""() => {
            const sel = document.getElementById('seleccionRol:roles')
                || Array.from(document.querySelectorAll('select')).find(s => (s.id || '').endsWith(':roles'));
            if (sel) {
                sel.dispatchEvent(new Event('change', { bubbles: true }));
            }
        }""")
    except Exception:
        pass

    try:
        page.wait_for_load_state('networkidle', timeout=15000)
    except Exception:
        pass
    page.wait_for_timeout(1500)


def cambiar_a_promocion_y_planeacion(page):
    print("[SOFIA EMPRESAS] Cambiando al rol 'Promoción y Rel. Corp.'...")
    selector_rol = 'select#seleccionRol\\:roles, select[name="seleccionRol:roles"], select[id$=":roles"]'
    ctx_rol, rol_loc = _resolver_contexto_con_selector(page, selector_rol, timeout_ms=10000)
    if rol_loc:
        rol_loc.wait_for(state="visible", timeout=10000)
        rol_loc.select_option(value="19")
        try:
            ctx_rol.evaluate("""() => {
                const sel = document.getElementById('seleccionRol:roles')
                    || document.querySelector('select[name="seleccionRol:roles"]')
                    || Array.from(document.querySelectorAll('select')).find(s => (s.id || '').endsWith(':roles'));
                if (sel) {
                    sel.value = '19';
                    sel.dispatchEvent(new Event('change', { bubbles: true }));
                }
            }""")
        except Exception:
            pass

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

            frame_contenido = page.locator('iframe[name="contenido"], iframe#contenido, iframe[src*="disenocurricular"]').first.content_frame

            selector_tipo = '[id$="selTipoPrograma"]'
            try:
                page.wait_for_selector(selector_tipo, timeout=5000)
                page.select_option(selector_tipo, value="C")
                page.evaluate(f"document.querySelector('{selector_tipo}').dispatchEvent(new Event('change', {{ bubbles: true }}))")
            except Exception:
                frame_contenido.locator(selector_tipo).first.wait_for(timeout=10000)
                frame_contenido.locator(selector_tipo).first.select_option("C")

            page.wait_for_load_state('networkidle')

            selector_estado = '[id$="selEstado"]'
            try:
                page.wait_for_selector(selector_estado, timeout=5000)
                page.select_option(selector_estado, value="3")
                page.evaluate(f"document.querySelector('{selector_estado}').dispatchEvent(new Event('change', {{ bubbles: true }}))")
            except Exception:
                frame_contenido.locator(selector_estado).first.wait_for(timeout=10000)
                frame_contenido.locator(selector_estado).first.select_option("3")

            page.wait_for_load_state('networkidle')

            selector_nivel = '[id$="selNivelPrograma"]'
            try:
                page.wait_for_selector(selector_nivel, timeout=5000)
                page.select_option(selector_nivel, value="8")
                page.evaluate(f"document.querySelector('{selector_nivel}').dispatchEvent(new Event('change', {{ bubbles: true }}))")
            except Exception:
                frame_contenido.locator(selector_nivel).first.wait_for(timeout=10000)
                frame_contenido.locator(selector_nivel).first.select_option("8")

            page.wait_for_load_state('networkidle')

            selector_codigo = '[id$="codigoPrograma"]'
            try:
                page.wait_for_selector(selector_codigo, timeout=5000)
                page.fill(selector_codigo, codigo_programa)
            except Exception:
                frame_contenido.locator(selector_codigo).first.wait_for(timeout=10000)
                frame_contenido.locator(selector_codigo).first.fill(codigo_programa)

            selector_boton = '[id$="formAdmin:cmdlnkBuscar"]'
            try:
                page.wait_for_selector(selector_boton, timeout=5000)
                page.click(selector_boton)
            except Exception:
                frame_contenido.locator(selector_boton).first.wait_for(timeout=10000)
                frame_contenido.locator(selector_boton).first.click()

            selector_detalle = '[id$="formTabla:dtProgramas:0:clConsultar"]'
            try:
                page.wait_for_selector(selector_detalle, timeout=5000)
                page.click(selector_detalle)
            except Exception:
                frame_contenido.locator(selector_detalle).first.wait_for(timeout=10000)
                frame_contenido.locator(selector_detalle).first.click()

            page.wait_for_load_state('networkidle')

            try:
                page.wait_for_selector('[id$="denominacion"]', timeout=10000)
                nombre_val = page.locator('[id$="denominacion"]').first.inner_text()
                version_val = page.locator('[id$="version"]').first.inner_text()
                duracion_val = page.locator('[id$="duracionMaximaC"]').first.inner_text() + " Horas"
            except Exception:
                frame_detalle = page.locator('iframe[name="contenido"], iframe#contenido').first.content_frame
                nombre_val = frame_detalle.locator('[id$="denominacion"]').first.inner_text()
                version_val = frame_detalle.locator('[id$="version"]').first.inner_text()
                duracion_val = frame_detalle.locator('[id$="duracionMaximaC"]').first.inner_text() + " Horas"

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
    cursor.execute(
        "SELECT id, nombres_apellidos, rol, jefe_inmediato, coordinacion_asignada FROM usuarios WHERE id = ?",
        (usuario_id,)
    )
    usr = cursor.fetchone()
    jefe_actual = (usr["jefe_inmediato"] or "").strip() if usr else ""
    coord_actual = (usr["coordinacion_asignada"] or "").strip() if usr else ""

    jefe_final = (jefe_extraido or "").strip() or jefe_actual
    coord_final = coord_actual or jefe_final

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

            page.locator('#menu_lateral a:has-text("Gestión de Ambientes")').last.click()
            page.wait_for_timeout(500)

            page.locator('#menu_lateral a:has-text("Gestion Ambientes")').last.click(force=True)
            page.wait_for_timeout(500)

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

            page.evaluate("""() => {
                const links = document.querySelectorAll('a[href*="actualizarVigenciaDedicacionInstructores.faces"]');
                if (links.length > 0) {
                    links[links.length - 1].click();
                }
            }""")

            page.wait_for_load_state('networkidle')

            frame_contenido = page.locator('iframe[name="contenido"], iframe#contenido, iframe[src*="disenocurricular"], iframe[src*="gesambiente"]').first.content_frame

            selector_pop = 'a[id$="popFuncionario"]'
            try:
                page.wait_for_selector(selector_pop, timeout=5000)
                page.click(selector_pop)
            except Exception:
                frame_contenido.locator(selector_pop).first.wait_for(timeout=10000)
                frame_contenido.locator(selector_pop).first.click(force=True)

            page.wait_for_timeout(1500)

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
                frame_modal_encontrado.locator(selector_doc).first.fill(cedula_instructor)
                frame_modal_encontrado.locator(selector_btn_buscar).first.click(force=True)
            else:
                frame_modal = frame_contenido.locator('iframe[id*="funcDialog"], iframe[name*="funcDialog"], iframe').first.content_frame
                frame_modal.locator(selector_doc).first.wait_for(timeout=10000)
                frame_modal.locator(selector_doc).first.fill(cedula_instructor)
                frame_modal.locator(selector_btn_buscar).first.click(force=True)

            page.wait_for_timeout(2000)

            selector_seleccionar = 'a[id$=":cmdlnkShow"], img[id$=":imgSelec"]'
            try:
                if frame_modal_encontrado:
                    frame_modal_encontrado.locator(selector_seleccionar).first.click(force=True)
                else:
                    frame_modal.locator(selector_seleccionar).first.click(force=True)
            except Exception:
                page.click(selector_seleccionar)

            page.wait_for_timeout(2000)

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

            btn_last = target_scope.locator('a[id$="dsContratoslast"]').first
            if btn_last.count() > 0:
                try:
                    btn_last.scroll_into_view_if_needed()
                    btn_last.click(force=True)
                    page.wait_for_timeout(1200)
                except Exception as pe:
                    print(f"[DEBUG PAGINACION] Error al pulsar dsContratoslast: {pe}")

            def buscar_contrato_en_ejecucion(scope, pagina_num):
                filas = scope.locator('table[id$="dtContratos"] tbody tr')
                total_filas = filas.count()
                for idx in range(total_filas):
                    celdas = filas.nth(idx).locator('td')
                    if celdas.count() >= 5:
                        num_contrato = (celdas.nth(0).text_content() or "").strip()
                        fecha_ini_str = (celdas.nth(2).text_content() or "").strip()
                        fecha_fin_str = (celdas.nth(3).text_content() or "").strip()
                        estado_raw = (celdas.nth(4).text_content() or "").strip()
                        estado_norm = re.sub(r'\s+', ' ', estado_raw.lower())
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
                    except Exception as pre:
                        print(f"[DEBUG PAGINACION] Error al pulsar dsContratosprevious: {pre}")
                if not avanzado:
                    break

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

            frame_disponibilidad = page.locator('iframe#contenido, iframe[name="contenido"], iframe[src*="consultardisponibilidad"]').first.content_frame
            selector_doc_disp = 'input#formConsultarDisponibilidad\\:inputIdentificacion, input[id$="inputIdentificacion"]'
            frame_disponibilidad.locator(selector_doc_disp).first.wait_for(state="visible", timeout=10000)
            frame_disponibilidad.locator(selector_doc_disp).first.fill(cedula_instructor)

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

            btn_consultar_inst = frame_disponibilidad.locator(
                'input[id$="consultarDisponibilidad"], input[name="formConsultarDisponibilidad:consultarDisponibilidad"]'
            ).first
            btn_consultar_inst.wait_for(state="visible", timeout=10000)
            btn_consultar_inst.scroll_into_view_if_needed()
            btn_consultar_inst.click(force=True)
            page.wait_for_timeout(2000)

            btn_detalle = frame_disponibilidad.locator(
                'a[id$="lstDisponibilidad:0:detalleCL"], a[id$=":detalleCL"]'
            ).first
            btn_detalle.wait_for(state="visible", timeout=10000)
            btn_detalle.scroll_into_view_if_needed()
            btn_detalle.click(force=True)
            page.wait_for_timeout(1500)

            frame_horario = page.locator(
                'iframe#contenido, iframe[name="contenido"], iframe[src*="consultardisponibilidad"], iframe[src*="horario"]'
            ).first.content_frame
            frame_horario.locator('[id^="horarioForm:schedule1_body_"], [id*=":schedule1_body_"]').first.wait_for(
                state="visible", timeout=10000
            )

            def parse_minutos(hhmm_str):
                partes = hhmm_str.strip().split(":")
                if len(partes) != 2:
                    return None
                try:
                    return int(partes[0]) * 60 + int(partes[1])
                except ValueError:
                    return None

            for sesion in nuevas_sesiones:
                fecha_iso = sesion["fecha"]
                sufijo_fecha = fecha_iso.replace("-", "")
                hi_nueva = parse_minutos(sesion["hora_inicio"])
                hf_nueva = parse_minutos(sesion["hora_fin"])

                if hi_nueva is None or hf_nueva is None or hf_nueva <= hi_nueva:
                    continue

                dia_locator = frame_horario.locator(f'div[id$="_{sufijo_fecha}"]').first
                if dia_locator.count() == 0:
                    continue

                texto_dia = (dia_locator.inner_text() or "").strip()
                rangos_en_dia = re.findall(r'(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})', texto_dia)

                for r_ini, r_fin in rangos_en_dia:
                    patron_bloque = re.compile(
                        rf'{re.escape(r_ini)}\s*-\s*{re.escape(r_fin)}\s*:?\s*(.*?)(?=(?:\d{{1,2}}:\d{{2}}\s*-\s*\d{{1,2}}:\d{{2}})|$)',
                        re.DOTALL | re.IGNORECASE
                    )
                    match_bloque = patron_bloque.search(texto_dia)
                    detalle_bloque = re.sub(r'\s+', ' ', match_bloque.group(1)).strip() if match_bloque else ""

                    if "disponible" in detalle_bloque.lower() and "(" not in detalle_bloque:
                        continue

                    ini_oc = parse_minutos(r_ini)
                    fin_oc = parse_minutos(r_fin)
                    if ini_oc is None or fin_oc is None:
                        continue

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
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()

        try:
            iniciar_sesion_sofiaplus(page, "Promoción y Rel. Corp.")
            cambiar_a_promocion_y_planeacion(page)

            frame_oferta = page.locator('iframe[name="contenido"], iframe#contenido, iframe').first.content_frame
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

            for _ in range(1, 26):
                filas_pag = leer_pagina_actual(scope_tabla)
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
    num_doc = (request.form.get('numero_documento') or '').strip()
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

    conexion = obtener_conexion()
    cursor = conexion.cursor()

    cursor.execute(
        "SELECT id, correo, numero_documento FROM usuarios WHERE correo = ? OR numero_documento = ?",
        (correo, num_doc)
    )
    existente = cursor.fetchone()

    if existente:
        if existente['correo'] == correo and existente['numero_documento'] == num_doc:
            cursor.execute("""
                UPDATE usuarios
                SET tipo_documento = ?,
                    nombres_apellidos = ?,
                    celular = ?,
                    tipo_vinculo_laboral = ?,
                    rol = ?,
                    password_hash = ?
                WHERE id = ?
            """, (tipo_doc, nombres, celular, vinculo, rol, password_hash, existente['id']))
            conexion.commit()
            conexion.close()
            return redirect(url_for('index'))

        conexion.close()
        return "Error: El número de documento o correo ya se encuentran registrados.", 400

    cursor.execute("""
        INSERT INTO usuarios (tipo_documento, numero_documento, nombres_apellidos, correo, celular, tipo_vinculo_laboral, rol, password_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (tipo_doc, num_doc, nombres, correo, celular, vinculo, rol, password_hash))
    conexion.commit()
    conexion.close()
    return redirect(url_for('index'))


@app.route('/login', methods=['POST'])
def login():
    correo = (request.form.get('correo') or '').strip().lower()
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


@app.route('/perfil')
def perfil_instructor():
    if 'usuario_id' not in session:
        return redirect(url_for('index'))

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE id = ?", (session['usuario_id'],))
    usuario = cursor.fetchone()
    conexion.close()
    if not usuario:
        return redirect(url_for('logout'))

    firma_ruta = (usuario['firma_ruta'] or '').strip() if 'firma_ruta' in usuario.keys() else ''
    firma_url = url_for('static', filename=firma_ruta) if firma_ruta else ''
    return render_template('perfil_instructor.html', usuario=dict(usuario), firma_url=firma_url)


@app.route('/perfil/firma', methods=['POST'])
def guardar_firma_perfil():
    if 'usuario_id' not in session:
        return redirect(url_for('index'))

    modo = (request.form.get('modo') or '').strip()
    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rel_path = None

    if modo == 'archivo':
        archivo = request.files.get('archivo_firma')
        if not archivo or not archivo.filename:
            return redirect(url_for('perfil_instructor'))
        ext = archivo.filename.rsplit('.', 1)[-1].lower() if '.' in archivo.filename else ''
        if ext not in EXTENSIONES_FIRMA:
            return "Formato de imagen no permitido.", 400
        nombre = f"firma_u{session['usuario_id']}_{uuid.uuid4().hex[:10]}.{ext}"
        archivo.save(os.path.join(CARPETA_FIRMAS, secure_filename(nombre)))
        rel_path = f"firmas/{nombre}"
    elif modo == 'canvas':
        rel_path = _guardar_data_url_firma(request.form.get('firma_data_url'), session['usuario_id'])

    if not rel_path:
        return redirect(url_for('perfil_instructor'))

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute(
        "UPDATE usuarios SET firma_ruta = ?, firma_actualizada_en = ? WHERE id = ?",
        (rel_path, ahora, session['usuario_id'])
    )
    conexion.commit()
    conexion.close()
    return redirect(url_for('perfil_instructor'))


@app.route('/firmar_formacion/<int:formacion_id>', methods=['POST'])
def firmar_formacion(formacion_id):
    if 'usuario_id' not in session:
        return jsonify({"ok": False, "error": "Sesión no iniciada."}), 401

    data = request.get_json(silent=True) or {}
    firma_canvas = (data.get('firma_data_url') or '').strip()
    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conexion = obtener_conexion()
    cursor = conexion.cursor()

    cursor.execute(
        "SELECT id, duracion, empresa, firmada FROM formaciones WHERE id = ? AND usuario_id = ?",
        (formacion_id, session['usuario_id'])
    )
    formacion = cursor.fetchone()
    if not formacion:
        conexion.close()
        return jsonify({"ok": False, "error": "Formación no encontrada."}), 404

    if not (formacion['empresa'] or '').strip():
        conexion.close()
        return jsonify({"ok": False, "error": "Debes asignar una empresa antes de firmar."}), 400

    match_dur = re.search(r'(\d+(?:[.,]\d+)?)', formacion['duracion'] or '')
    meta_horas = float(match_dur.group(1).replace(',', '.')) if match_dur else 0.0
    cursor.execute("SELECT COALESCE(SUM(horas_sesion), 0) AS total FROM cronograma WHERE formacion_id = ?", (formacion_id,))
    total_horas = float(cursor.fetchone()['total'] or 0.0)
    if meta_horas <= 0 or abs(total_horas - meta_horas) >= 0.01:
        conexion.close()
        return jsonify({"ok": False, "error": "El cronograma debe estar completo para firmar."}), 400

    cursor.execute("SELECT firma_ruta FROM usuarios WHERE id = ?", (session['usuario_id'],))
    usr = cursor.fetchone()
    firma_ruta = (usr['firma_ruta'] or '').strip() if usr and usr['firma_ruta'] else ''

    if not firma_ruta:
        if not firma_canvas:
            conexion.close()
            return jsonify({"ok": False, "error": "No tienes firma en tu perfil; dibújala en el recuadro o cárgala en Perfil."}), 400
        firma_ruta = _guardar_data_url_firma(firma_canvas, session['usuario_id'])
        if not firma_ruta:
            conexion.close()
            return jsonify({"ok": False, "error": "No se pudo procesar la firma dibujada."}), 400
        cursor.execute(
            "UPDATE usuarios SET firma_ruta = ?, firma_actualizada_en = ? WHERE id = ?",
            (firma_ruta, ahora, session['usuario_id'])
        )

    abs_firma = os.path.join(app.root_path, "static", firma_ruta)
    firma_hash = ""
    if os.path.exists(abs_firma):
        with open(abs_firma, "rb") as fh:
            firma_hash = hashlib.sha256(fh.read()).hexdigest()[:16]

    cursor.execute(
        """UPDATE formaciones
           SET firmada = 1, firma_snapshot = ?, firmada_en = ?, firma_hash = ?
           WHERE id = ? AND usuario_id = ?""",
        (firma_ruta, ahora, firma_hash, formacion_id, session['usuario_id'])
    )
    conexion.commit()
    conexion.close()

    return jsonify({
        "ok": True,
        "firma_url": url_for('static', filename=firma_ruta),
        "firmada_en": ahora,
        "firma_hash": firma_hash
    })


@app.route('/aspirantes/<int:formacion_id>', methods=['POST'])
def agregar_aspirante(formacion_id):
    if 'usuario_id' not in session:
        return jsonify({"ok": False, "error": "Sesión no iniciada."}), 401

    data = request.get_json(silent=True) or {}
    tipo_doc = (data.get('tipo_documento') or 'CC').strip()
    num_doc = (data.get('numero_documento') or '').strip()
    nombres = (data.get('nombres_apellidos') or '').strip()
    correo = (data.get('correo') or '').strip()
    telefono = (data.get('telefono') or '').strip()
    estado = (data.get('estado') or 'inscrito').strip().lower()

    if not num_doc or not nombres:
        return jsonify({"ok": False, "error": "Documento y nombre completo son obligatorios."}), 400

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("SELECT id, firmada FROM formaciones WHERE id = ? AND usuario_id = ?", (formacion_id, session['usuario_id']))
    form = cursor.fetchone()
    if not form or not form['firmada']:
        conexion.close()
        return jsonify({"ok": False, "error": "La formación debe estar firmada para registrar aspirantes."}), 400

    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        """INSERT INTO aspirantes (formacion_id, tipo_documento, numero_documento, nombres_apellidos, correo, telefono, estado, creado_en)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (formacion_id, tipo_doc, num_doc, nombres, correo, telefono, estado, ahora)
    )
    nuevo_id = cursor.lastrowid
    conexion.commit()
    conexion.close()

    return jsonify({
        "ok": True,
        "aspirante": {
            "id": nuevo_id,
            "tipo_documento": tipo_doc,
            "numero_documento": num_doc,
            "nombres_apellidos": nombres,
            "correo": correo,
            "telefono": telefono,
            "estado": estado
        }
    })


@app.route('/aspirantes/<int:aspirante_id>/eliminar', methods=['POST'])
def eliminar_aspirante(aspirante_id):
    if 'usuario_id' not in session:
        return jsonify({"ok": False, "error": "Sesión no iniciada."}), 401

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute(
        """DELETE FROM aspirantes
           WHERE id = ? AND formacion_id IN (SELECT id FROM formaciones WHERE usuario_id = ?)""",
        (aspirante_id, session['usuario_id'])
    )
    conexion.commit()
    conexion.close()
    return jsonify({"ok": True})


@app.route('/board')
def board():
    if 'usuario_id' not in session:
        return redirect(url_for('index'))

    conexion = obtener_conexion()
    cursor = conexion.cursor()

    cursor.execute("SELECT rol, coordinacion_asignada, jefe_inmediato, firma_ruta FROM usuarios WHERE id = ?", (session['usuario_id'],))
    u_row = cursor.fetchone()
    rol_actual = (u_row['rol'] if u_row and u_row['rol'] else session.get('rol') or 'instructor').strip().lower()
    coord_actual = (u_row['coordinacion_asignada'] if u_row and u_row['coordinacion_asignada'] else '').strip()
    jefe_actual = (u_row['jefe_inmediato'] if u_row and u_row['jefe_inmediato'] else '').strip()
    firma_ruta_usr = (u_row['firma_ruta'] if u_row and 'firma_ruta' in u_row.keys() and u_row['firma_ruta'] else '').strip()
    firma_url_usr = url_for('static', filename=firma_ruta_usr) if firma_ruta_usr else ''
    session['rol'] = rol_actual
    session['coordinacion_asignada'] = coord_actual

    parametros = obtener_parametros_sistema(cursor)
    permitir_programa_especial = (parametros.get('permitir_programa_especial', '1') == '1')
    exigir_empresa_obligatoria = (parametros.get('exigir_empresa_obligatoria', '0') == '1')

    # VISTA EXCLUSIVA DEL COORDINADOR
    if rol_actual == 'coordinador':
        if coord_actual:
            cursor.execute(
                """SELECT f.*, u.nombres_apellidos AS instructor_nombre, u.numero_documento AS instructor_documento, u.correo AS instructor_correo
                   FROM formaciones f
                   LEFT JOIN usuarios u ON f.usuario_id = u.id
                   WHERE LOWER(TRIM(COALESCE(f.coordinacion, ''))) = LOWER(TRIM(?))
                      OR LOWER(TRIM(COALESCE(f.jefe_inmediato, ''))) = LOWER(TRIM(?))
                      OR LOWER(TRIM(COALESCE(u.jefe_inmediato, ''))) = LOWER(TRIM(?))
                      OR f.usuario_id = ?
                   ORDER BY f.id DESC""",
                (coord_actual, session['nombres'], session['nombres'], session['usuario_id'])
            )
        else:
            cursor.execute(
                """SELECT f.*, u.nombres_apellidos AS instructor_nombre, u.numero_documento AS instructor_documento, u.correo AS instructor_correo
                   FROM formaciones f
                   LEFT JOIN usuarios u ON f.usuario_id = u.id
                   ORDER BY f.id DESC"""
            )

        formaciones_rows = cursor.fetchall()
        formaciones = []
        for f in formaciones_rows:
            f_dict = dict(f)
            cursor.execute("SELECT * FROM cronograma WHERE formacion_id = ? ORDER BY fecha ASC", (f['id'],))
            f_dict['sesiones'] = [dict(s) for s in cursor.fetchall()]
            formaciones.append(f_dict)

        programas_especiales = obtener_programas_especiales(cursor, solo_habilitados=False)
        cursor.execute("""
            SELECT id, nombres_apellidos, numero_documento, correo, tipo_vinculo_laboral, jefe_inmediato, coordinacion_asignada
            FROM usuarios
            WHERE LOWER(COALESCE(rol, 'instructor')) = 'instructor'
            ORDER BY nombres_apellidos ASC
        """)
        instructores = [dict(i) for i in cursor.fetchall()]

        conexion.close()

        return render_template(
            'coordinator_board.html',
            formaciones=formaciones,
            programas_especiales=programas_especiales,
            instructores=instructores,
            nombres=session['nombres'],
            rol=rol_actual,
            coordinacion_asignada=coord_actual,
            permitir_programa_especial=permitir_programa_especial,
            exigir_empresa_obligatoria=exigir_empresa_obligatoria
        )

    # VISTA DEL INSTRUCTOR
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
        cursor.execute("SELECT * FROM aspirantes WHERE formacion_id = ? ORDER BY id DESC", (f['id'],))
        f_dict['aspirantes'] = [dict(a) for a in cursor.fetchall()]
        formaciones.append(f_dict)

    programas_habilitados = obtener_programas_especiales(cursor, solo_habilitados=True)
    if not permitir_programa_especial:
        programas_habilitados = [p for p in programas_habilitados if p["nombre"] == "NINGUNO"]

    conexion.close()

    return render_template(
        'board.html',
        formaciones=formaciones,
        programas_especiales=programas_habilitados,
        nombres=session['nombres'],
        rol=rol_actual,
        coordinacion_asignada=coord_actual,
        jefe_inmediato=jefe_actual,
        permitir_programa_especial=permitir_programa_especial,
        exigir_empresa_obligatoria=exigir_empresa_obligatoria,
        firma_url_usr=firma_url_usr,
        tiene_firma=bool(firma_url_usr)
    )


@app.route('/coordinador/guardar_parametros', methods=['POST'])
def coordinador_guardar_parametros():
    if 'usuario_id' not in session:
        return redirect(url_for('index'))

    if (session.get('rol') or '').strip().lower() != 'coordinador':
        return "Error: Acceso exclusivo para coordinadores.", 403

    coordinacion_nombre = (request.form.get('coordinacion_asignada') or '').strip()
    permitir_especial = '1' if request.form.get('permitir_programa_especial') == '1' else '0'
    exigir_empresa = '1' if request.form.get('exigir_empresa_obligatoria') == '1' else '0'
    seleccionados_ids = set(request.form.getlist('programas_habilitados[]'))
    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conexion = obtener_conexion()
    cursor = conexion.cursor()

    if coordinacion_nombre:
        cursor.execute(
            "UPDATE usuarios SET coordinacion_asignada = ? WHERE id = ?",
            (coordinacion_nombre, session['usuario_id'])
        )
        session['coordinacion_asignada'] = coordinacion_nombre

    for clave, valor in [
        ('permitir_programa_especial', permitir_especial),
        ('exigir_empresa_obligatoria', exigir_empresa),
    ]:
        cursor.execute("""
            INSERT INTO parametros_sistema (clave, valor, actualizado_por, actualizado_en)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(clave) DO UPDATE SET
                valor = excluded.valor,
                actualizado_por = excluded.actualizado_por,
                actualizado_en = excluded.actualizado_en
        """, (clave, valor, session['usuario_id'], ahora))

    cursor.execute("SELECT id, nombre FROM programas_especiales")
    todos_programas = cursor.fetchall()
    for prog in todos_programas:
        pid_str = str(prog['id'])
        habilitado_val = 1 if pid_str in seleccionados_ids else 0
        cursor.execute("""
            UPDATE programas_especiales
            SET habilitado = ?, actualizado_por = ?, actualizado_en = ?
            WHERE id = ?
        """, (habilitado_val, session['usuario_id'], ahora, prog['id']))

    conexion.commit()
    conexion.close()
    return redirect(url_for('board'))


@app.route('/coordinador/agregar_programa_especial', methods=['POST'])
def coordinador_agregar_programa_especial():
    if 'usuario_id' not in session:
        return redirect(url_for('index'))

    if (session.get('rol') or '').strip().lower() != 'coordinador':
        return "Error: Acceso exclusivo para coordinadores.", 403

    nuevo_nombre = (request.form.get('nuevo_programa_especial') or '').strip().upper()
    if nuevo_nombre:
        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conexion = obtener_conexion()
        cursor = conexion.cursor()
        cursor.execute("""
            INSERT INTO programas_especiales (nombre, habilitado, actualizado_por, actualizado_en)
            VALUES (?, 1, ?, ?)
            ON CONFLICT(nombre) DO UPDATE SET
                habilitado = 1,
                actualizado_por = excluded.actualizado_por,
                actualizado_en = excluded.actualizado_en
        """, (nuevo_nombre, session['usuario_id'], ahora))
        conexion.commit()
        conexion.close()

    return redirect(url_for('board'))


@app.route('/registrar_formacion', methods=['POST'])
def registrar_formacion():
    if 'usuario_id' not in session:
        return redirect(url_for('index'))

    codigo_programa = (request.form.get('codigo_programa') or '').strip()
    jornada = (request.form.get('jornada') or 'Diurna').strip()
    programa_especial = (request.form.get('programa_especial') or 'NINGUNO').strip()

    conexion = obtener_conexion()
    cursor = conexion.cursor()

    cursor.execute("SELECT habilitado FROM programas_especiales WHERE nombre = ?", (programa_especial,))
    prog_row = cursor.fetchone()
    if not prog_row or prog_row['habilitado'] != 1:
        conexion.close()
        return """
            <script>
                alert('El programa especial seleccionado no está habilitado por la coordinación.');
                window.location.href = '/board';
            </script>
        """, 400

    info_coord = resolver_coordinacion_y_jefe(cursor, session['usuario_id'])
    conexion.commit()
    conexion.close()

    info_programa = consultar_sofiaplus(codigo_programa)

    if codigo_programa and info_programa:
        conexion = obtener_conexion()
        cursor = conexion.cursor()
        cursor.execute("""
            INSERT INTO formaciones (
                usuario_id, codigo_programa, programa, version, duracion, ficha,
                jornada, programa_especial, coordinacion, jefe_inmediato, estado
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'programada')
        """, (
            session['usuario_id'],
            codigo_programa,
            info_programa["nombre"],
            info_programa["version"],
            info_programa["duracion"],
            "Asignada por Sofia",
            jornada,
            programa_especial,
            info_coord["coordinacion"],
            info_coord["jefe_inmediato"]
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
                alert('¡Cruce de horario detectado en Sofia Plus! El instructor ya tiene ocupado en:\\n{detalle_cruces}');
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

    rol_actual = (session.get('rol') or 'instructor').strip().lower()
    if rol_actual == 'coordinador':
        cursor.execute("SELECT duracion, empresa FROM formaciones WHERE id = ?", (id,))
    else:
        cursor.execute("SELECT duracion, empresa FROM formaciones WHERE id = ? AND usuario_id = ?", (id, session['usuario_id']))
    formacion = cursor.fetchone()
    if not formacion:
        conexion.close()
        return "Error: Formación no encontrada.", 404

    if estado == 'en_ejecucion':
        params = obtener_parametros_sistema(cursor)
        if params.get('exigir_empresa_obligatoria') == '1' and not (formacion['empresa'] or '').strip():
            conexion.close()
            return """
                <script>
                    alert('La coordinación exige asociar una empresa antes de iniciar la formación.');
                    window.location.href = '/board';
                </script>
            """, 400

        coincidencia_duracion = re.search(r'(\d+(?:[.,]\d+)?)', formacion['duracion'])
        meta_horas = float(coincidencia_duracion.group(1).replace(',', '.')) if coincidencia_duracion else 0
        cursor.execute("SELECT COALESCE(SUM(horas_sesion), 0) AS total FROM cronograma WHERE formacion_id = ?", (id,))
        total_horas = cursor.fetchone()['total']
        if meta_horas <= 0 or abs(total_horas - meta_horas) >= 0.01:
            conexion.close()
            return "Error: Debe completar el cronograma antes de iniciar la formación.", 400

    if rol_actual == 'coordinador':
        cursor.execute("UPDATE formaciones SET estado = ? WHERE id = ?", (estado, id))
    else:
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
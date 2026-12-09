from flask import Flask, render_template, request, redirect, url_for, session
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash
from playwright.sync_api import sync_playwright
from datetime import datetime
import re

app = Flask(__name__)
app.secret_key = 'clave_secreta_sena_ctpi'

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
            estado TEXT DEFAULT 'programada',
            FOREIGN KEY (usuario_id) REFERENCES usuarios (id)
        )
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

# Función de automatización con Playwright para consultar Sofia Plus
def consultar_sofiaplus(codigo_programa):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        
        try:
            page.goto("http://senasofiaplus.edu.co/sofia-public/")
            frame = page.frame_locator("iframe")
            frame.locator('input[name="ingreso"]').fill('34567979')
            frame.locator('input[name="josso_password"]').fill('1234567910111Aj$')
            frame.locator('button:has-text("INGRESAR"), input[value="Ingresar"]').click()
            
            page.select_option('#seleccionRol\\:roles', label="Asesor de Red")
            page.evaluate("document.querySelector('#seleccionRol\\\\:roles').dispatchEvent(new Event('change', { bubbles: true }))")
            page.wait_for_load_state('networkidle')
            
            page.click('#menu_lateral a:has-text("Diseño Curricular")')
            page.click('#menu_lateral ul.nav-second-level a:has(span)')
            page.click('#menu_lateral a:has-text("Administracion de programas")')

            selector_tipo = '[id$="selTipoPrograma"]'
            try:
                page.wait_for_selector(selector_tipo, timeout=5000)
                page.select_option(selector_tipo, value="C")
                page.evaluate(f"document.querySelector('{selector_tipo}').dispatchEvent(new Event('change', {{ bubbles: true }}))")
            except:
                frame_contenido = page.frame_locator('iframe[name="contenido"], iframe[src*="disenocurricular"]')
                frame_contenido.locator(selector_tipo).wait_for(timeout=10000)
                frame_contenido.locator(selector_tipo).select_option("C")
            
            page.wait_for_load_state('networkidle')

            selector_estado = '[id$="selEstado"]'
            try:
                page.wait_for_selector(selector_estado, timeout=5000)
                page.select_option(selector_estado, value="3")
                page.evaluate(f"document.querySelector('{selector_estado}').dispatchEvent(new Event('change', {{ bubbles: true }}))")
            except:
                frame_contenido.locator(selector_estado).wait_for(timeout=10000)
                frame_contenido.locator(selector_estado).select_option("3")

            page.wait_for_load_state('networkidle')

            selector_nivel = '[id$="selNivelPrograma"]'
            try:
                page.wait_for_selector(selector_nivel, timeout=5000)
                page.select_option(selector_nivel, value="8")
                page.evaluate(f"document.querySelector('{selector_nivel}').dispatchEvent(new Event('change', {{ bubbles: true }}))")
            except:
                frame_contenido.locator(selector_nivel).wait_for(timeout=10000)
                frame_contenido.locator(selector_nivel).select_option("8")

            page.wait_for_load_state('networkidle')

            selector_codigo = '[id$="codigoPrograma"]'
            try:
                page.wait_for_selector(selector_codigo, timeout=5000)
                page.fill(selector_codigo, codigo_programa)
            except:
                frame_contenido.locator(selector_codigo).wait_for(timeout=10000)
                frame_contenido.locator(selector_codigo).fill(codigo_programa)

            selector_boton = '[id$="formAdmin:cmdlnkBuscar"]'
            try:
                page.wait_for_selector(selector_boton, timeout=5000)
                page.click(selector_boton)
            except:
                frame_contenido.locator(selector_boton).wait_for(timeout=10000)
                frame_contenido.locator(selector_boton).click()

            selector_detalle = '[id$="formTabla:dtProgramas:0:clConsultar"]'
            try:
                page.wait_for_selector(selector_detalle, timeout=5000)
                page.click(selector_detalle)
            except:
                frame_contenido.locator(selector_detalle).wait_for(timeout=10000)
                frame_contenido.locator(selector_detalle).click()

            page.wait_for_load_state('networkidle')

            try:
                page.wait_for_selector('[id$="denominacion"]', timeout=10000)
                nombre_val = page.locator('[id$="denominacion"]').inner_text()
                version_val = page.locator('[id$="version"]').inner_text()
                duracion_val = page.locator('[id$="duracionMaximaC"]').inner_text() + " Horas"
            except:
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

# Función de Playwright para verificar cruces de horarios y vigencia de contrato en Sofia Plus
def verificar_cruce_sofiaplus(nuevas_sesiones, usuario_id):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        
        try:
            # Consultar la cédula real del instructor actual en la base de datos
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

            page.goto("http://senasofiaplus.edu.co/sofia-public/")
            frame = page.frame_locator("iframe")
            frame.locator('input[name="ingreso"]').fill('34567979')
            frame.locator('input[name="josso_password"]').fill('1234567910111Aj$')
            frame.locator('button:has-text("INGRESAR"), input[value="Ingresar"]').click()
            
            page.select_option('#seleccionRol\\:roles', label="Gestión Desarrollo Curricular")
            page.evaluate("document.querySelector('#seleccionRol\\\\:roles').dispatchEvent(new Event('change', { bubbles: true }))")
            page.wait_for_load_state('networkidle')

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

            # Definir el frame de contenido correctamente dentro del try
            frame_contenido = page.frame_locator('iframe[name="contenido"], iframe[src*="disenocurricular"], iframe[src*="gesambiente"]')

            # 5. Hacer clic en el botón de búsqueda del instructor usando el selector seguro
            selector_pop = 'a[id$="popFuncionario"]'
            try:
                page.wait_for_selector(selector_pop, timeout=5000)
                page.click(selector_pop)
            except:
                frame_contenido.locator(selector_pop).wait_for(timeout=10000)
                frame_contenido.locator(selector_pop).click(force=True)

            page.wait_for_timeout(1500) # Esperar a que la ventana modal emerja

            # 6. Buscar el iframe anidado del modal (dialogContentfuncDialog) y rellenar la cédula
            selector_doc = 'input[id$="inputIdentificacion"]'
            selector_btn_buscar = 'input[id$="btnSearch"], input[id$="btnsearch"], input[value="Consultar"]'
            
            frame_modal_encontrado = None
            for f in page.frames:
                try:
                    if f.locator(selector_doc).count() > 0:
                        frame_modal_encontrado = f
                        break
                except:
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

            # 7. Hacer clic en el botón de selección del instructor en la tabla resultante (:cmdlnkShow o :imgSelec)
            selector_seleccionar = 'a[id$=":cmdlnkShow"], img[id$=":imgSelec"]'
            try:
                if frame_modal_encontrado:
                    frame_modal_encontrado.locator(selector_seleccionar).first.click(force=True)
                else:
                    frame_modal.locator(selector_seleccionar).first.click(force=True)
            except:
                page.click(selector_seleccionar)

            page.wait_for_timeout(2000) # Esperar a que se cierre el modal y cargue
            
            # 8. Hacer clic en el botón "Gestionar Tiempo"
            selector_gestionar_tiempo = 'input[id$="btoCrearContratoAction"], input[value="Gestionar Tiempo"]'
            try:
                frame_contenido.locator(selector_gestionar_tiempo).first.wait_for(timeout=10000)
                frame_contenido.locator(selector_gestionar_tiempo).first.click(force=True)
            except:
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
                    except:
                        continue

            if not target_scope:
                target_scope = frame_contenido

            tabla_contratos = target_scope.locator('table[id$="dtContratos"]').first
            tabla_contratos.wait_for(timeout=10000)

            # Ir primero a la última hoja de la tabla usando el control exacto dsContratoslast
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

                # Retroceder a la hoja anterior usando dsContratosprevious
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

            frame_disponibilidad = page.frame_locator('iframe[name="contenido"], iframe[src*="consultardisponibilidad"]')
            selector_doc_disp = 'input[id$="inputidentificacion"]'
            frame_disponibilidad.locator(selector_doc_disp).first.wait_for(state="visible", timeout=10000)
            frame_disponibilidad.locator(selector_doc_disp).first.fill(cedula_instructor)

            browser.close()
            return cruces_encontrados
            
        except Exception as e:
            print(f"Error verificando cruces en Sofia Plus: {e}")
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
    correo = request.form.get('correo').strip().lower()
    celular = request.form.get('celular')
    vinculo = request.form.get('tipo_vinculo_laboral')
    password = request.form.get('password')

    if not correo.endswith('@sena.edu.co'):
        return "Error: Solo se permite el registro con correos institucionales del SENA (@sena.edu.co).", 400

    password_hash = generate_password_hash(password)

    try:
        conexion = obtener_conexion()
        cursor = conexion.cursor()
        cursor.execute("""
            INSERT INTO usuarios (tipo_documento, numero_documento, nombres_apellidos, correo, celular, tipo_vinculo_laboral, password_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (tipo_doc, num_doc, nombres, correo, celular, vinculo, password_hash))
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
        return redirect(url_for('board'))
    else:
        return "Error: Correo o contraseña incorrectos.", 401

@app.route('/board')
def board():
    if 'usuario_id' not in session:
        return redirect(url_for('index'))
    
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute("SELECT * FROM formaciones WHERE usuario_id = ?", (session['usuario_id'],))
    formaciones_rows = cursor.fetchall()
    
    formaciones = []
    for f in formaciones_rows:
        f_dict = dict(f)
        cursor.execute("SELECT * FROM cronograma WHERE formacion_id = ? ORDER BY fecha ASC", (f['id'],))
        f_dict['sesiones'] = cursor.fetchall()
        formaciones.append(f_dict)
        
    conexion.close()

    return render_template('board.html', formaciones=formaciones, nombres=session['nombres'])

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

    # Empaquetamos las sesiones enviadas desde el formulario de manera segura
    nuevas_sesiones = []
    for f, hi, hf, hs in zip(fechas, horas_inicio, horas_fin, horas_sesion):
        if f and hi and hf and hs:
            nuevas_sesiones.append({
                "fecha": f, 
                "hora_inicio": hi, 
                "hora_fin": hf, 
                "horas_sesion": float(hs)
            })

    # Verificación de cruce mediante Playwright en Sofia Plus antes de guardar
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

    conexion.commit()
    conexion.close()

    return redirect(url_for('board'))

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

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))

if __name__ == '__main__':
    app.run(debug=True)
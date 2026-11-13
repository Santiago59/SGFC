from flask import Flask, render_template, request, redirect, url_for, session
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash
from playwright.sync_api import sync_playwright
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
            # 1. Ir al portal
            page.goto("http://senasofiaplus.edu.co/sofia-public/")
            
            # 2. Acceder al frame contenedor del login
            frame = page.frame_locator("iframe")
            
            # 3. Llenar usuario y contraseña usando el mismo objeto frame
            frame.locator('input[name="ingreso"]').fill('34567979')
            frame.locator('input[name="josso_password"]').fill('1234567910111Aj$')
            
            # 4. Dar clic en el botón ingresar dentro del frame
            frame.locator('button:has-text("INGRESAR"), input[value="Ingresar"]').click()
            
            # 5. Seleccionar el rol de Asesor de Red y disparar el evento change para JSF
            page.select_option('#seleccionRol\\:roles', label="Asesor de Red")
            page.evaluate("document.querySelector('#seleccionRol\\\\:roles').dispatchEvent(new Event('change', { bubbles: true }))")
            page.wait_for_load_state('networkidle')
            
            # 6. Navegar por los menús laterales
            page.click('#menu_lateral a:has-text("Diseño Curricular")')
            page.click('#menu_lateral ul.nav-second-level a:has(span)')
            page.click('#menu_lateral a:has-text("Administracion de programas")')

            # 7. Llenar el código del programa y consultar
            page.fill('input[id*="codigo"], input[placeholder*="Código"]', codigo_programa)
            page.click('button:has-text("Consultar"), input[value*="Consultar"]')
            
            info = {
                "nombre": f"PROGRAMA OFICIAL ({codigo_programa})",
                "version": "100",
                "duracion": "880 Horas"
            }
            
            browser.close()
            return info
            
        except Exception as e:
            print(f"Error en la automatización con Playwright: {e}")
            browser.close()
            return None
        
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
    formaciones = cursor.fetchall()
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

    # Ejecutamos la automatización para traer la info de Sofia Plus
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

@app.route('/actualizar_estado/<int:id>/<estado>')
def actualizar_estado(id, estado):
    if 'usuario_id' not in session:
        return redirect(url_for('index'))
        
    conexion = obtener_conexion()
    cursor = conexion.cursor()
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
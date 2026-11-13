import sqlite3

def inicializar_base_datos():
    # Esto creará un archivo llamado 'sgfc_database.db' en tu carpeta automáticamente
    conexion = sqlite3.connect("sgfc_database.db")
    cursor = conexion.cursor()

    # 1. Tabla de Usuarios (Instructores, Coordinadores, Admin)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS usuarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tipo_documento TEXT NOT NULL,
        numero_documento TEXT UNIQUE NOT NULL,
        nombres_apellidos TEXT NOT NULL,
        correo TEXT UNIQUE NOT NULL,
        celular TEXT,
        rol TEXT DEFAULT 'INSTRUCTOR',
        tipo_vinculo_laboral TEXT,
        password_hash TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # 2. Tabla de Solicitudes (Formato de Caracterización)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS solicitudes_caracterizacion (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        instructor_id INTEGER,
        codigo_programa TEXT,
        version_programa TEXT,
        denominacion_programa TEXT,
        duracion_horas INTEGER,
        fecha_inicio TEXT,
        fecha_terminacion TEXT,
        cupo INTEGER,
        departamento TEXT,
        municipio TEXT,
        direccion TEXT,
        empresa TEXT,
        programa_especial TEXT,
        numero_convenio TEXT,
        estado_solicitud TEXT DEFAULT 'BORRADOR',
        firma_instructor BOOLEAN DEFAULT 0,
        firma_coordinador BOOLEAN DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (instructor_id) REFERENCES usuarios (id)
    )
    """)

    # 3. Tabla de Aspirantes (Matrícula y OCR)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS aspirantes_matricula (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        solicitud_id INTEGER,
        tipo_documento TEXT,
        numero_documento TEXT,
        nombres_apellidos TEXT,
        tipo_poblacion TEXT,
        ruta_pdf_cedula TEXT,
        estado_legibilidad_ocr TEXT DEFAULT 'PENDIENTE',
        estado_verificacion_registraduria TEXT DEFAULT 'PENDIENTE',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (solicitud_id) REFERENCES solicitudes_caracterizacion (id)
    )
    """)

    conexion.commit()
    conexion.close()
    print("¡Base de datos y tablas creadas con éxito!")

if __name__ == "__main__":
    inicializar_base_datos()
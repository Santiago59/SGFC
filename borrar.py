import sqlite3

conexion = sqlite3.connect("sgfc_database.db")
cursor = conexion.cursor()

# Borra todos los registros de la tabla usuarios
cursor.execute("DELETE FROM usuarios;")
conexion.commit()
conexion.close()

print("¡Registros eliminados correctamente!")
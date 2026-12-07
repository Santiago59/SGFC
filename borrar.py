import sqlite3

def limpiar_base_de_datos():
    conexion = sqlite3.connect("sgfc_database.db")
    cursor = conexion.cursor()
    
    # Borrar registros respetando el orden de las llaves foráneas
    cursor.execute("DELETE FROM cronograma;")
    cursor.execute("DELETE FROM formaciones;")
    cursor.execute("DELETE FROM usuarios;")
    
    # Reiniciar los contadores autoincrementables (opcional)
    cursor.execute("DELETE FROM sqlite_sequence WHERE name IN ('cronograma', 'formaciones', 'usuarios');")
    
    conexion.commit()
    conexion.close()
    print("¡Base de datos limpiada con éxito!")

if __name__ == "__main__":
    limpiar_base_de_datos()
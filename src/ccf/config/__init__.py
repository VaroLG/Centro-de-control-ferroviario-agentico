"""Configuración centralizada.

Lee variables de entorno (.env) y expone un objeto de ajustes tipado.
Regla: ningún secreto ni URL fija en el código; todo pasa por aquí."""

import os

# Base por defecto si DATABASE_URL está vacía: un fichero SQLite en data/ (ignorado por git).
# La ruta es relativa a la carpeta desde la que se lanza el comando: ejecutar siempre desde la raíz.
URL_BASE_DATOS_POR_DEFECTO = "sqlite:///data/ccf.db"


def url_base_datos() -> str:
    """URL de conexión de SQLAlchemy, p. ej. 'sqlite:///data/ccf.db' o 'postgresql+psycopg://...'.

    Se lee en cada llamada (no al importar) para que un test pueda cambiar la variable de entorno.
    Nota: aquí solo se leen variables YA cargadas en el entorno; cargar el fichero .env queda pendiente.
    """
    # `or` cubre los dos casos: variable ausente y variable presente pero vacía (DATABASE_URL=).
    return os.environ.get("DATABASE_URL") or URL_BASE_DATOS_POR_DEFECTO

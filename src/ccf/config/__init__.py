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


# --- Fuentes de datos (valores por defecto = .env.example) ---------------------------------
RADAR_POR_DEFECTO = "https://radardetrenes.com/api/v1"
TRENALIA_POR_DEFECTO = "https://trenalia.org/api/v1"
RENFE_POR_DEFECTO = "https://gtfsrt.renfe.com"
USER_AGENT_POR_DEFECTO = "ccf-master-ia/0.1 (+https://github.com/VaroLG/Centro-de-control-ferroviario-agentico)"


def url_radar() -> str:
    return os.environ.get("RADARDETRENES_BASE_URL") or RADAR_POR_DEFECTO


def url_trenalia() -> str:
    return os.environ.get("TRENALIA_BASE_URL") or TRENALIA_POR_DEFECTO


def url_renfe() -> str:
    return os.environ.get("RENFE_BASE_URL") or RENFE_POR_DEFECTO


def user_agent() -> str:
    """User-Agent con contacto: lo piden RadarDeTrenes y Trenalia para no bloquear el tráfico."""
    return os.environ.get("HTTP_USER_AGENT") or USER_AGENT_POR_DEFECTO


# --- Logging (ccf/observability/logs.py) ------------------------------------------------------
def log_formato() -> str:
    """'json' (por defecto: lo leen Docker y Grafana/Loki) o 'texto' (legible al desarrollar)."""
    return (os.environ.get("LOG_FORMATO") or "json").lower()


def log_nivel() -> str:
    return os.environ.get("LOG_NIVEL") or "INFO"

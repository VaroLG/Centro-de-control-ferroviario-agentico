"""Configuración centralizada.

Lee variables de entorno (.env) y expone un objeto de ajustes tipado.
Regla: ningún secreto ni URL fija en el código; todo pasa por aquí."""

import os

from dotenv import load_dotenv


def cargar_env() -> None:
    """Carga el fichero .env (si existe) en las variables de entorno. Se llama al arrancar cada comando.

    - Busca `.env` en la carpeta desde la que se lanza el comando (la raíz del repo) y hacia arriba.
    - override=False: una variable que YA exista en el entorno manda sobre la del fichero. Así Docker
      (fase 9) o la CI pueden fijar valores sin que un .env olvidado los pise.
    - Se llama desde los `main()` y no al importar este módulo: los tests controlan el entorno ellos solos
      y nunca leen el .env real de quien los ejecuta.
    """
    load_dotenv(override=False)

# Base por defecto si DATABASE_URL está vacía: un fichero SQLite en data/ (ignorado por git).
# La ruta es relativa a la carpeta desde la que se lanza el comando: ejecutar siempre desde la raíz.
URL_BASE_DATOS_POR_DEFECTO = "sqlite:///data/ccf.db"


def url_base_datos() -> str:
    """URL de conexión de SQLAlchemy, p. ej. 'sqlite:///data/ccf.db' o 'postgresql+psycopg://...'.

    Se lee en cada llamada (no al importar) para que un test pueda cambiar la variable de entorno.
    Nota: aquí solo se leen variables YA cargadas en el entorno (el .env lo carga `cargar_env()`).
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


# --- API (ccf/api, fase 4) ----------------------------------------------------------------------
def api_clave() -> str | None:
    """Clave que exige la API para ESCRIBIR (hoy, cambiar umbrales): cabecera `X-API-Key` (ADR 0008).

    None si no está configurada: entonces la API rechaza toda escritura (falla "cerrada", no abierta).
    """
    return os.environ.get("CCF_API_KEY") or None


def api_host() -> str:
    """Interfaz donde escucha la API. 127.0.0.1 = solo este ordenador; en Docker (fase 9) será 0.0.0.0."""
    return os.environ.get("CCF_API_HOST") or "127.0.0.1"


def api_puerto() -> int:
    return int(os.environ.get("CCF_API_PUERTO") or 8000)


# --- UI (ccf/ui, fase 5) ------------------------------------------------------------------------
def api_url() -> str:
    """Dirección base de la API a la que habla la UI (la UI es solo cliente, ADR 0004).

    Se quita la barra final para poder concatenar rutas ("/estado") sin que salga "//estado".
    """
    return (os.environ.get("CCF_API_URL") or "http://127.0.0.1:8000").rstrip("/")


def ui_refresco_s() -> float:
    """Cada cuántos segundos se vuelve a pedir el estado a la API (refresco automático del panel)."""
    return float(os.environ.get("CCF_UI_REFRESCO_S") or 10)


# --- RAG: embeddings (ccf/rag/embeddings.py, fase 6, diseno_rag R5) ------------------------------
def embeddings_proveedor() -> str:
    """'local' (por defecto: modelo en el portátil, sin red al buscar), 'api' (endpoint compatible con
    OpenAI) o 'falso' (determinista, para tests y CI). Mismo patrón que LLM_PROVIDER (ADR 0001)."""
    return (os.environ.get("EMBEDDINGS_PROVIDER") or "local").lower()


def embeddings_modelo() -> str | None:
    """Nombre del modelo. Vacío = el de partida del proveedor (local: BAAI/bge-m3)."""
    return os.environ.get("EMBEDDINGS_MODEL") or None


def embeddings_api_url() -> str:
    """URL base del endpoint compatible con OpenAI, sin barra final (se le añade "/embeddings")."""
    return (os.environ.get("EMBEDDINGS_API_BASE_URL") or "https://api.openai.com/v1").rstrip("/")


def embeddings_api_clave() -> str | None:
    """Clave del endpoint. None vale para servidores locales (LM Studio, Ollama) que no la piden."""
    return os.environ.get("EMBEDDINGS_API_KEY") or None


def lexico_tipo() -> str:
    """Parte léxica de la búsqueda híbrida (diseno_rag R6): 'bm25' (por defecto hasta que el notebook 06
    decida) o 'disperso' (vector disperso de bge-m3)."""
    return (os.environ.get("LEXICO_TIPO") or "bm25").lower()


def qdrant_url() -> str | None:
    """URL de un servidor Qdrant (fase 9, contenedor). Vacía = Qdrant embebido en `vectorstore_ruta()` (R7)."""
    return os.environ.get("QDRANT_URL") or None


def vectorstore_ruta() -> str:
    """Carpeta del Qdrant embebido y de la ficha del índice (indice.json). Ignorada por git."""
    return os.environ.get("VECTORSTORE_RUTA") or "data/vectorstore"


def rag_umbral_rechazo() -> float | None:
    """Puntuación mínima de la reordenación para no rechazar (diseno_rag R8). Vacío = sin rechazo
    (hasta que el notebook 06 §5 la calibre)."""
    valor = os.environ.get("RAG_UMBRAL_RECHAZO")
    return float(valor) if valor else None


def rag_reordenador() -> str:
    """Modelo de reordenación (por defecto BAAI/bge-reranker-v2-m3), 'ninguno' para no reordenar o
    'falso' (tests y CI)."""
    return os.environ.get("RAG_REORDENADOR") or "BAAI/bge-reranker-v2-m3"

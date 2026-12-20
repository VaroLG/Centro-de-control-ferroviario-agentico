# syntax=docker/dockerfile:1
# Imágenes del centro de control (ADR 0014). Un solo Dockerfile con tres etapas ("targets"); cada servicio del
# compose elige la suya y así ni la UI ni el sondeo cargan con torch:
#   base → sondeo, migraciones y ccf-referencia (solo las dependencias base)
#   ui   → base + Streamlit (extra `ui`)
#   api  → base + agentes, RAG y modelos (extras `agentes`, `rag`, `rag-modelos`; torch de CPU en Linux)
#
# Construir una a mano, desde la raíz del repo (el "." final es el contexto: lo que filtra .dockerignore):
#   docker build -f docker/Dockerfile --target api -t ccf-api .
# Lo normal es dejar que las construya el docker-compose.yml de la raíz.

# ---------------------------------------------------------------------------------------------------------------
FROM python:3.12-slim AS base
# 3.12 = .python-version. La etiqueta sin parche recibe arreglos de seguridad al reconstruir; la versión menor
# (la que puede romper algo) queda fija.

# uv, copiado de su imagen oficial con versión fija: es un único binario, no hace falta instalarlo con pip.
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv

# UV_COMPILE_BYTECODE: compila los .pyc al instalar (el contenedor arranca antes).
# UV_LINK_MODE=copy: la caché de uv es un montaje aparte (ver --mount abajo) y no se puede enlazar desde ella.
# PYTHONUNBUFFERED: los logs salen al momento por `docker compose logs`, sin quedarse en un búfer.
# PATH: los comandos del proyecto (ccf-api, ccf-sondeo, alembic...) viven en el entorno que crea uv.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app
# El código usa rutas relativas a la raíz del repo (data/knowledge_base/siglas.yaml...): /app hace de raíz.

# Usuario sin privilegios (decisión 2026-12-14): si alguien abusara de la API, no sería root en el contenedor.
RUN useradd --create-home --uid 1000 ccf

# 1) Dependencias, ANTES de copiar el código. Docker guarda cada paso como una capa y la reutiliza mientras
#    no cambie lo que usa: esta solo depende de pyproject.toml y uv.lock, así que cambiar el código no la
#    repite. --mount=type=bind los ve sin copiarlos; --mount=type=cache guarda las descargas de uv entre
#    construcciones (no entra en la imagen).
#    --locked: falla si uv.lock no cuadra con pyproject.toml (la imagen sale exactamente de lo bloqueado).
#    --no-install-project: aún no está src/; --no-dev: ni pytest ni ruff en la imagen.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    uv sync --locked --no-dev --no-install-project

# 2) El proyecto (solo lo que deja pasar .dockerignore) y su instalación en el mismo entorno.
COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

# /datos: aquí montará el compose el volumen con ccf.db y conversaciones.db. Se crea con dueño ccf porque un
# volumen con nombre nuevo copia el dueño de la carpeta de la imagen: si no, el usuario ccf no podría escribir.
RUN mkdir /datos && chown ccf:ccf /datos

USER ccf
CMD ["ccf-sondeo"]

# ---------------------------------------------------------------------------------------------------------------
FROM base AS ui
# Instalar exige root (el entorno es de root); después se vuelve a ccf. `uv sync` con el extra AÑADE Streamlit
# a lo que ya había en base.
USER root
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra ui
USER ccf

# Streamlit lee su configuración de variables STREAMLIT_*:
# ADDRESS 0.0.0.0: escuchar fuera del contenedor (127.0.0.1 solo atendería al propio contenedor).
# HEADLESS: no intentar abrir un navegador ni preguntar el email en el primer arranque.
ENV STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
EXPOSE 8501
CMD ["ccf-ui"]

# ---------------------------------------------------------------------------------------------------------------
FROM base AS api
USER root
# Limitación conocida: este paso va después de copiar src/, así que cada cambio de código reinstala los extras (torch
# incluido) desde la caché de uv: unos segundos, sin descargar. Si molesta, separar dependencias y código
# como en base.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra agentes --extra rag --extra rag-modelos
USER ccf

# CCF_API_HOST 0.0.0.0: como Streamlit, escuchar fuera del contenedor (.env.example).
# HF_HOME: aquí monta el compose el volumen hf-modelos (lo llena el servicio `modelos`), en solo lectura.
# HF_HUB_OFFLINE: los modelos salen solo de esa caché; sin esto, huggingface_hub consulta la red y puede
#   intentar escribir en la caché, que es de solo lectura.
ENV CCF_API_HOST=0.0.0.0 \
    HF_HOME=/hf \
    HF_HUB_OFFLINE=1
EXPOSE 8000
CMD ["ccf-api"]

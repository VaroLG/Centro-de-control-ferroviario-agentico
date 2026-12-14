# 0014 — Contenedores: todo con `docker compose`, SQLite en un volumen y sin PostgreSQL
Fecha: 2026-12-14 · Estado: aceptada · Modifica: ADR 0006 (PostgreSQL descartado)

## Contexto
La fase 9 (opcional, plan_fases §9) pide imágenes para la API, la UI y la ingesta y un `docker-compose.yml` que lo
arranque todo junto con la monitorización de la fase 8. El ADR 0006 preveía pasar de SQLite a PostgreSQL al
contenerizar. La entrega es antes del 2026-12-20 y la recogida de métricas de 4 días tiene que correr a la vez.

## Opciones consideradas
1. **Base de datos**: A) SQLite en un volumen con nombre · B) PostgreSQL en su propio contenedor (el plan del ADR 0006).
2. **Imágenes**: A) un Dockerfile con 3 etapas (`base`, `ui`, `api`) · B) un Dockerfile por servicio.
3. **Qdrant**: A) embebido en la API, como en local · B) servidor en su propio contenedor.
4. **Modelos de Hugging Face** (bge-m3 y el reordenador gte, ~2,3 GB): A) montar la caché de Windows en solo
   lectura · B) descargarlos dentro de la imagen.
5. **Monitorización**: A) `include:` de `monitoring/docker-compose.yml` sin tocarlo · B) copiar sus servicios al
   compose de la raíz.
6. **Base inicial del volumen**: A) copia de `data/ccf.db` · B) vacía.

## Decisión
1-A, 2-A, 3-B, 4-A, 5-A y 6-A (Álvaro, 2026-12-13/14).
- **SQLite en el volumen `datos`, sin PostgreSQL**. En una sola máquina con disco, PostgreSQL no aporta nada: hay
  un único escritor (el sondeo) y SQLite en modo WAL deja leer a la API mientras tanto (ADR 0006). Haría falta con
  plataformas sin disco persistente o con varias réplicas de la API; queda para entonces (`DATABASE_URL` ya lo
  permite, el código no usa nada exclusivo de SQLite). Las conversaciones del chat (`conversaciones.db`) van en el
  mismo volumen.
- **Un Dockerfile, tres etapas** (`docker/Dockerfile`): `base` (sondeo, migraciones, `ccf-referencia`), `ui`
  (+ Streamlit) y `api` (+ agentes, RAG y torch). Así ni la UI ni el sondeo cargan con torch.
  - Dependencias antes que el código, para que cambiar `src/` no repita su capa; `uv sync --locked --no-dev`.
  - torch de CPU en Linux desde el índice de PyTorch (`[tool.uv.sources]`, marcador `sys_platform == 'linux'`):
    la rueda de PyPI arrastra varios GB de CUDA que aquí no se usan. En Windows no cambia nada.
  - Usuario sin privilegios (`ccf`, uid 1000) y `/datos` con su dueño, para que pueda escribir en el volumen.
- **`.dockerignore` como lista de permitidos**: excluye todo y deja pasar solo `pyproject.toml`, `uv.lock`,
  `README.md`, `src/`, Alembic y los datos que lee la API. Fuera quedan `.env`, las bases y los textos de Renfe,
  Ouigo e Iryo (no permiten redistribución; `ccf-indexar` los monta en solo lectura cuando hace falta).
- **Compose de la raíz** (`docker-compose.yml`, proyecto `ccf`): `migraciones` (Alembic, de un uso; sondeo y API
  esperan a que acabe bien), `sondeo`, `qdrant`, `api` y `ui`, más Prometheus y Grafana por `include:`.
  - Qdrant como servidor (`qdrant/qdrant:v1.20.2`, a juego con `qdrant-client` 1.20), sin puertos publicados:
    `ccf-indexar` puede escribir con la API en marcha. La ficha del índice (`indice.json`) va en el volumen `datos`.
  - Solo la API recibe el `.env` entero (claves del LLM y de escritura); los demás, solo las variables que usan.
  - Caché de Hugging Face de Windows montada en `/hf` en solo lectura, con `HF_HUB_OFFLINE=1`: el contenedor no
    descarga nada.
  - Puertos solo en 127.0.0.1; la API con healthcheck (`/health`) y la UI espera a que esté sana.
  - Sondeo, Qdrant, API y UI con `restart: unless-stopped`.

## Consecuencias
- `docker compose up -d --build` arranca el centro de control completo; `down` conserva los datos y `down -v` los
  borra (base, conversaciones, índice y métricas).
- No se puede arrancar a la vez que `ccf-todo` ni que `monitoring/` suelto: mismos puertos y dos sondeos (el
  cerrojo del puerto 47811 no cruza entre Windows y Docker) → 429 de RadarDeTrenes.
- El índice del RAG se rehace dentro del contenedor (`ccf-indexar`, ~25 min en CPU); el de `data/vectorstore/`
  (Qdrant embebido) no sirve para el servidor.
- La imagen `api` necesita la caché de Hugging Face ya descargada en el equipo (la primera vez, con `uv run
  ccf-indexar` en local).
- La ficha del índice vive aparte de su colección (volúmenes `datos` y `qdrant-datos`): si se borra solo uno, el
  RAG falla hasta reindexar (`shortcut` anotado en el compose).
- `tests/unit/test_docker.py` protege lo que no debe romperse: qué entra en la imagen, torch de CPU, puertos en
  127.0.0.1, etapas que existen y una sola base para migraciones, sondeo y API.

## Verificación (2026-12-14, en vivo con la base real; Álvaro)
- `docker compose up -d`: 6 servicios Up y la API `healthy`.
- Prometheus lee `host.docker.internal:8000`, que ahora es el puerto que publica el contenedor de la API.
- bge-m3 y gte cargan desde la caché en solo lectura y sin red.
- `ccf-indexar` en el contenedor: ~25 min, 1.445 fragmentos en el Qdrant servidor.
- Chat: `POST /consulta` responde 200 con fragmentos del RAG y herramientas (la API se llama a sí misma por
  localhost).
- Se corrigió por el camino: la ficha del índice daba `PermissionError` dentro de la imagen (es de root) y pasó al
  volumen (hay test).
- Aviso de Pydantic "Expected FragmentoEncontrado" al releer un turno del checkpointer: son dicts anidados, ya
  descrito en `conversaciones.TIPOS_GUARDADOS`; es ruido, no un fallo.
- Desde entonces la recogida de métricas de 4 días corre en este compose (hasta el ~2026-12-17).
- Tests: 928 rápidos en verde y ruff limpio.

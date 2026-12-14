# Centro de Control Ferroviario asistido por IA agéntica

Repositorio: https://github.com/VaroLG/Centro-de-control-ferroviario-agentico

Monitoriza el estado de la red ferroviaria española, detecta anomalías en retrasos e
incidencias y permite consultar en lenguaje natural tanto el estado actual como la
documentación de procedimientos (RAG con citas).

Punto de partida: [Trenes.pro](https://trenes.pro/) muestra qué ocurre en la red;
este proyecto añade la capa que **detecta, explica, consulta procedimientos y propone acciones**.

## Componentes

Plan de desarrollo por fases: [docs/plan_fases.md](docs/plan_fases.md)

| Componente | Dónde | Estado |
|---|---|---|
| Datos (ingesta + limpieza) | `src/ccf/ingestion`, `src/ccf/processing`, `src/ccf/storage` | ✅ fase 2 (`ccf-sondeo`; base con `alembic upgrade head`) |
| Detección de anomalías | `src/ccf/detection` | ✅ fase 3 (`ccf-referencia`; alertas en `ccf-sondeo`) |
| Agentes + guardrails | `src/ccf/agentes` | ✅ fase 7 (`POST /consulta`; chat en la UI; ADR 0012) |
| RAG | `src/ccf/rag`, `data/knowledge_base` | ✅ fase 6 (`ccf-indexar`; búsqueda en `src/ccf/rag/busqueda.py`) |
| API (FastAPI) | `src/ccf/api` | ✅ fase 4 (`ccf-api`; documentación en `/docs`, métricas en `/metrics`) |
| UI Streamlit (panel + consulta) | `src/ccf/ui` | ✅ fase 5: panel (`ccf-ui`, http://localhost:8501) |
| Monitorización | `src/ccf/api/metricas.py`, `monitoring/` | ✅ fase 8 (Prometheus + Grafana, http://localhost:3000; ADR 0013) |
| Contenedores (opcional) | `docker/`, `docker-compose.yml` | ✅ fase 9 (`docker compose up -d --build`; ADR 0014) |
| CI/CD e IaC (opcional) | `.github/workflows`, `infra/terraform` | ⏳ pendiente |

## Estructura

```
.
├── src/ccf/              # Código de la aplicación (src layout)
│   ├── config/           # Ajustes desde variables de entorno
│   ├── ingestion/        # Clientes de RadarDeTrenes, Trenalia, Renfe Data
│   ├── processing/       # Limpieza y esquema común
│   ├── storage/          # Persistencia e histórico
│   ├── detection/        # Reglas/estadística de anomalías (sin LLM)
│   ├── agents/           # Agentes: tools/, guardrails/, prompts/
│   ├── rag/              # Indexado y recuperación de procedimientos con citas
│   ├── api/              # Backend que consume la UI
│   ├── observability/    # Métricas, logs, trazas
│   └── ui/               # Panel de estado + chat
├── data/                 # raw/, processed/, knowledge_base/ (docs RAG), vectorstore/
├── tests/                # unit/ e integration/
├── notebooks/            # Exploración de las APIs y del dato
├── scripts/              # Tareas puntuales (ingesta, indexado RAG...)
├── monitoring/           # docker compose con Prometheus + Grafana y su panel aprovisionado
├── docker/               # Dockerfile (etapas base/ui/api); docker-compose.yml en la raíz
├── infra/terraform/      # Infraestructura como código (opcional)
├── .github/workflows/    # CI/CD (opcional)
└── docs/                 # Fuentes de datos, arquitectura, decisiones (ADR)
```

## Puesta en marcha

```bash
git clone https://github.com/VaroLG/Centro-de-control-ferroviario-agentico.git
cd Centro-de-control-ferroviario-agentico
uv sync --extra rag --extra rag-modelos --extra ui --extra agentes   # todo; `uv sync` a secas DESINSTALA los extras
cp .env.example .env       # y rellena los valores
uv run pytest
uv run ruff check .
```

Capa de datos (fase 2): crear la base y lanzar el sondeo (desde la raíz del repo):

```bash
uv run alembic upgrade head    # crea o actualiza las tablas (por defecto, SQLite en data/ccf.db)
uv run ccf-referencia --mes 2026-11   # referencia de retrasos LD (CSV de Trenalia; una vez por mes cerrado)
uv run ccf-sondeo --una-vez    # una vuelta: pide las fuentes, procesa y guarda
uv run ccf-sondeo              # una vuelta cada 10 s hasta Ctrl+C (logs JSON; LOG_FORMATO=texto para leerlos)
uv run ccf-api                 # API en http://127.0.0.1:8000 (documentación interactiva en /docs)
```

Panel (fase 5, ADR 0009). Necesita el extra `ui` (ya instalado arriba) y, en otras dos terminales, `ccf-sondeo` y `ccf-api`:

```bash
uv run ccf-ui                  # panel en http://localhost:8501 (CCF_API_URL y CCF_UI_REFRESCO_S en .env)
```

O los tres a la vez, en una sola terminal (logs mezclados; Ctrl+C los para; si uno cae, se paran todos). La salida
de los tres queda también en `data/logs/ccf-AAAA-MM-DD.log`:

```bash
uv run ccf-todo                # sondeo + API (http://127.0.0.1:8000) + panel y chat (http://localhost:8501)
```

Para buscar fallos del agente con datos reales, con `ccf-todo` en marcha (20 preguntas autogeneradas, ~25 min;
resultado en `data/evaluacion/resultados/en_vivo_*.jsonl`):

```bash
uv run python scripts/preguntar_agente.py
```

RAG (fase 6, ADR 0010-0011). Necesita los extras `rag` y `rag-modelos` (ya instalados arriba; `rag-modelos`
trae torch y la primera vez descarga bge-m3 y el reordenador de Hugging Face, unos 2,3 GB):

```bash
uv run ccf-indexar             # trocea data/knowledge_base e indexa en Qdrant embebido (data/vectorstore/)
```

Los textos de Renfe, Ouigo e Iryo no se pueden redistribuir y no están en git: descárgalos antes
siguiendo [data/knowledge_base/README.md](data/knowledge_base/README.md). Sin ellos el índice queda
incompleto y la búsqueda se niega a arrancar (`IndiceIncompatible`).

Agente (fase 7, ADR 0012). Necesita el extra `agentes` y el índice del RAG. Se configura en `.env` y lo sirve la
propia `ccf-api` (`POST /consulta`, `GET /conversaciones/{id}`); sin configurar, la API arranca igual y
`/consulta` responde 503:

```bash
LLM_PROVIDER=nvidia           # nvidia | groq | local (Ollama; LLM_BASE_URL para LM Studio u otra URL)
LLM_API_KEY=nvapi-...         # clave gratuita de build.nvidia.com (o de console.groq.com con groq)
LLM_MODEL=                    # vacío = el modelo por defecto del proveedor (Nemotron 3 Ultra en nvidia)
```

Nunca se cambia de proveedor ni de modelo automáticamente: si NVIDIA falla, pasar a Groq es editar el `.env`. Las
conversaciones se guardan en `data/conversaciones.db` (no se sube) y se borran tras 7 días sin uso
(`CONVERSACIONES_RETENCION_DIAS`).

Monitorización (fase 8, ADR 0013). Necesita Docker Desktop, `GRAFANA_ADMIN_PASSWORD` en `.env` y la API en
marcha (`ccf-todo` o `ccf-api`). Prometheus lee `/metrics` de la API cada 15 s y guarda 7 días de histórico:

```bash
docker compose --env-file .env -f monitoring/docker-compose.yml up -d   # `down` para pararlo
```

Grafana en http://localhost:3000 (sin login, solo lectura) y Prometheus en http://localhost:9090.

### Con Docker (fase 9, ADR 0014)

Todo el centro de control (sondeo, API con agente y RAG, panel, Qdrant, Prometheus y Grafana) en contenedores. Necesita
Docker Desktop, el `.env` relleno y los modelos de Hugging Face ya descargados en el equipo (se montan en solo lectura;
la primera vez, `uv run ccf-indexar` en local los descarga). **No a la vez que `ccf-todo` ni que `monitoring/`
suelto**: mismos puertos y dos sondeos.

```bash
docker compose up -d --build     # construye las imágenes y arranca todo (la base se crea sola en un volumen)
docker compose run --rm -v ./data/knowledge_base:/app/data/knowledge_base:ro api ccf-indexar   # índice RAG, ~25 min
docker compose logs -f api       # logs de un servicio
docker compose down              # para; los datos quedan en los volúmenes (`down -v` los BORRA)
```

Mismas direcciones que en local: panel http://localhost:8501, API http://localhost:8000/docs, Grafana
http://localhost:3000. La base es SQLite en un volumen con nombre (sin PostgreSQL) y Qdrant corre como servidor.

## Atribución de datos

- Datos originales: **Renfe** y **Adif**.
- [RadarDeTrenes](https://radardetrenes.com) como intermediario.
- [Trenalia](https://trenalia.org), CC BY 4.0, basado en datos públicos de Renfe y Adif.
- Mapas: © colaboradores de OpenStreetMap.

Detalle en [docs/fuentes_datos.md](docs/fuentes_datos.md).

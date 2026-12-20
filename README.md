# Centro de Control Ferroviario asistido por IA agéntica

Monitoriza en tiempo real la red ferroviaria española (Larga y Media Distancia y Cercanías), detecta anomalías en
retrasos e incidencias y responde en lenguaje natural sobre el estado de la red y sobre la normativa y las
condiciones de viaje, citando siempre la fuente.

Punto de partida: [Trenes.pro](https://trenes.pro/) muestra qué ocurre en la red; este proyecto añade la capa que
**detecta, explica y consulta procedimientos**.

## Qué hace

- **Datos en tiempo real** de tres fuentes cruzadas (RadarDeTrenes, Trenalia y GTFS-RT de Renfe), sondeadas cada
  10 s y unificadas en un esquema común, con limpieza de los fallos típicos de cada fuente.
- **Detección de anomalías por reglas**, sin LLM: 6 tipos de alerta (retraso, salto de posición, corredor,
  incidencia, pérdida de seguimiento y fallo de fuente) con umbrales por red y referencia histórica de cada tren.
- **Panel web** con mapa, indicadores de la red, tablas de retrasos e incidencias y alertas ordenadas por
  severidad, cada una con la evidencia de por qué saltó.
- **Asistente conversacional**: un agente LangGraph que consulta la API (trenes, estaciones, alertas, recorridos) y
  busca en la normativa ferroviaria y en las condiciones de los operadores (RAG), con guardrails y citas.
- **Observabilidad**: métricas de la API, del dato y del agente en Prometheus + Grafana, logs en JSON y trazas
  del agente en Langfuse (opcionales).

Arquitectura en una figura: [docs/arquitectura.md](docs/arquitectura.md). Las decisiones de diseño, con sus
alternativas y su porqué, están en [docs/decisiones/](docs/decisiones/) (ADR 0001-0014).

## Capturas

Panel: pestaña LD/MD con los indicadores de la red sobre el mapa y el detalle de un tren con lo que dice cada
fuente; tabla de alertas ordenada por severidad y, debajo, el porqué de una (una obra que corta la R2 de Rodalies,
cruzada con los trenes que llevan retraso); pestaña Cercanías, núcleo de Barcelona.

![Panel LD/MD con los indicadores y el detalle de un tren](docs/img/ui_panel_ld.png)
![Tabla de alertas y detalle de la alerta de la obra de la R2](docs/img/ui_panel_alertas.png)
![Pestaña Cercanías, núcleo de Barcelona](docs/img/ui_panel_cercanias.png)

Asistente: respuesta con la fuente citada ([D1]) y los detalles técnicos (herramienta usada, modelo, latencia y
tokens). Debajo, la traza de otra consulta en Langfuse: los 6 nodos del agente, con dos rondas de planificar y
herramientas.

![Asistente respondiendo sobre el corredor Barcelona-Madrid](docs/img/ui_asistente.png)
![Traza de una consulta en Langfuse: grafo de los 6 nodos](docs/img/langfuse_traza.png)

Grafana con 3 días de funcionamiento continuo en Docker (análisis en `notebooks/08_metricas_docker.ipynb`):

![Panel de Grafana, 3 días en Docker](docs/img/grafana_3dias_docker.png)

## Tecnologías

| Pieza | Tecnología | Por qué (ADR) |
|---|---|---|
| Lenguaje y entorno | Python 3.12, [uv](https://docs.astral.sh/uv/) | 0003 |
| Datos | SQLAlchemy + Alembic sobre SQLite (WAL) | 0006, 0014 |
| API | FastAPI | 0004, 0008 |
| Panel | Streamlit + pydeck | 0009 |
| RAG | Qdrant + sentence-transformers (bge-m3, reordenador gte) | 0010, 0011 |
| Agente | LangGraph + LLM por API compatible con OpenAI (NVIDIA Nemotron 3 Ultra por defecto; Groq o local) | 0002, 0012 |
| Observabilidad | Prometheus + Grafana, Langfuse | 0013 |
| Despliegue | Docker Compose; imágenes publicadas en GHCR | 0014 |
| Calidad | pytest, ruff, GitHub Actions | `.github/workflows/ci.yml` |

## Componentes

| Componente | Dónde | Cómo se lanza |
|---|---|---|
| Datos (ingesta + limpieza) | `src/ccf/ingestion`, `src/ccf/processing`, `src/ccf/storage` | `ccf-sondeo` (base con `alembic upgrade head`) |
| Detección de anomalías | `src/ccf/detection` | dentro de `ccf-sondeo`; referencia histórica con `ccf-referencia` |
| API | `src/ccf/api` | `ccf-api` (documentación en `/docs`, métricas en `/metrics`) |
| Panel y chat | `src/ccf/ui` | `ccf-ui` (http://localhost:8501) |
| RAG | `src/ccf/rag`, `data/knowledge_base` | `ccf-indexar` |
| Agente y guardrails | `src/ccf/agentes` | lo sirve `ccf-api` (`POST /consulta`) |
| Monitorización | `src/ccf/api/metricas.py`, `src/ccf/observability`, `monitoring/` | Prometheus + Grafana (http://localhost:3000) |
| Contenedores | `docker/`, `docker-compose.yml` | `docker compose up -d --build` |
| CI | `.github/workflows/ci.yml` | ruff + tests en cada push; imágenes Docker en GHCR desde `main` |

## Calidad y resultados

| Qué | Cifra | Dónde |
|---|---|---|
| Tests | 955 rápidos (+1 con torch) y 10 `lento`, en verde; ruff limpio | `tests/`, CI |
| RAG | Recall@5 = 0,94 sobre 7 documentos (bge-m3 + reordenador, umbral 0,5) | notebook 06, ADR 0011 |
| Agente | 41/41 en el escenario fijo; p50 33 s, p95 87 s | `scripts/evaluar_agente.py`, ADR 0012 |
| Vaivén de Cercanías | trenes con saltos atrás: 17 % → 3 % | `scripts/medir_vaiven.py` |
| 72 h en Docker | 0 errores 5xx; dato con más de 120 s: 3 min (0,07 %); hasta ~580 trenes a la vez | notebook 08 |

## Estructura

```
.
├── src/ccf/                 # Código de la aplicación (src layout, paquete `ccf`)
│   ├── config/              # Ajustes desde variables de entorno (.env)
│   ├── ingestion/           # Clientes de RadarDeTrenes, Trenalia y Renfe; bucle de sondeo (ccf-sondeo)
│   ├── processing/          # Normalización al esquema común (vaivén incluido), recorridos, validación
│   ├── storage/             # SQLAlchemy: tablas, conexión y repositorio (SQLite)
│   ├── detection/           # 6 tipos de alerta por reglas y umbrales, sin LLM; referencia de retrasos
│   ├── rag/                 # Troceado, embeddings, índice Qdrant, búsqueda con reordenador, evaluación
│   ├── agentes/             # Agente LangGraph: herramientas, guardrails, prompts, LLM, conversaciones
│   ├── api/                 # FastAPI: rutas/, esquemas, métricas para Prometheus (metricas.py)
│   ├── observability/       # Logs en JSON (logs.py)
│   ├── ui/                  # Streamlit: paginas/ (panel y chat), vistas/ (mapa, tablas, alertas, salud)
│   ├── cliente_api.py       # Cliente tipado de la API (lo usan el panel y el agente)
│   ├── evaluacion_agente.py # Evaluación del agente con un escenario fijo
│   └── todo.py              # ccf-todo: sondeo + API + panel en una terminal
├── migraciones/             # Alembic (6 migraciones del esquema)
├── data/                    # knowledge_base/ (corpus del RAG), evaluacion/ (preguntas y resultados),
│                            # metricas/ (CSV de Prometheus); bases, raw/ y vectorstore/ no se suben
├── tests/                   # unit/ e integration/, con fixtures/ de respuestas reales recortadas
├── notebooks/               # 01-03 exploración y detección, 06 RAG, 07 trenes congelados, 08 métricas en Docker
├── scripts/                 # Evaluaciones y mediciones puntuales (evaluar_*, medir_*, preguntar_agente)
├── docker/                  # Dockerfile (etapas base/ui/api); docker-compose.yml en la raíz
├── monitoring/              # Prometheus + Grafana con panel aprovisionado (para usarlo sin Docker del resto)
├── .github/workflows/       # CI: ruff, tests e imágenes Docker
└── docs/                    # Diseño, decisiones (ADR 0001-0014), fuentes de datos, img/ (capturas)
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

Capa de datos: crear la base y lanzar el sondeo (desde la raíz del repo):

```bash
uv run alembic upgrade head    # crea o actualiza las tablas (por defecto, SQLite en data/ccf.db)
uv run ccf-referencia --mes 2026-11   # referencia de retrasos LD (CSV de Trenalia; una vez por mes cerrado)
uv run ccf-sondeo --una-vez    # una vuelta: pide las fuentes, procesa y guarda
uv run ccf-sondeo              # una vuelta cada 10 s hasta Ctrl+C (logs JSON; LOG_FORMATO=texto para leerlos)
uv run ccf-api                 # API en http://127.0.0.1:8000 (documentación interactiva en /docs)
```

Panel (ADR 0009). Necesita el extra `ui` (ya instalado arriba) y, en otras dos terminales, `ccf-sondeo` y `ccf-api`:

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

RAG (ADR 0010-0011). Necesita los extras `rag` y `rag-modelos` (ya instalados arriba; `rag-modelos`
trae torch y la primera vez descarga bge-m3 y el reordenador de Hugging Face, unos 2,3 GB):

```bash
uv run ccf-indexar             # trocea data/knowledge_base e indexa en Qdrant embebido (data/vectorstore/)
```

#### Documentación del RAG: qué trae el repo y qué no

El corpus tiene 7 documentos ([data/knowledge_base/README.md](data/knowledge_base/README.md): origen, licencia y
enlace de cada uno). Solo 3 se pueden redistribuir:

| Documentos | En git y en la imagen Docker | Qué responde el agente con ellos |
|---|---|---|
| BOE (Ley del Sector Ferroviario, Reglamento de Circulación) y Reglamento (UE) 2021/782 | ✅ sí, libres | Normativa y derechos generales del viajero |
| Renfe (condiciones generales y compromiso de puntualidad), Ouigo e Iryo (condiciones generales) | ❌ no: sus licencias prohíben redistribuirlos | Condiciones concretas de cada operador |

Qué se puede hacer en cada caso:

- **Solo con lo que trae el repo**: `ccf-indexar` avisa de los 4 que faltan e indexa los 3 libres. El agente
  responde sobre normativa y derechos generales, pero no puede citar las condiciones de un operador porque no las
  tiene. En el log de la API queda el aviso `Índice sin …`.
- **Con los 7**: descarga los de Renfe, Ouigo e Iryo de los enlaces de
  [data/knowledge_base/README.md](data/knowledge_base/README.md), guárdalos con el nombre y la carpeta que indica
  y vuelve a lanzar `ccf-indexar`. Es la configuración con la que se evaluó el RAG (Recall@5 = 0,94).
- **Sin índice** (no se ha lanzado `ccf-indexar`): el agente sigue respondiendo sobre el estado de la red
  (trenes, retrasos, alertas), que va por la API; solo la búsqueda en la documentación responde que no está
  disponible. Si falta alguno de los 3 libres, también: el índice se considera roto y hay que reindexar.

Agente (ADR 0012). Necesita el extra `agentes` y el índice del RAG. Se configura en `.env` y lo sirve la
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

Monitorización (ADR 0013). Necesita Docker Desktop, `GRAFANA_ADMIN_PASSWORD` en `.env` y la API en
marcha (`ccf-todo` o `ccf-api`). Prometheus lee `/metrics` de la API cada 15 s y guarda 7 días de histórico:

```bash
docker compose --env-file .env -f monitoring/docker-compose.yml up -d   # `down` para pararlo
```

Grafana en http://localhost:3000 (sin login, solo lectura) y Prometheus en http://localhost:9090.

### Con Docker (ADR 0014)

Todo el centro de control (sondeo, API con agente y RAG, panel, Qdrant, Prometheus y Grafana) en contenedores. Necesita
Docker Desktop, el `.env` relleno y los modelos de Hugging Face ya descargados en el equipo (se montan en solo lectura;
la primera vez, `uv run ccf-indexar` en local los descarga). **No a la vez que `ccf-todo` ni que `monitoring/`
suelto**: mismos puertos y dos sondeos.

```bash
docker compose up -d --build     # construye las imágenes y arranca todo (la base se crea sola en un volumen)
docker compose run --rm -v ./data/knowledge_base:/app/data/knowledge_base:ro api ccf-indexar   # índice RAG con tu carpeta, ~25 min
docker compose run --rm api ccf-indexar   # o solo con los 3 documentos libres que trae la imagen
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

## Licencia

Código bajo licencia [MIT](LICENSE). Los datos y documentos de terceros conservan su propia licencia (ver
"Atribución de datos" y [data/knowledge_base/README.md](data/knowledge_base/README.md)).

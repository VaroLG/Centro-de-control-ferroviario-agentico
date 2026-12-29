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
| Panel público | `docker-compose.publico.yml` | [docs/despliegue_publico.md](docs/despliegue_publico.md) |
| CI | `.github/workflows/ci.yml` | ruff + tests en cada push; imágenes Docker (amd64 y arm64) en GHCR desde `main` |

## Calidad y resultados

| Qué | Cifra | Dónde |
|---|---|---|
| Tests | 976 rápidos (+1 con torch) y 10 `lento`, en verde; ruff limpio | `tests/`, CI |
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
└── docs/                    # Diseño, decisiones (ADR 0001-0015), fuentes de datos, img/ (capturas)
```

## Puesta en marcha

### Requisitos

- [uv](https://docs.astral.sh/uv/getting-started/installation/), que instala también Python 3.12:
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh                                # macOS y Linux
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"   # Windows
  ```
- Git. Docker (Docker Desktop, o Docker Engine con Compose v2) solo para la monitorización o el despliegue en
  contenedores.
- Disco: la instalación ligera (panel) es pequeña; la completa ocupa ~1,8 GB de entorno más ~2,3 GB de modelos.
- Para el asistente: una clave gratuita de [build.nvidia.com](https://build.nvidia.com) o de
  [console.groq.com](https://console.groq.com), o un modelo local con Ollama o LM Studio.

### Configuración (`.env`)

```bash
cp .env.example .env
```

Casi todo tiene un valor por defecto válido. Lo que hay que rellenar depende de lo que vayas a usar:

| Variable | Cuándo hace falta |
|---|---|
| `HTTP_USER_AGENT` | Siempre: pon tu correo real (RadarDeTrenes pide un contacto en el User-Agent) |
| `LLM_PROVIDER`, `LLM_API_KEY` (y `LLM_MODEL`, opcional) | Solo para el asistente. Vacías: la API arranca igual y `/consulta` responde 503 |
| `GRAFANA_ADMIN_PASSWORD` | Opcional: solo para editar paneles de Grafana (mirarlos no pide login) |
| `CCF_API_KEY` | Solo para cambiar umbrales por la API (`PUT /umbrales`) |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | Opcionales: trazas del agente en Langfuse |

### Arranque rápido: el panel, sin claves

Datos en tiempo real, detección de alertas, API y panel, sin el asistente (no hace falta ninguna clave):

```bash
git clone https://github.com/VaroLG/Centro-de-control-ferroviario-agentico.git
cd Centro-de-control-ferroviario-agentico
uv sync --extra ui
cp .env.example .env           # pon tu correo en HTTP_USER_AGENT
uv run alembic upgrade head    # crea la base (SQLite en data/ccf.db)
uv run ccf-todo                # sondeo + API + panel en una terminal; Ctrl+C lo para todo
```

Panel en http://localhost:8501 (los primeros trenes aparecen en unos segundos) y API en
http://127.0.0.1:8000/docs. La salida queda también en `data/logs/ccf-AAAA-MM-DD.log`.

Opcional: la referencia histórica de retrasos de Larga Distancia, para que las alertas también avisen cuando un
tren va peor de lo que suele (sin ella se usan solo los umbrales fijos). Usa el último mes ya cerrado:

```bash
uv run ccf-referencia --mes AAAA-MM   # p. ej. el mes anterior al actual
```

### Instalación completa: asistente y RAG

```bash
uv sync --extra rag --extra rag-modelos --extra ui --extra agentes   # todo; `uv sync` a secas DESINSTALA los extras
uv run ccf-indexar             # trocea data/knowledge_base e indexa en Qdrant embebido (data/vectorstore/)
uv run ccf-todo
```

`rag-modelos` trae torch, y la primera vez se descargan de Hugging Face bge-m3 y el reordenador (unos 2,3 GB).
Rellena `LLM_*` en `.env` (ver abajo) y el chat del panel queda activo.

Cada proceso también se puede lanzar por separado, en su propia terminal:

```bash
uv run ccf-sondeo --una-vez    # una vuelta: pide las fuentes, procesa y guarda
uv run ccf-sondeo              # una vuelta cada 10 s hasta Ctrl+C (logs JSON; LOG_FORMATO=texto para leerlos)
uv run ccf-api                 # API en http://127.0.0.1:8000 (documentación interactiva en /docs)
uv run ccf-ui                  # panel en http://localhost:8501 (CCF_API_URL y CCF_UI_REFRESCO_S en .env)
```

Tests y linter:

```bash
uv run pytest -m "not lento"   # los `lento` necesitan los modelos y el corpus completo
uv run ruff check .
```

Para buscar fallos del agente con datos reales, con `ccf-todo` en marcha (20 preguntas autogeneradas, ~25 min;
resultado en `data/evaluacion/resultados/en_vivo_*.jsonl`):

```bash
uv run python scripts/preguntar_agente.py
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

Monitorización (ADR 0013). Necesita Docker y la API en
marcha (`ccf-todo` o `ccf-api`). Prometheus lee `/metrics` de la API cada 15 s y guarda 7 días de histórico:

```bash
docker compose --env-file .env -f monitoring/docker-compose.yml up -d   # `down` para pararlo
```

Grafana en http://localhost:3000 (sin login, solo lectura) y Prometheus en http://localhost:9090.

### Con Docker (ADR 0014)

Todo el centro de control (sondeo, API con agente y RAG, panel, Qdrant, Prometheus y Grafana) en contenedores. Las
imágenes se publican en GitHub Container Registry desde `main` (`ghcr.io/varolg/ccf-base`, `-ui` y `-api`).
**No a la vez que `ccf-todo` ni que `monitoring/` suelto**: mismos puertos y dos sondeos.

Solo hace falta Docker: ni uv ni Python en tu equipo.

1. `.env` creado a partir de `.env.example` (ver la tabla de arriba).
2. Arrancar. La primera vez, el servicio `modelos` descarga dentro de Docker los dos modelos del RAG (bge-m3 y el
   reordenador gte, ~2,3 GB) en el volumen `hf-modelos`; las siguientes ya están y tarda segundos. Mientras tanto
   el panel y la API ya funcionan:
   ```bash
   docker compose pull              # descarga las imágenes ya construidas (o `up -d --build` para construirlas tú)
   docker compose up -d             # arranca todo (la base se crea sola en un volumen)
   docker compose wait modelos      # espera a que terminen de descargarse los modelos (progreso: logs -f modelos)
   ```
3. Crear el índice de la documentación, una vez (necesita los modelos del paso 2):
   ```bash
   docker compose run --rm api ccf-indexar   # con los 3 documentos libres que trae la imagen
   ```
4. Del día a día:
   ```bash
   docker compose logs -f api       # logs de un servicio
   docker compose down              # para; los datos quedan en los volúmenes (`down -v` los BORRA)
   ```

**Solo trenes, sin documentación.** Si no quieres descargar los modelos, pon `DESCARGAR_MODELOS_RAG=no` en `.env`
y sáltate el paso 3. Funcionan el sondeo, las alertas, el panel y el asistente para el estado de la red (trenes,
retrasos, alertas); solo la búsqueda en la normativa responde que no está disponible.

**Qué documentos incluye.** La imagen trae solo los 3 de libre distribución: la Ley del Sector Ferroviario y el
Reglamento de Circulación Ferroviaria (BOE) y el Reglamento (UE) 2021/782 de derechos de los viajeros. Las
condiciones de **Renfe** (que cubren también Avlo), **Ouigo** e **Iryo** prohíben su redistribución: si quieres
que el asistente responda sobre ellas, descárgalas tú de los enlaces de
[data/knowledge_base/README.md](data/knowledge_base/README.md), guárdalas con el nombre y la carpeta que indica e
indexa montando tu carpeta:
```bash
docker compose run --rm -v ./data/knowledge_base:/app/data/knowledge_base:ro api ccf-indexar   # los 7, ~25 min
```

Mismas direcciones que en local: panel http://localhost:8501, API http://localhost:8000/docs, Grafana
http://localhost:3000. La base es SQLite en un volumen con nombre (sin PostgreSQL) y Qdrant corre como servidor.
Las imágenes valen para `amd64` y `arm64`: Docker elige sola la de tu procesador.

## Problemas frecuentes

- **El asistente responde "el modelo de lenguaje no responde"**: el proveedor del LLM no contesta. Mira
  `docker compose logs api` (o la terminal de `ccf-api`). Si NVIDIA da `DEGRADED function cannot be invoked`, su
  servicio para ese modelo está caído: espera, o cambia de proveedor en `.env` (`LLM_PROVIDER=groq` y su clave) y
  reinicia la API (`docker compose up -d --force-recreate api`). El proyecto nunca cambia de proveedor solo.
- **`/consulta` responde 503**: falta `LLM_PROVIDER` o `LLM_API_KEY`, o el extra `agentes`.
- **Errores 429 de RadarDeTrenes**: hay dos sondeos a la vez (`ccf-todo` y Docker). Deja solo uno.
- **Las respuestas sobre normativa dicen que la documentación no está disponible**: falta el índice (`ccf-indexar`)
  o, en Docker, los modelos: mira `docker compose logs modelos` (¿terminó?, ¿`DESCARGAR_MODELOS_RAG=no`?).
- **`uv sync` ha quitado Streamlit o torch**: `uv sync` sin `--extra` desinstala los extras; repítelo con los que uses.

## Limitaciones y seguridad

- Pensado para **una máquina**: SQLite con un solo proceso de sondeo que escribe. Para varias réplicas habría que
  pasar a PostgreSQL (`DATABASE_URL` ya lo admite) y repartir el sondeo.
- El índice del RAG vive en dos volúmenes (`qdrant-datos` y la ficha `indice.json` en `datos`): si se borra solo uno,
  hay que volver a lanzar `ccf-indexar`.
- Los puertos se publican solo en `127.0.0.1` y los contenedores no corren como root. Grafana es de solo lectura sin
  login y Prometheus no tiene autenticación: **no los expongas a internet** sin un proxy inverso con TLS y control de
  acceso. Para publicar solo el panel, con túnel, aforo y sin chat: [docs/despliegue_publico.md](docs/despliegue_publico.md).
- La CI no prueba los modelos reales del RAG (se descargarían ~2,3 GB en cada ejecución): esos tests son `lento` y
  se pasan en local.

## Atribución de datos

- Datos originales: **Renfe** y **Adif**.
- [RadarDeTrenes](https://radardetrenes.com) como intermediario.
- [Trenalia](https://trenalia.org), CC BY 4.0, basado en datos públicos de Renfe y Adif.
- Mapas: © colaboradores de OpenStreetMap.

Detalle en [docs/fuentes_datos.md](docs/fuentes_datos.md).

## Licencia

Código bajo licencia [MIT](LICENSE). Los datos y documentos de terceros conservan su propia licencia (ver
"Atribución de datos" y [data/knowledge_base/README.md](data/knowledge_base/README.md)).

# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-14 (fase 9 en curso, reducida: pasos 1-3 hechos; la recogida corre en Docker)

## Cómo trabajamos
- Una conversación por fase; al cerrarla, Claude da el mensaje de arranque (plantilla en docs/plan_fases.md).
- Preguntar antes de cada decisión de diseño; código con comentarios pedagógicos; análisis de datos en notebook reproducible.
- Commits cortos, sin Co-Authored-By, los hace Álvaro (desde la VM git deja .lock: no hay permiso de borrado).
- El documento explicativo de la entrega lo redacta Álvaro, no la IA.

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA): centro de control ferroviario con IA agéntica
(datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización).

## Objetivo actual
Fases 0-8 ✅. En curso: fase 9 reducida (plan_fases §9). Pasos: 1 Dockerfile ✅ · 2 docker-compose.yml raíz ✅ ·
3 prueba en vivo ✅ (2026-12-14; la recogida sigue en Docker) · 4 cierre (ADR 0014).

## Decisiones (una línea; el detalle está en el ADR o documento citado)
- 2026-12-01 · Python, src layout, paquete `ccf`; detección determinista separada de agentes (solo lectura) · ADR 0001-0004
- 2026-12-02 · Sondeo 10 s, SQLite → PostgreSQL en fase 9, fuentes por dato, esquema en español · ADR 0005-0007, esquema_datos
- 2026-12-03 · Alertas (7 tipos, umbrales por segmento) · esquema_datos §6, notebook 03
- 2026-12-03 · API FastAPI, PUT umbrales con X-API-Key, /metrics · ADR 0008 · UI Streamlit (extra `ui`) · ADR 0009, diseno_ui
- 2026-12-04/08 · RAG: un chatbot técnico + viajero, 7 documentos, troceado por estructura (1.500/200), Qdrant
  embebido (solo la colección ccf_bge-m3), bge-m3 denso + reordenador gte (20 candidatos) + umbral 0,5; Recall@5 0,94,
  ~10 s/pregunta en CPU · ADR 0010-0011, diseno_rag, notebook 06, scripts/evaluar_rag.py
- 2026-12-09 · Agentes: NVIDIA Nemotron 3 Ultra con razonamiento (Groq de respaldo manual; nunca cambio silencioso),
  herramientas por HTTP, guardrails en 3 capas, grafo acotado, conversaciones en SqliteSaver; 180 s por consulta,
  60 s y 1 reintento por llamada · ADR 0012, diseno_agentes A1-A15
- 2026-12-09/11 · Datos para el agente: recorrido LD (paradas_recorrido, migraciones 5-6; hora de paso ≈ prevista +
  retraso actual), Cercanías congelados → obsoletos, un solo sondeo (puerto 47811), dos flotas de Radar en una
  petición (cuota 10/min), cierre por destino con 5 min (parpadeo), Radar–Trenalia por código + origen · esquema_datos,
  notebooks 07, scripts/medir_*.py, no_repetir
- 2026-12-11/12 · Revisión del agente por tipos de pregunta (docs/mapa_preguntas_agente.md): aporta siempre lo que
  sabe; `fuera` solo lo no ferroviario, otras redes y lo personal imposible; 8 herramientas (trenes_entre nueva) ·
  plan_agentes Tareas 1-11, docs/revision_agente_2026-12-11.md
- 2026-12-11 · Vaivén de Renfe (Cercanías vuelve a la estación anterior ~40 s): se ignora salvo que dure 5 min ·
  normalizacion.sin_vaiven, scripts/medir_vaiven.py. Comprobado en vivo el 2026-12-13: Cercanías con saltos atrás
  17 % → 2 %, mediana 40 s → 280 s (los que quedan: reinicios y correcciones >= 5 min; docstring del script)
- 2026-12-12 · Evaluación del agente (41 preguntas, escenario fijo): 41/41, p50 33 s, p95 87 s · ADR 0012.
  Incidencias sin frases de inyección antes del LLM (guardrails.sin_ordenes). Scripts de evaluación aguantan el 429.
- 2026-12-13 · Monitorización: métricas del dato las calcula /metrics leyendo la base (estado_fuentes, trenes,
  alertas); caída = la última petición falló; endpoints sin actividad en 25 h no se publican; docker compose;
  panel aprovisionado en el repo; coste del LLM estimado en Grafana (tokens × precio de variable); Grafana anónimo
  de solo lectura; Prometheus con 7 d en volumen; arranque aparte de ccf-todo · ADR 0013
- 2026-12-13/14 · Fase 9 reducida: SQLite en volumen con nombre, SIN PostgreSQL (no hace falta en una VM con disco;
  sí en plataformas sin disco persistente o con varias réplicas: queda para entonces). Un Dockerfile con 3 etapas
  (base/ui/api), torch de CPU por [tool.uv.sources] (solo Linux), caché HF de Windows montada en solo lectura,
  servicio `migraciones` de un uso, conversaciones SQLite en volumen, `include:` de monitoring/ sin tocarlo,
  .dockerignore como lista de permitidos (fuera .env, bases y Renfe/Ouigo/Iryo), usuario sin privilegios · ADR 0014
- 2026-12-14 · Compose: Qdrant como servidor (qdrant/qdrant:v1.20.2, sin puertos); base del volumen = copia de
  ccf.db tras la recogida; solo la API recibe el .env entero (los demás, sus variables); puertos en 127.0.0.1 · ADR 0014

## Estado
- 928 tests rápidos (+1 que necesita torch: extra `rag-modelos`) + 10 `lento` en verde (2026-12-14), ruff limpio,
  6 migraciones, CI con extra `rag` y `-m "not lento"`. Tests con Streamlit: `pytest.importorskip("streamlit")`.
- Clon limpio probado (2026-12-13): `uv sync` con todos los extras, ccf-todo y el chat responden; conversaciones.db
  se crea sola. Corpus RAG en data/knowledge_base/; Renfe/Ouigo/Iryo solo en local (en un clon, el RAG no tiene
  índice completo).
- Monitorización: con ccf-todo en marcha y Docker Desktop abierto, `docker compose --env-file .env -f
  monitoring/docker-compose.yml up -d` → Grafana http://localhost:3000 (panel "Centro de control:
  monitorización"), Prometheus http://localhost:9090. Captura: docs/img/panel_grafana_2026-12-13.png.
- Revisión en vivo del agente: `scripts/preguntar_agente.py [--amplia]` con ccf-todo en marcha; Claude revisa el
  JSONL, data/logs y data/conversaciones.db. Evaluación fija: `scripts/evaluar_agente.py` (ccf-todo PARADO: Qdrant).
- Docker en vivo (2026-12-14): 6 servicios Up, api healthy; Prometheus lee host.docker.internal:8000; caché HF en
  solo lectura + offline carga bge-m3 y gte; ccf-indexar en contenedor ~25 min (1.445 fragmentos); chat 200 con RAG
  y herramientas (la API se llama a sí misma por localhost). Aviso Pydantic "Expected FragmentoEncontrado" al releer
  un turno con fragmentos del checkpointer (dicts anidados, ya descrito en conversaciones.TIPOS_GUARDADOS): ruido.

## Pendientes (anotados, sin hacer)
- Al acabar la recogida de 4 días: `medir_vaiven.py --desde "2026-12-13 20:00"` → cifra definitiva del vaivén.
- NVIDIA gratuito: a ratos 429 o llamadas colgadas 60 s (Atocha, 2026-12-13: se pasó de 180 s por 3 s).
- Agente: "el AVE de las 10" sin respuesta (no hay horario cargado); id interno en historial_tren (A-D10); con
  "Medina del Campo" da las dos estaciones en vez de preguntar (A-D18). Latencia 18-142 s.
- Datos: núcleo "45" sin traducir; 5 LD con /stops fallido 3 veces sin 429 (causa sin mirar); confirmar con
  trip_updates de Renfe que un congelado no es avería real; /stops trae la hora REAL (`actualDeparture`), sin usar.
- UI: menores en diseno_ui §7b; corredor RFIG si hace falta; Iryo/Ouigo con horario GTFS (¿NAP?).
- Monitorización: los nodos del grafo pierden su primera medida en el p95 por nodo (solo `total` nace a 0;
  shortcut en metricas.preparar_agente). Retoques del panel: en el JSON, nunca en la UI de Grafana.
- Repo: `pydantic>=2.12` en pyproject (usa `exclude_computed_fields`); el lock del buscador no protege dos procesos
  sobre el mismo Qdrant embebido; avisos LF/CRLF (`git config core.autocrlf input`).

## Próximo paso concreto
Entrega antes del 2026-12-20. Recogida de métricas hasta el ~17 **dentro de Docker** (opción B, 2026-12-14 00:46):
`docker compose up -d` (raíz) con la base copiada de ccf.db; ccf-todo y monitoring/ PARADOS (nunca a la vez: puertos
y dos sondeos). PC sin suspender, nunca `down -v`. Las primeras horas (13 noche → 14 00:45) están en el volumen de
ccf-monitorizacion; el resto, en el Prometheus del compose raíz. En el notebook 08: anotar que se midió en Docker.
Hacia el 17: notebook 08 (Prometheus /api/v1/query_range: día/noche, picos, caídas, latencias), conversación nueva.
Fase 9: paso 3 verificado en vivo (2026-12-14) → falta paso 4 (cierre: ADR 0014, plan_fases, README, ESTADO
resumido a ~60 líneas). Para volver a ccf-todo: `docker compose down` y `uv sync` (lanzadores .exe borrados).
Siempre `uv sync --extra rag --extra rag-modelos --extra ui --extra agentes`.

## Mapa de archivos
- Repo: https://github.com/VaroLG/Centro-de-control-ferroviario-agentico · README.md → visión general y puesta en marcha
- docs/plan_agentes.md (fase 7, tareas 1-11) · docs/mapa_preguntas_agente.md · docs/plan_fases.md · docs/decisiones/ (ADR) · docs/fuentes_datos.md · docs/esquema_datos.md · docs/diseno_ui.md · docs/diseno_rag.md · docs/diseno_agentes.md (§9 = verificación)
- docs/no_repetir.md → trampas ya resueltas por área (leer la del área que se toque)
- monitoring/ → docker-compose.yml (Prometheus + Grafana), prometheus/prometheus.yml, grafana/provisioning/
- docker-compose.yml (raíz: todo + include de monitoring/) · docker/Dockerfile (etapas base/ui/api) · .dockerignore
  (lista de permitidos) · tests/unit/test_docker.py
- docs/auditoria_ponytail_2026-12-09.md → auditoría del repo (8 puntos, subsanada el 2026-12-09)
- src/ccf/: ingestion/ · processing/ · detection/ · storage/ (+ migraciones/) · api/ · cliente_api.py · ui/ · rag/ (busqueda.buscar() es la entrada) · agentes/ (servicio.ServicioAgente es la entrada)
- data/knowledge_base/ (README: origen y licencia) · data/evaluacion/ (preguntas_rag.yaml, preguntas_agente.yaml, escenario_agente.yaml, resultados/) · notebooks/02, 03, 06, 07 · scripts/ (evaluar_*, preguntar_agente, medir_*) · tests/fixtures/

## Datos y recursos
- Unión entre fuentes: trainCode (Radar) = id (Trenalia) = 5 primeros dígitos del tripId LD (Renfe); Cercanías: tripId Radar = Renfe
- Base: sqlite:///data/ccf.db (no se sube) · referencia: `uv run ccf-referencia --mes AAAA-MM` · opendata: data/raw/opendata/
- Índice RAG: data/vectorstore/ (no se sube; `ccf-indexar` lo regenera, ~20 MB)

## No repetir (lo que afecta a todo; el resto en docs/no_repetir.md)
- Ni el entorno de Claude ni la VM llegan a las APIs de datos, a ideadif.adif.es ni a Hugging Face: lo ejecuta Álvaro.
- Claude usa UV_PROJECT_ENVIRONMENT fuera del repo; desde la VM, leer data/ccf.db da 'disk I/O error': copiarla y leer la copia.
- No editar un notebook que Álvaro tenga abierto en VS Code (su Ctrl+S lo pisa): avisar y esperar.
- `uv sync` sin un extra lo desinstala: pasar siempre todos los que se usen.
- Con ccf-todo en marcha, `uv sync`/`uv run` fallan en Windows (ccf-todo.exe bloqueado, 'Acceso denegado'): no
  parar la recogida; `uv run --no-sync ...` y el sync cuando se pare (2026-12-14).
- Git en la VM ve como modificados archivos con CRLF (no tiene autocrlf); no son cambios reales.
- En la VM, el disco de /sessions está lleno: entorno y caché de uv en /tmp (UV_PROJECT_ENVIRONMENT=/tmp/venv-ccf,
  UV_CACHE_DIR=/tmp/uv-cache, UV_LINK_MODE=copy); sin `rag-modelos` (torch+CUDA no cabe). Si /tmp/venv-ccf es de
  otra sesión (sin permiso de escritura), usar otro nombre y borrar la caché de uv tras el sync (el disco va justo).
- Desde la VM no se puede borrar en la carpeta: nada de archivos de sonda temporales dentro del repo.
- Desde la VM, un proceso en segundo plano muere al acabar cada llamada (y cada llamada dura ≤ 3 min): pytest en
  tandas por letra de archivo (a-q, r-z + integration). Si los venv de /tmp son de otra sesión y su python no se
  puede ejecutar: `UV_PYTHON_INSTALL_DIR=/tmp/py-x uv venv /tmp/venv-x --python 3.12` + el .pth de abajo.
- Si no cabe un venv nuevo en /tmp (2026-12-09: 761 MB libres): `uv venv /tmp/venv-mio --python 3.12` y un .pth con
  la ruta de src/ + `import site; site.addsitedir("<venv ajeno>/lib/python3.12/site-packages")`; ruff: `<venv ajeno>/bin/ruff`.

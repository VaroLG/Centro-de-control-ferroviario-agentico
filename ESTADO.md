# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-09 (fase 7 en curso: Tareas 1-8 hechas)

## Cómo trabajamos
- Una conversación por fase; al cerrarla, Claude da el mensaje de arranque (plantilla en docs/plan_fases.md).
- Preguntar antes de cada decisión de diseño; código con comentarios pedagógicos; análisis de datos en notebook reproducible.
- Commits cortos, sin Co-Authored-By, los hace Álvaro (desde la VM git deja .lock: no hay permiso de borrado).
- El documento explicativo de la entrega lo redacta Álvaro, no la IA.

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA): centro de control ferroviario con IA agéntica
(datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización).

## Objetivo actual
Fases 0-6 ✅. Fase 7 🔄: diseño de agentes aprobado (docs/diseno_agentes.md, ADR 0012); plan listo (docs/plan_agentes.md).
Paréntesis cerrado: auditoría ponytail 2026-12-09 subsanada (8 de 8 puntos, un commit por punto).

## Decisiones (una línea; el detalle está en el ADR o documento citado)
- 2026-12-01 · Python, src layout, paquete `ccf`; detección determinista separada de agentes (solo lectura) · ADR 0001-0004
- 2026-12-02 · Sondeo 10 s, SQLite → PostgreSQL en fase 9, fuentes por dato, esquema en español · ADR 0005-0007, esquema_datos
- 2026-12-03 · Alertas (7 tipos, umbrales por segmento) · esquema_datos §6, notebook 03
- 2026-12-03 · API FastAPI, PUT umbrales con X-API-Key, /metrics · ADR 0008 · UI Streamlit (extra `ui`) · ADR 0009, diseno_ui
- 2026-12-04 · RAG: un chatbot técnico + viajero, 7 documentos, troceado por estructura (1.500/200), Qdrant embebido
  (una colección por modelo denso, ficha data/vectorstore/indice.json), búsqueda → 5 trozos con cita o rechazo,
  filtros operador/vigencia, 77 preguntas de evaluación · ADR 0010, diseno_rag (R1-R13)
- 2026-12-04 · Embeddings tras interfaz (EMBEDDINGS_PROVIDER local|api|falso), extras `rag` (CI) y `rag-modelos`
  (portátil); modelos locales siempre en float32; BM25 propio y disperso bge-m3 disponibles (LEXICO_TIPO) · docstrings src/ccf/rag/
- 2026-12-08 · Configuración: bge-m3 solo denso + gte-multilingual-reranker-base (20 candidatos) + umbral 0,5.
  Recall@5 0,94 (0,91 con rechazo), rechazo correcto 91 %, ~10 s/pregunta en CPU; línea base BM25 0,55 · ADR 0011, notebook 06
- 2026-12-08 · Experimentos: scripts/evaluar_rag.py por bloques (B1-B6) reanudable, resultados en data/evaluacion/resultados/
- 2026-12-09 · Agentes: NVIDIA Nemotron 3 Ultra (alt. Super; Groq respaldo manual; nunca cambio silencioso), ChatOpenAI
  con base_url, herramientas por HTTP (ClienteAPI), guardrails en 3 capas, grafo acotado (2 rondas, buscar ≤ 1),
  conversaciones en SqliteSaver (data/conversaciones.db, 3 turnos, 7 días) · ADR 0012, diseno_agentes A1-A15
- 2026-12-09 · Índice limpio: solo la colección ccf_bge-m3 (1.445 trozos); fuera e5, Qwen3 y los índices t1000/t2500
  (repetir B2/B3/B5 obliga a reindexar)
- 2026-12-09 · Auditoría ponytail: LD sin /stops → día en Madrid tras 3 vueltas (log `fecha_por_defecto`); endpoint
  fallido se reintenta a min(ritmo, 60 s); /stops sin caché ETag; buscar() exige índice completo (7 docs, 1500/200;
  si no, IndiceIncompatible) y crea el buscador con lock; una sola `copiar_validado` (processing/modelos.py)

## Estado
- 768 tests rápidos (1 necesita torch: extra `rag-modelos`) + 10 `lento` en verde (2026-12-09), ruff limpio, 4 migraciones, CI con extra `rag` y `-m "not lento"`.
  Tests que necesiten Streamlit: `pytest.importorskip("streamlit")` (la CI no instala `ui`).
- Panel y API probados con datos reales (2026-12-03/04). Corpus RAG en data/knowledge_base/; Renfe/Ouigo/Iryo solo en local.
- Pendientes menores: /stops rechazados (ya no ocultan trenes: fecha por defecto; falta la causa, ver `error=`); núcleo "45" sin traducir; núcleo con dos nombres
  ("Madrid"/"madrid") → unificar en la normalización; menores de la UI en diseno_ui §7b; corredor RFIG si hace falta.
- Abierto para la fase 7 (ADR 0011): ~10 s por búsqueda en CPU; siglas (T04, LTV) sin relación con su forma larga
  (el agente puede expandirlas); X13 (manipulación) saca 0,478, cerca del umbral (el agente debe defenderse solo);
  umbral apoyado en 11 preguntas de fuera. Trenes de Iryo/Ouigo en el mapa con horario GTFS (¿NAP?) y Renfe (frecuencias).

## Próximo paso concreto
Fase 7: ejecutar docs/plan_agentes.md (cada tarea cierra filas de diseno_agentes §9).
Tarea 1 ✅ (2026-12-09: extra `agentes`, LLM_*/CONVERSACIONES_* en config, src/ccf/agentes/llm.py). Tarea 2 ✅ (filtros
`codigo` con zfill(5) y `estacion`, GET /trenes/{id}/eventos, ClienteAPI.eventos_tren y filtros de alertas). Tarea 3 ✅
(guardrails capa 1-2, citas [F]/[D] + validador, glosario siglas.yaml; T04 era una pregunta, no una sigla). Tarea 4 ✅ (agentes/herramientas.py: 7 herramientas,
≤ 10 + total, nunca lanzan; ClienteAPI.estaciones; dobles en tests/unit/agentes_falsos.py). Tarea 5 ✅ (ADR 0012:
Ultra por defecto, 12/15 + 3 parciales, p50 4,5 s; alt. nemotron-3.5-super-vl; el 3 Super da 410). Tarea 6 ✅ (agentes/grafo.py, prompts.py,
conversaciones.ultimos_turnos: planificar ve los resultados reconstruidos y envueltos; sin herramientas en datos/
documentos → mensaje fijo; RespuestaAgente la monta el grafo; operador: usuario > tren, buscar la última de la
ronda; tras 2 rondas no se vuelve a planificar). Tarea 7 ✅ (conversaciones.py: abrir_checkpointer, turnos_guardados,
limpiar_inactivas con `delete_thread` de la API común; RespuestaAgente como dict en additional_kwargs del AIMessage final;
.gitignore ya la cubría con data/*.db). Tarea 8 ✅ (agentes/servicio.py: ServicioAgente con pool de 4 hilos y 90 s;
fallo → mensaje fijo guardado con update_state(as_node="rechazar"); tiempo agotado no escribe; api/rutas/consulta.py:
POST /consulta, GET /conversaciones/{id}, métricas ccf_agente_*/ccf_llm_*; crear_app(motor, agente=None) en tests).
Sigue la Tarea 9 (chat en la UI). Siempre
`uv sync --extra rag --extra rag-modelos --extra ui --extra agentes`.
Fuera de la auditoría (anotado, sin hacer): `pydantic>=2.12` en pyproject (detection/modelos.py usa
`exclude_computed_fields`, de la 2.12); el lock del buscador protege hilos, no dos procesos sobre el mismo
Qdrant embebido (API + evaluar_rag.py a la vez sigue fallando); avisos LF/CRLF al commitear en Windows
(inofensivos: `git config core.autocrlf input` los calla).

## Mapa de archivos
- Repo: https://github.com/VaroLG/Centro-de-control-ferroviario-agentico · README.md → visión general y puesta en marcha
- docs/plan_agentes.md (plan fase 7, tareas 1-11) · docs/plan_fases.md · docs/decisiones/ (ADR) · docs/fuentes_datos.md · docs/esquema_datos.md · docs/diseno_ui.md · docs/diseno_rag.md · docs/diseno_agentes.md (§9 = verificación)
- docs/no_repetir.md → trampas ya resueltas por área (leer la del área que se toque)
- docs/auditoria_ponytail_2026-12-09.md → auditoría del repo (8 puntos, subsanada el 2026-12-09)
- src/ccf/: ingestion/ · processing/ · detection/ · storage/ (+ migraciones/) · api/ · cliente_api.py · ui/ · rag/ (busqueda.buscar() es la entrada) · agentes/ (servicio.ServicioAgente es la entrada)
- data/knowledge_base/ (README: origen y licencia) · data/evaluacion/preguntas_rag.yaml + resultados/ · notebooks/02, 03, 06 · scripts/evaluar_rag.py · tests/fixtures/

## Datos y recursos
- Unión entre fuentes: trainCode (Radar) = id (Trenalia) = 5 primeros dígitos del tripId LD (Renfe); Cercanías: tripId Radar = Renfe
- Base: sqlite:///data/ccf.db (no se sube) · referencia: `uv run ccf-referencia --mes AAAA-MM` · opendata: data/raw/opendata/
- Índice RAG: data/vectorstore/ (no se sube; `ccf-indexar` lo regenera, ~20 MB)

## No repetir (lo que afecta a todo; el resto en docs/no_repetir.md)
- Ni el entorno de Claude ni la VM llegan a las APIs de datos, a ideadif.adif.es ni a Hugging Face: lo ejecuta Álvaro.
- Claude usa UV_PROJECT_ENVIRONMENT fuera del repo; desde la VM, leer data/ccf.db da 'disk I/O error': copiarla y leer la copia.
- No editar un notebook que Álvaro tenga abierto en VS Code (su Ctrl+S lo pisa): avisar y esperar.
- `uv sync` sin un extra lo desinstala: pasar siempre todos los que se usen.
- Git en la VM ve como modificados archivos con CRLF (no tiene autocrlf); no son cambios reales.
- En la VM, el disco de /sessions está lleno: entorno y caché de uv en /tmp (UV_PROJECT_ENVIRONMENT=/tmp/venv-ccf,
  UV_CACHE_DIR=/tmp/uv-cache, UV_LINK_MODE=copy); sin `rag-modelos` (torch+CUDA no cabe). Si /tmp/venv-ccf es de
  otra sesión (sin permiso de escritura), usar otro nombre y borrar la caché de uv tras el sync (el disco va justo).
- Desde la VM no se puede borrar en la carpeta: nada de archivos de sonda temporales dentro del repo.
- Si no cabe un venv nuevo en /tmp (2026-12-09: 761 MB libres): `uv venv /tmp/venv-mio --python 3.12` y un .pth con
  la ruta de src/ + `import site; site.addsitedir("<venv ajeno>/lib/python3.12/site-packages")`; ruff: `<venv ajeno>/bin/ruff`.

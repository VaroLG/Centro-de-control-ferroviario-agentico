# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-04 (fase 6, diseño aprobado)

## Cómo trabajamos
- Una conversación por fase; al cerrarla, Claude da el mensaje de arranque (plantilla en docs/plan_fases.md).
- Preguntar antes de cada decisión de diseño; código con comentarios pedagógicos; análisis de datos en notebook reproducible.
- Commits cortos, sin Co-Authored-By, los hace Álvaro (desde la VM git deja .lock: no hay permiso de borrado).
- El documento explicativo de la entrega lo redacta Álvaro, no la IA.

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA): centro de control ferroviario con IA agéntica
(datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización).

## Objetivo actual
Fases 0-5 ✅. Fase 6 (RAG) 🔄: diseño aprobado (docs/diseno_rag.md R1-R13, ADR 0010); falta implementarla.

## Decisiones (una línea; el detalle está en el ADR o documento citado)
- 2026-12-01 · Python, src layout, paquete `ccf`; detección determinista separada de agentes (solo lectura) · ADR 0001-0004
- 2026-12-02 · Sondeo 10 s, SQLite → PostgreSQL en fase 9, fuentes por dato, esquema en español · ADR 0005-0007, esquema_datos
- 2026-12-03 · Alertas (7 tipos, umbrales por segmento) · esquema_datos §6, notebook 03
- 2026-12-03 · API FastAPI, PUT umbrales con X-API-Key, /metrics · ADR 0008 · UI Streamlit (extra `ui`) · ADR 0009, diseno_ui
- 2026-12-04 · RAG: un chatbot técnico + viajero, 7 documentos, troceado por estructura, bge-m3 local, Qdrant embebido,
  RRF + reranker → 5 con cita y rechazo, 76 preguntas · ADR 0010, diseno_rag

## Estado
- 503 tests, ruff limpio, 4 migraciones, CI con extra `ui`. Panel y API probados con datos reales (2026-12-03/04).
- Corpus RAG descargado y comprobado (2026-12-04); Renfe/Ouigo/Iryo solo en local (.gitignore).
- Pendientes menores: /stops rechazados (diagnosticar con `error=`); núcleo "45" sin traducir; núcleo con dos nombres
  ("Madrid"/"madrid") → unificar en la normalización; menores de la UI en diseno_ui §7b; corredor RFIG si hace falta.
- Para la fase 7: trenes de Iryo/Ouigo en el mapa con su horario GTFS (¿NAP?) y horario de Renfe (frecuencias).

## Próximo paso concreto
Fase 6 en conversación nueva: plan de implementación desde diseno_rag (cargadores → troceado → índice → búsqueda →
notebook 06 → tests), empezando por cargadores y troceado con tests.

## Mapa de archivos
- Repo: https://github.com/VaroLG/Centro-de-control-ferroviario-agentico · README.md → visión general y puesta en marcha
- docs/plan_fases.md · docs/decisiones/ (ADR) · docs/fuentes_datos.md · docs/esquema_datos.md · docs/diseno_ui.md · docs/diseno_rag.md
- docs/no_repetir.md → trampas ya resueltas por área (leer la del área que se toque)
- src/ccf/: ingestion/ · processing/ · detection/ · storage/ (+ migraciones/) · api/ · cliente_api.py · ui/ · rag/ (vacío)
- data/knowledge_base/ (README: origen y licencia) · data/evaluacion/preguntas_rag.yaml · notebooks/02, 03 · tests/fixtures/

## Datos y recursos
- Unión entre fuentes: trainCode (Radar) = id (Trenalia) = 5 primeros dígitos del tripId LD (Renfe); Cercanías: tripId Radar = Renfe
- Base: sqlite:///data/ccf.db (no se sube) · referencia: `uv run ccf-referencia --mes AAAA-MM` · opendata: data/raw/opendata/

## No repetir (lo que afecta a todo; el resto en docs/no_repetir.md)
- Ni el entorno de Claude ni la VM llegan a las APIs de datos, a ideadif.adif.es ni a Hugging Face: lo ejecuta Álvaro.
- Claude usa UV_PROJECT_ENVIRONMENT fuera del repo; desde la VM, leer data/ccf.db da 'disk I/O error': copiarla y leer la copia.
- No editar un notebook que Álvaro tenga abierto en VS Code (su Ctrl+S lo pisa): avisar y esperar.

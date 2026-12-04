# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-04 (fase 6, cargadores y troceado hechos)

## Cómo trabajamos
- Una conversación por fase; al cerrarla, Claude da el mensaje de arranque (plantilla en docs/plan_fases.md).
- Preguntar antes de cada decisión de diseño; código con comentarios pedagógicos; análisis de datos en notebook reproducible.
- Commits cortos, sin Co-Authored-By, los hace Álvaro (desde la VM git deja .lock: no hay permiso de borrado).
- El documento explicativo de la entrega lo redacta Álvaro, no la IA.

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA): centro de control ferroviario con IA agéntica
(datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización).

## Objetivo actual
Fases 0-5 ✅. Fase 6 (RAG) 🔄: pasos 1-11 de 13 hechos (cargadores → evaluación; índice real ccf_bge-m3 creado 2026-12-04); falta índice, búsqueda, evaluación y notebook 06.

## Decisiones (una línea; el detalle está en el ADR o documento citado)
- 2026-12-01 · Python, src layout, paquete `ccf`; detección determinista separada de agentes (solo lectura) · ADR 0001-0004
- 2026-12-02 · Sondeo 10 s, SQLite → PostgreSQL en fase 9, fuentes por dato, esquema en español · ADR 0005-0007, esquema_datos
- 2026-12-03 · Alertas (7 tipos, umbrales por segmento) · esquema_datos §6, notebook 03
- 2026-12-03 · API FastAPI, PUT umbrales con X-API-Key, /metrics · ADR 0008 · UI Streamlit (extra `ui`) · ADR 0009, diseno_ui
- 2026-12-04 · RAG: un chatbot técnico + viajero, 7 documentos, troceado por estructura, bge-m3 local, Qdrant embebido,
  RRF + reranker → 5 con cita y rechazo, 76 preguntas · ADR 0010, diseno_rag
- 2026-12-04 · RAG impl.: ids de sección con formato del YAML; PDF con pypdf + pdfplumber (Iryo); caducados del BOE fuera,
  derogados con vigente=False; trozo provisional 1.500 car. / 200 de solapamiento (notebook 06 §1) · docstrings de src/ccf/rag/
- 2026-12-04 · Embeddings: sentence-transformers (FlagEmbedding solo para el disperso, paso 8); API = endpoint compatible
  con OpenAI; EMBEDDINGS_PROVIDER local|api|falso; extras `rag` (CI) y `rag-modelos` (torch de PyPI, solo portátil)
- 2026-12-04 · Léxico: BM25 propio (PyStemmer; Qdrant pone el IDF), vacías de Snowball sin no/sin/ni, raíz y luego sin
  tildes, códigos con puntos enteros; disperso bge-m3 con FlagEmbedding; LEXICO_TIPO bm25|disperso
- 2026-12-04 · Índice: una colección por modelo denso (ccf_<modelo>), BM25 siempre y disperso con --con-disperso;
  ficha data/vectorstore/indice.json comprobada al buscar; solo un proceso abre el Qdrant embebido a la vez
- 2026-12-04 · Búsqueda: filtro operador = sus condiciones + normas generales; solo vigentes por defecto; reordena
  los 20 primeros de la RRF (sigmoide 0-1); sin umbral (RAG_UMBRAL_RECHAZO vacío) hasta el notebook 06 §5
- 2026-12-04 · Evaluación: ids del YAML alineados (20 referencias); acierto = cualquier trozo de la sección, cada
  sección cuenta una vez. Línea base solo BM25: Recall@5 0,55 (coloquial 0,26; términos exactos 0,71)

## Estado
- 609 tests rápidos + 10 `lento` (8 comprobados por Álvaro), ruff limpio, 4 migraciones, CI con extra `rag` y `-m "not lento"`. Panel y API probados con datos reales (2026-12-03/04).
- Corpus RAG descargado y comprobado (2026-12-04); Renfe/Ouigo/Iryo solo en local (.gitignore).
- Pendientes menores: /stops rechazados (diagnosticar con `error=`); núcleo "45" sin traducir; núcleo con dos nombres
  ("Madrid"/"madrid") → unificar en la normalización; menores de la UI en diseno_ui §7b; corredor RFIG si hace falta.
- Para la fase 7: trenes de Iryo/Ouigo en el mapa con su horario GTFS (¿NAP?) y horario de Renfe (frecuencias).

## Próximo paso concreto
Fase 6, paso 12: notebook 06 (R12). Derogados salen por defecto marcados (R8 revisado). Siempre `uv sync --extra rag --extra rag-modelos` (uv run solo
no instala extras). Inventario actual: 944 secciones → 1.445 fragmentos (test lento tests/integration/test_rag_corpus_real.py).

## Mapa de archivos
- Repo: https://github.com/VaroLG/Centro-de-control-ferroviario-agentico · README.md → visión general y puesta en marcha
- docs/plan_fases.md · docs/decisiones/ (ADR) · docs/fuentes_datos.md · docs/esquema_datos.md · docs/diseno_ui.md · docs/diseno_rag.md
- docs/no_repetir.md → trampas ya resueltas por área (leer la del área que se toque)
- src/ccf/: ingestion/ · processing/ · detection/ · storage/ (+ migraciones/) · api/ · cliente_api.py · ui/ · rag/ (modelos, catalogo, cargadores/, troceado, embeddings, lexico, indice, indexar, busqueda, evaluacion)
- data/knowledge_base/ (README: origen y licencia) · data/evaluacion/preguntas_rag.yaml · notebooks/02, 03 · tests/fixtures/

## Datos y recursos
- Unión entre fuentes: trainCode (Radar) = id (Trenalia) = 5 primeros dígitos del tripId LD (Renfe); Cercanías: tripId Radar = Renfe
- Base: sqlite:///data/ccf.db (no se sube) · referencia: `uv run ccf-referencia --mes AAAA-MM` · opendata: data/raw/opendata/

## No repetir (lo que afecta a todo; el resto en docs/no_repetir.md)
- Ni el entorno de Claude ni la VM llegan a las APIs de datos, a ideadif.adif.es ni a Hugging Face: lo ejecuta Álvaro.
- Claude usa UV_PROJECT_ENVIRONMENT fuera del repo; desde la VM, leer data/ccf.db da 'disk I/O error': copiarla y leer la copia.
- No editar un notebook que Álvaro tenga abierto en VS Code (su Ctrl+S lo pisa): avisar y esperar.

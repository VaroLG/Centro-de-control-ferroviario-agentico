# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-04 (fase 6, diseño)

## Cómo trabajamos
- Una conversación por fase. Al cerrar una fase, Claude recuerda cambiar de conversación y da el mensaje de arranque (plantilla en docs/plan_fases.md).
- Mensajes de commit cortos, sin línea Co-Authored-By. Preguntar antes de cada decisión de diseño; código con comentarios pedagógicos.
- Todo análisis de datos que justifique una decisión va en un notebook reproducible (02 fase 2, 03 fase 3), nunca solo en el chat.

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA). Centro de control ferroviario
con IA agéntica: datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización.

## Objetivo actual
Fases 0-5 ✅. Fase 6 (RAG) 🔄: diseño aprobado (docs/diseno_rag.md R1-R13, ADR 0010). Falta implementarla.

## Decisiones tomadas (detalle: docs/esquema_datos.md "Implementación" y §6, plan_fases §3, notebooks 02 y 03)
- 2026-12-01 · Python, src layout, paquete `ccf`; detección determinista separada de los agentes; agentes solo lectura
- 2026-12-01 · LLM por API + opción local (ADR 0001) · LangGraph (0002) · uv + uv.lock (0003) · Streamlit + FastAPI (0004)
- 2026-12-02 · Sondeo cada 10 s (0005) · SQLAlchemy Core + SQLite, PostgreSQL en fase 9 (0006) · fuentes por dato (0007)
- 2026-12-02 · Esquema en español; tren = segmento + código + fecha; Radar manda, Trenalia enriquece · una transacción por vuelta;
  histéresis 2 min · ingesta síncrona (304, Retry-After); ccf-sondeo 10 s / 30 s / 60 s / 24 h; logs JSON; CI ruff + pytest
- 2026-12-03 · Alertas (7 tipos, reglas y umbrales: esquema_datos §6, notebook 03): estado con clave, evidencia tipada,
  severidad + severidad_max, gracia 2 min; umbrales de retraso por segmento en tabla (LD 30/60, Cercanías 15/30) + "inusual"
- 2026-12-03 · API (ADR 0008): esquemas propios · `/alertas` con estado/filtros y sobre {total, limit, offset, items} ·
  PUT umbrales con `X-API-Key` (CCF_API_KEY; sin ella, 503) · monitorización Prometheus + Grafana: /metrics (ruta = plantilla)
- 2026-12-03 · UI (ADR 0009, docs/diseno_ui.md D1-D24): paquete ccf/ui por capas + cliente tipado ccf/cliente_api.py (lo
  reutilizarán los agentes) · Streamlit ≥1.68 en extra `ui` · refresco por fragmentos 10 s · pestañas perezosas · mapa
  en directo con zoom (key + vista fija) · Cercanías por núcleo · panel lateral del tren · alertas con salto al tren
  (seleccionar_tren + st.rerun(scope="app"); lo usará el chat) · clave del PUT pedida en el panel, solo en la sesión
- 2026-12-04 · RAG (ADR 0010, diseno_rag R1-R13): un chatbot para técnicos y viajeros · 7 documentos (RCF, LSF, UE 2021/782,
  Renfe CCGT + puntualidad, Ouigo, Iryo) · troceado por estructura · bge-m3 local tras interfaz · BM25 vs disperso en
  notebook 06 · Qdrant embebido · 20+20 → RRF → bge-reranker-v2-m3 → 5, umbral de rechazo · 76 preguntas de evaluación

## Estado
- Real 2026-12-03: 36 min → 161 alertas; `ccf-api` probada con una copia de esa base (endpoints, PUT 401/200, /metrics).
- 503 tests, ruff limpio. 4 migraciones. CI instala el extra `ui`. Panel probado en Chrome sin pantalla con datos inventados
  (clic en tren, salto desde alerta, núcleo persistente); probado también con datos reales (2026-12-04).
- Pendientes menores: /stops rechazados (diagnosticar con `error=` si reaparecen);
  núcleo "45" sin traducir en NUCLEOS; corredor por línea oficial RFIG (BOE + red del IDEE) si hace falta;
  núcleo con dos nombres (Tren "Madrid" / Incidencia "madrid"): unificar en la normalización; menores de la UI en
  docs/diseno_ui.md §7b (encuadre no se recalcula al quitar el filtro; PUT con respuesta rara dice "error (200)").
- Fase 7: ninguna fuente da trenes de Iryo (Trenalia sin horario de Iryo, confirmado 2026-12-04); Ouigo solo con posición
  por horario. Meter horarios GTFS de Iryo/Ouigo (¿NAP?) y de Renfe (frecuencias, cadencias).

## Próximo paso concreto
Fase 6 en conversación nueva: plan de implementación desde docs/diseno_rag.md (cargadores → troceado → índice →
búsqueda → notebook 06 → tests). Commit del diseño pendiente si no se hizo (lo hace Álvaro).
La UI se irá retocando en fases posteriores (el chat entra en la fase 7).

## Mapa de archivos
- Repo: https://github.com/VaroLG/Centro-de-control-ferroviario-agentico · README.md → visión general y puesta en marcha
- docs/plan_fases.md → fases y criterio de 'hecho' · docs/decisiones/ → ADRs · docs/fuentes_datos.md → endpoints, límites, licencias
- docs/esquema_datos.md → esquema campo a campo (§6: alertas, umbrales, referencia) + reglas
- src/ccf/ingestion/ → modelos_fuente, cliente (HTTP), fuentes (endpoints), bucle (ccf-sondeo, llama a la detección)
- src/ccf/processing/ → modelos de dominio, validación, normalización, consolidación, desaparición, eventos, vigencia
- src/ccf/detection/ → modelos (Alerta, evidencias, umbrales, referencia), detector (todas las reglas), retraso, corredor,
  incidencia, seguimiento, salto, ciclo (abrir/actualizar/cerrar), referencia (ccf-referencia)
- src/ccf/storage/ → tablas, tipos, conexion (+ comprobar_esquema), repositorio · alembic.ini + migraciones/ · observability/logs.py
- src/ccf/api/ → app (crear_app, ccf-api), dependencias (conexión, reloj, clave), esquemas, metricas (/metrics), rutas/
- src/ccf/cliente_api.py → cliente HTTP tipado de la API · src/ccf/ui/ → app, conexion, estado (selección), mapa_logica,
  lanzador (ccf-ui), vistas/ (salud, barra_lateral, pestana, mapa, tablas, panel_tren, alertas) · docs/plan_ui.md
- docs/diseno_rag.md + ADR 0010 → diseño del RAG · data/knowledge_base/ (README: origen y licencia) · data/evaluacion/preguntas_rag.yaml
- notebooks/02 → decisiones fase 2 · notebooks/03 → decisiones fase 3 (§1-7) · tests/fixtures/ → respuestas reales recortadas

## Datos y recursos
- Unión entre fuentes: trainCode (Radar) = id (Trenalia) = 5 primeros dígitos del tripId LD (Renfe); Cercanías: tripId Radar = Renfe
- Base por defecto: sqlite:///data/ccf.db (ignorada por git) · referencia: `uv run ccf-referencia --mes AAAA-MM` (mes cerrado)
- data/raw/opendata/journeys-2026-11.csv → Trenalia CC BY 4.0 (sin Cercanías, sin hora en el 97 %)

## No repetir
- updatedAt de Radar se renueva aunque el tren esté congelado: mirar `stale` + detector. El mismo número puede ser Cercanías y MD.
- Fecha del tripId LD de Renfe y launchingDate de Radar no son la del tren. Radar manda códigos vacíos (""): vacio_a_none.
- Alembic NO detecta cambios en CHECK (migración a mano; por eso `alertas.tipo` no lleva CHECK). Ejecutar desde la raíz.
- El entorno de Claude y la VM no llegan a las APIs ni a ideadif.adif.es (403 Akamai también en navegador): las llamadas las hace Álvaro.
- Claude usa UV_PROJECT_ENVIRONMENT fuera del repo; desde la VM, leer data/ccf.db da 'disk I/O error': copiarla y leer la copia.
- No editar un notebook que Álvaro tenga abierto en VS Code (su Ctrl+S lo pisa): avisar y esperar.
- Los `aparece` de la 1.ª vuelta incluyen todos los trenes: no contar alertas/h con ellos.
- El documento explicativo lo redacta Álvaro, no la IA (requisito de la entrega).
- Tests de la API: SQLite en memoria con StaticPool + check_same_thread=False (las rutas def corren en otro hilo).
- En la VM, `pkill -f ccf-api` mata también el propio shell: parar el servidor por PID.
- Streamlit: un `uv sync` sin `--extra ui` desinstala Streamlit. Mapa pydeck SIN key o con vista inicial que cambia =
  el zoom salta en cada refresco. Una key de widget dentro de una pestaña perezosa se BORRA si la pestaña no se dibuja
  (por eso el núcleo usa clave espejo). Un callback dentro de un fragmento solo re-ejecuta el fragmento: para cambiar
  de pestaña hace falta st.rerun(scope="app"). AppTest no simula clics en pydeck ni filas de st.dataframe.
- RAG: la web de Ouigo redirige todo a su web de venta (usar copia de archive.org); Iryo y Renfe puntualidad esconden
  texto en desplegables (Ctrl+P no basta: HTML o abrir desplegables). La VM no llega a Hugging Face (modelos en el
  equipo de Álvaro). XML del BOE: artículos duplicados y derogados (ver diseno_rag R3).
- git commit desde la VM deja .lock (sin permiso de borrado): los commits los hace Álvaro o se pide permiso.

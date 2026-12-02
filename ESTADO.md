# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-02

## Cómo trabajamos
- Una conversación por fase. Al cerrar una fase, Claude recuerda cambiar de conversación y da el mensaje de arranque (plantilla en docs/plan_fases.md).

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA). Centro de control ferroviario
con IA agéntica: datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización.

## Objetivo actual
Fase 2 (capa de datos): modelos Pydantic hechos; siguen normalización, clientes y storage. Plan: docs/plan_fases.md

## Decisiones tomadas
- 2026-12-01 · Python, src layout, paquete `ccf` · base común para datos, agentes y RAG
- 2026-12-01 · Detección de anomalías separada de los agentes (determinista) · reproducible y testeable
- 2026-12-01 · Agentes solo lectura: proponen acciones, no ejecutan · guardrail básico
- 2026-12-01 · LLM por API comercial + opción local tras abstracción · calidad tool-calling, GPU integrada (ADR 0001)
- 2026-12-01 · Agentes con LangGraph · grafo explícito, guardrails como nodos (ADR 0002)
- 2026-12-01 · Dependencias con uv + uv.lock · reproducible (ADR 0003)
- 2026-12-02 · Esquema: campos en español; clave tren = código + fecha de salida; retraso por fuente en observaciones_fuente + consolidación (docs/esquema_datos.md)
- 2026-12-02 · Cumplimiento de fuentes: ingesta única, ETag, límites, atribución visible, ausencia≠cancelación (ADR 0007)
- 2026-12-02 · Fuente de la verdad: RadarDeTrenes + Trenalia; cancelaciones de Renfe Data (trip updates CANCELED); Renfe como origen/respaldo; GTFS estático opcional (ADR 0007 §6)
- 2026-12-02 · SQLAlchemy + SQLite, PostgreSQL en fase 9 · simple ahora, migrable (ADR 0006)
- 2026-12-02 · Ingesta por sondeo (flota cada 10 s), no SSE · simple y testeable (ADR 0005)
- 2026-12-02 · Modelos en dos capas: fuente (ingestion/, tal cual la API) y dominio (processing/, aplica convenciones) · aislar cambios de APIs
- 2026-12-02 · Cancelaciones Cercanías unidas por trip_id (sin fecha ni código en el tripId); Tren.id y Cancelacion.id calculados
- 2026-12-02 · Fixtures de test recortados en tests/fixtures/ (en git) · CI sin data/raw ni APIs reales
- 2026-12-02 · Validación tren a tren: el inválido se descarta con aviso (log + EstadoFuente.n_descartados + Tren.dato_incompleto), no tumba la instantánea ni cuenta como 'desaparece' · consolidación con umbral 60 s
- 2026-12-01 · UI Streamlit como cliente de API FastAPI · todo Python, UI sustituible; 2 pestañas LD/MD y Cercanías, esquema único con campo segmento (ADR 0004)

## Estado
- Funciona: modelos Pydantic (fuente y dominio), validación tren a tren, normalización Radar→Tren/Observacion/Estacion y Renfe→Cancelacion. 75 tests en verde, ruff limpio.
- Pendiente: normalización Trenalia + Incidencia, consolidación entre fuentes, clientes HTTP, storage, bucle, logging, CI.

## Próximo paso concreto
Normalización de Trenalia (TrenTrenalia → ObservacionFuente/Tren para Ouigo/Iryo; incidents+service-alerts → Incidencia, estaciones por coordenadas)
y consolidación (Radar si ts_fuente < 60 s; si no Trenalia; si ninguna, obsoleto). Decidir qué campos toma Tren de cada fuente al usar el respaldo.

## Mapa de archivos
- Repo: https://github.com/VaroLG/Centro-de-control-ferroviario-agentico
- README.md → visión general y estructura
- docs/esquema_datos.md → esquema común campo a campo (borrador)
- docs/plan_fases.md → fases 0–11, contenido y criterio de 'hecho'
- docs/fuentes_datos.md → endpoints, límites, licencias y atribución de las 3 fuentes (revisado 2026-12-02)
- notebooks/01_exploracion_apis.ipynb → exploración de RadarDeTrenes y Trenalia
- docs/exploracion_datos.md → hallazgos: clave común, formatos de tiempo, mejores fuentes
- docs/decisiones/ → ADRs (una decisión por archivo)
- src/ccf/<módulo>/__init__.py → responsabilidad de cada módulo
- src/ccf/ingestion/modelos_fuente.py → modelos de cada API · src/ccf/processing/modelos.py → esquema común
- src/ccf/processing/validacion.py → validación tren a tren · normalizacion.py → fuente→dominio
- tests/fixtures/ → respuestas reales recortadas (regenerar: scripts/recortar_fixtures.py)

## Datos y recursos
- Clave de unión entre fuentes: trainCode (Radar) = id (Trenalia)
- Radar /fleet publica cada 20 s (medido); doc decía ~5 s
- RadarDeTrenes API v1 (sin clave) · Trenalia API v1 / GTFS-RT (CC BY 4.0) · Renfe Data (GTFS-RT/JSON)

## No repetir
- data/raw/ está en .gitignore: los tests leen tests/fixtures/, nunca data/raw/.
- Radar manda códigos de estación vacíos ("") en vez de omitirlos: pasar por vacio_a_none.
- tripId de Cercanías no contiene el código de tren (3035X35713C5 → tren 23713): no deducirlo.
- Trenalia /schedule-changes NO da cancelaciones en tiempo real; usar Renfe trip updates.
- launchingDate de Radar no es la fecha del tren (es la hora de consulta).
- data/raw/ organizado por ejecución (subcarpeta fecha_hora); el notebook ya lo hace solo.
- El entorno de Claude no llega a radardetrenes.com ni trenalia.org (proxy): las llamadas reales las ejecuta Álvaro.

- El documento explicativo lo redacta Álvaro, no la IA (requisito de la entrega).

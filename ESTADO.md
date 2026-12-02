# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-02

## Cómo trabajamos
- Una conversación por fase. Al cerrar una fase, Claude recuerda cambiar de conversación y da el mensaje de arranque (plantilla en docs/plan_fases.md).

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA). Centro de control ferroviario
con IA agéntica: datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización.

## Objetivo actual
Fase 2 (capa de datos): esquema cerrado, empieza la implementación. Plan: docs/plan_fases.md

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
- 2026-12-01 · UI Streamlit como cliente de API FastAPI · todo Python, UI sustituible; 2 pestañas LD/MD y Cercanías, esquema único con campo segmento (ADR 0004)

## Estado
- Funciona: esquema de datos aceptado (6 entidades), estructura, repo GitHub enlazado, pyproject + uv.lock (httpx, pandas), notebook 01 ejecutado. Frescura provisional (de noche, 1 tren): Radar LD/MD se actualiza cada 20 s → sondeo 10 s. Hallazgos en docs/exploracion_datos.md.
- Pendiente: todo lo demás (ver tabla en README).

## Próximo paso concreto
Fase 2 (conversación nueva): modelos Pydantic del esquema (src/ccf/processing/modelos.py) con tests usando data/raw/ como fixtures. Proveedor LLM: se decide al llegar a agentes.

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

## Datos y recursos
- Clave de unión entre fuentes: trainCode (Radar) = id (Trenalia)
- Radar /fleet publica cada 20 s (medido); doc decía ~5 s
- RadarDeTrenes API v1 (sin clave) · Trenalia API v1 / GTFS-RT (CC BY 4.0) · Renfe Data (GTFS-RT/JSON)

## No repetir
- Trenalia /schedule-changes NO da cancelaciones en tiempo real; usar Renfe trip updates.
- launchingDate de Radar no es la fecha del tren (es la hora de consulta).
- data/raw/ organizado por ejecución (subcarpeta fecha_hora); el notebook ya lo hace solo.
- El entorno de Claude no llega a radardetrenes.com ni trenalia.org (proxy): las llamadas reales las ejecuta Álvaro.

- El documento explicativo lo redacta Álvaro, no la IA (requisito de la entrega).

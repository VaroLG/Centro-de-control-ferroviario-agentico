# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-01

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA). Centro de control ferroviario
con IA agéntica: datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización.

## Objetivo actual
Esqueleto creado. Decidir el stack y empezar por la capa de datos.

## Decisiones tomadas
- 2026-12-01 · Python, src layout, paquete `ccf` · base común para datos, agentes y RAG
- 2026-12-01 · Detección de anomalías separada de los agentes (determinista) · reproducible y testeable
- 2026-12-01 · Agentes solo lectura: proponen acciones, no ejecutan · guardrail básico
- 2026-12-01 · LLM por API comercial + opción local tras abstracción · calidad tool-calling, GPU integrada (ADR 0001)
- 2026-12-01 · Agentes con LangGraph · grafo explícito, guardrails como nodos (ADR 0002)
- 2026-12-01 · Dependencias con uv + uv.lock · reproducible (ADR 0003)
- 2026-12-01 · UI Streamlit como cliente de API FastAPI · todo Python, UI sustituible (ADR 0004)

## Estado
- Funciona: estructura de carpetas, pyproject, test de humo.
- Pendiente: todo lo demás (ver tabla en README).

## Próximo paso concreto
Enlazar repo GitHub (lo crea Álvaro). Elegir proveedor LLM. Explorar las APIs en notebooks/.

## Mapa de archivos
- README.md → visión general y estructura
- docs/fuentes_datos.md → endpoints, límites y atribución de cada API
- docs/decisiones/ → ADRs (una decisión por archivo)
- src/ccf/<módulo>/__init__.py → responsabilidad de cada módulo

## Datos y recursos
- RadarDeTrenes API v1 (sin clave) · Trenalia API v1 / GTFS-RT (CC BY 4.0) · Renfe Data (GTFS-RT/JSON)

## No repetir
- Carpeta renombrada a 'Centro de control ferroviario' (antes 'conttrol').
- El documento explicativo lo redacta Álvaro, no la IA (requisito de la entrega).

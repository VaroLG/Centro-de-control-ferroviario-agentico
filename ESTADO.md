# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-18 (fase 11: rediseño de UI, trazas Langfuse y 2 arreglos de datos hechos, SIN commit)

## Cómo trabajamos
- Una conversación por fase; al cerrarla, Claude da el mensaje de arranque (plantilla en docs/plan_fases.md).
- Preguntar antes de cada decisión; código con comentarios pedagógicos; análisis de datos en notebook reproducible.
- Commits cortos, sin Co-Authored-By, los hace Álvaro. El documento explicativo lo redacta Álvaro, no la IA.

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA): centro de control ferroviario con IA agéntica
(datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización). Entrega antes del 2026-12-20.

## Objetivo actual
Fase 11 (entrega). Fases 0-9 ✅; fase 10 parcial (CI con ruff + tests + imágenes en GHCR; sin IaC).

## Decisiones (el detalle, en el ADR o documento citado)
- F0-2 · Python, src layout (`ccf`), uv, sondeo 10 s, SQLAlchemy + SQLite (WAL), esquema en español · ADR 0001-0007
- F3-5 · 6 tipos de alerta con umbrales por segmento; API FastAPI (/metrics, PUT con X-API-Key); UI Streamlit · ADR 0008-0009
- F6 · RAG: 7 documentos, bge-m3 + reordenador gte + umbral 0,5, Qdrant; Recall@5 0,94; puede ir sin los 4 textos
  no redistribuibles · ADR 0010-0011
- F7 · Agente LangGraph (1 agente, 6 nodos): NVIDIA Nemotron 3 Ultra, 8 herramientas por HTTP, guardrails en 3 capas;
  evaluación 41/41 · ADR 0012, diseno_agentes
- F8-9 · Prometheus + Grafana; Docker con SQLite en volumen, solo la API recibe el .env · ADR 0013-0014
- F11 (18-dic) · UI: indicadores sobre el mapa, leyenda, alertas ordenadas por severidad, tema oscuro/acento azul,
  umbrales SOLO LECTURA (cambia D20: se cambian en detection/modelos.UMBRALES_POR_DEFECTO o con PUT /umbrales) · diseno_ui §7c
- F11 · trenes_entre incluye los que ya pasaron por el origen (`salida_estimada`) · diseno_agentes, mapa_preguntas (T4b)
- F11 · Trazas en Langfuse Cloud (UE, Hobby), opcionales con LANGFUSE_* en .env; traza `consulta_agente` · diseno_agentes A14b
- F11 · Datos: "reaparición dudosa" (vuelve con ≥ 60 min más de retraso que al irse → obsoleto el resto del día) y
  congelado que se mantiene hasta que el tren se mueva; las dos marcas se recuperan del historial al reiniciar el sondeo
  · eventos.reaparicion_dudosa, normalizacion.seguir_congelado / quietud_desde_eventos

## Estado
- 955 tests rápidos + 10 `lento` (sin repasar hoy), ruff limpio. TODO lo de la fase 11 de hoy está SIN commit.
- Agente OK con NVIDIA (la caída del 17 era pasajera). Langfuse verificado con una traza real.
- Reaparición dudosa desplegada (sondeo reconstruido); la marca persistente de congelados NO desplegada aún.

## Pendientes (anotados, sin hacer)
- Datos: "patrón B" (reaparece a los 1-15 min con +60-90 min; también queda marcado, causa sin investigar); núcleo "45";
  5 LD con /stops fallido; `actualDeparture` sin usar; ids por circulación (un número = un tren al día).
- Detección: falsos `fallo_fuente` por `hueco_sondeo`. Agente: "el AVE de las 10", "Medina del Campo" ambiguo.
- UI: el chat aún usa st.title grande; mapa recuerda su selección por posición (Streamlit 1.68).
- Monitorización: p95 por nodo pierde la primera medida. `pydantic>=2.12` en pyproject.

## Próximo paso concreto
1) `docker compose up -d --build sondeo` → comprobar que el 15255 (u otro congelado) sale `obsoleto` y buscar
"Reaparición dudosa" en `docker compose logs sondeo`. 2) Suite completa en Windows y commit + push.
3) Rehacer capturas (panel LD, alertas, Cercanías) + la del asistente → README §Capturas. 4) Lecturas del notebook 08.
5) Documento explicativo (Álvaro) con docs/documento_explicativo/apoyo.md. Después, `docker compose down` (sin -v).

## Mapa de archivos
- README.md · docs/plan_fases.md · docs/decisiones/ (ADR 0001-0014) · docs/arquitectura.md · docs/documento_explicativo/
- docs/no_repetir.md → trampas por área (leer la del área que se toque; Claude: "Entorno de Claude (VM)")
- docs/: esquema_datos, fuentes_datos, diseno_ui (§7c fase 11), diseno_rag, diseno_agentes, mapa_preguntas_agente, img/
- docker-compose.yml (raíz, incluye monitoring/) · docker/Dockerfile · .github/workflows/ci.yml
- src/ccf/: ingestion/ processing/ detection/ storage/ api/ ui/ rag/ agentes/ (servicio: trazas) observability/

## Datos y recursos
- Unión entre fuentes: trainCode (Radar) = id (Trenalia) = 5 primeros dígitos del tripId LD (Renfe)
- Local: sqlite:///data/ccf.db, data/vectorstore/. Docker: volúmenes ccf_datos y ccf_qdrant-datos;
  copia de la recogida en data/ccf_docker_2026-12-17.db. Langfuse: cloud.langfuse.com, proyecto "My Project".

## No repetir (lo que afecta a todo; el resto en docs/no_repetir.md)
- `uv sync` sin un extra lo desinstala: siempre `--extra rag --extra rag-modelos --extra ui --extra agentes`.
- Con ccf-todo en marcha, `uv sync`/`uv run` fallan en Windows (.exe bloqueado): `uv run --no-sync`.
- Tocar dependencias → `uv lock` lo ejecuta Álvaro (la VM no llega al índice de PyTorch); la imagen usa `--locked`.
- No editar un notebook que Álvaro tenga abierto en VS Code (su Ctrl+S lo pisa): avisar y esperar.
- Claves solo en el `.env` de la RAÍZ del repo (no en .env.example ni en ccf-limpio); cambiarlo → `up -d --force-recreate api`.

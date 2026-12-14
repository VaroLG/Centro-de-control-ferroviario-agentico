# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-14 (fase 9 cerrada; la recogida de métricas corre en Docker hasta el ~17)

## Cómo trabajamos
- Una conversación por fase; al cerrarla, Claude da el mensaje de arranque (plantilla en docs/plan_fases.md).
- Preguntar antes de cada decisión; código con comentarios pedagógicos; análisis de datos en notebook reproducible.
- Commits cortos, sin Co-Authored-By, los hace Álvaro. El documento explicativo lo redacta Álvaro, no la IA.

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA): centro de control ferroviario con IA agéntica
(datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización). Entrega antes del 2026-12-20.

## Objetivo actual
Fases 0-9 ✅. Ahora: terminar la recogida de 4 días y analizarla (notebook 08). Fase 10 (opcional) sin decidir; fase 11: entrega.

## Decisiones (el detalle, en el ADR o documento citado)
- F0-2 · Python, src layout (`ccf`), uv, sondeo 10 s, SQLAlchemy + SQLite (WAL), esquema en español · ADR 0001-0007, esquema_datos
- F3-5 · 7 tipos de alerta con umbrales por segmento; API FastAPI (/metrics, PUT con X-API-Key); UI Streamlit · ADR 0008-0009
- F6 · RAG: 7 documentos, bge-m3 denso + reordenador gte + umbral 0,5, Qdrant; Recall@5 0,94 · ADR 0010-0011, notebook 06
- F7 · Agente: NVIDIA Nemotron 3 Ultra (Groq a mano, nunca cambio silencioso), 8 herramientas por HTTP, guardrails en
  3 capas; evaluación 41/41, p50 33 s, p95 87 s · ADR 0012, diseno_agentes, mapa_preguntas_agente
- F7 · Vaivén de Renfe ignorado salvo 5 min (Cercanías con saltos atrás 17 % → 2 %) · normalizacion.sin_vaiven
- F8 · Prometheus + Grafana; métricas del dato calculadas desde la base en /metrics; panel aprovisionado · ADR 0013
- F9 · Reducida: SQLite en volumen, SIN PostgreSQL (una máquina con disco y un escritor); 1 Dockerfile con 3 etapas,
  Qdrant servidor, caché HF en solo lectura, solo la API recibe el .env, puertos en 127.0.0.1 · ADR 0014

## Estado
- 928 tests rápidos (+1 con torch) + 10 `lento` en verde, ruff limpio, 6 migraciones, CI con `-m "not lento"`.
- En marcha desde el 2026-12-14 00:46: `docker compose up -d` (raíz), base copiada de ccf.db. Las primeras horas
  (13 noche → 14 00:45) están en el volumen de ccf-monitorizacion; el resto, en el Prometheus del compose raíz.
- Local: `uv run ccf-todo` (con Docker PARADO). Revisión del agente: scripts/preguntar_agente.py; evaluación fija:
  scripts/evaluar_agente.py (ccf-todo parado: Qdrant embebido).

## Pendientes (anotados, sin hacer)
- Tras la recogida: `medir_vaiven.py --desde "2026-12-13 20:00"` → cifra definitiva del vaivén.
- NVIDIA gratuito: a ratos 429 o llamadas colgadas 60 s. Agente: "el AVE de las 10" (sin horario), id interno en
  historial_tren, "Medina del Campo" ambiguo (ADR 0012, A-D10 y A-D18).
- Datos: núcleo "45" sin traducir; 5 LD con /stops fallido; `actualDeparture` de /stops sin usar.
- UI: menores en diseno_ui §7b. Monitorización: p95 por nodo pierde la primera medida (shortcut en metricas).
- Repo: `pydantic>=2.12` en pyproject; README §Estructura desactualizado (agents/, observability/ no existen).

## Próximo paso concreto
Hasta el ~17: dejar correr el compose (PC sin suspender, nunca `down -v`, ccf-todo y monitoring/ PARADOS).
Hacia el 17, conversación nueva: notebook 08 (Prometheus /api/v1/query_range: día/noche, picos, caídas,
latencias), anotando que se midió en Docker. Después, entrega (fase 11).

## Mapa de archivos
- README.md (puesta en marcha local y con Docker) · docs/plan_fases.md · docs/decisiones/ (ADR 0001-0014)
- docs/no_repetir.md → trampas por área, incluidas Contenedores y Entorno de Claude (VM): leer la del área que se toque
- docs/: esquema_datos, fuentes_datos, diseno_ui, diseno_rag, diseno_agentes (§9 verificación), plan_agentes, mapa_preguntas_agente
- docker-compose.yml (raíz) · docker/Dockerfile · .dockerignore · tests/unit/test_docker.py · monitoring/
- src/ccf/: ingestion/ processing/ detection/ storage/ api/ ui/ rag/ (busqueda.buscar) agentes/ (servicio.ServicioAgente)
- data/knowledge_base/ · data/evaluacion/ · notebooks/02, 03, 06, 07 · scripts/ (evaluar_*, preguntar_agente, medir_*)

## Datos y recursos
- Unión entre fuentes: trainCode (Radar) = id (Trenalia) = 5 primeros dígitos del tripId LD (Renfe); Cercanías: tripId Radar = Renfe
- Local: sqlite:///data/ccf.db, data/vectorstore/ (no se suben). Docker: volúmenes ccf_datos y ccf_qdrant-datos.

## No repetir (lo que afecta a todo; el resto en docs/no_repetir.md)
- `uv sync` sin un extra lo desinstala: siempre `--extra rag --extra rag-modelos --extra ui --extra agentes`.
- Con ccf-todo en marcha, `uv sync`/`uv run` fallan en Windows (.exe bloqueado): `uv run --no-sync`.
- No editar un notebook que Álvaro tenga abierto en VS Code (su Ctrl+S lo pisa): avisar y esperar.
- Claude, desde la VM: leer la sección "Entorno de Claude (VM)" de docs/no_repetir.md antes de lanzar nada.

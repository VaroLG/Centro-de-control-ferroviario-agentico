# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-17 (fase 11 en curso: README, capturas y apoyo hechos; faltan Lecturas, captura del agente y documento)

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
- F0-2 · Python, src layout (`ccf`), uv, sondeo 10 s, SQLAlchemy + SQLite (WAL), esquema en español · ADR 0001-0007, esquema_datos
- F3-5 · 6 tipos de alerta (TipoAlerta) con umbrales por segmento; API FastAPI (/metrics, PUT con X-API-Key); UI Streamlit · ADR 0008-0009
- F6 · RAG: 7 documentos, bge-m3 denso + reordenador gte + umbral 0,5, Qdrant; Recall@5 0,94 · ADR 0010-0011, notebook 06
- F11 · El índice puede ir sin los 4 textos no redistribuibles (catalogo.SOLO_LOCAL, aviso en el log); sin BOE/UE, IndiceIncompatible · README §Documentación del RAG
- F7 · Agente: NVIDIA Nemotron 3 Ultra (Groq a mano, nunca cambio silencioso), 8 herramientas por HTTP, guardrails en
  3 capas; evaluación 41/41, p50 33 s, p95 87 s · ADR 0012, diseno_agentes, mapa_preguntas_agente
- F7 · Vaivén de Renfe ignorado salvo 5 min: Cercanías con saltos atrás 17 % → 3 % (medida definitiva del 17) · normalizacion.sin_vaiven
- F8 · Prometheus + Grafana; métricas del dato calculadas desde la base en /metrics; panel aprovisionado · ADR 0013
- F9 · Reducida: SQLite en volumen, SIN PostgreSQL; 1 Dockerfile con 3 etapas, Qdrant servidor, caché HF en solo
  lectura, solo la API recibe el .env, puertos en 127.0.0.1 · ADR 0014
- Notebook 08 · Solo Docker (14 00:46 → 17 00:46, 72/72 h); noche 23-06 (se mantiene con los datos finales: 23 h
  = 30 % de la punta, 5 h = 21 %); CSV definitivo en data/metricas/prometheus_docker.csv.gz (EXTRAER=False)

## Estado
- 928 tests rápidos (+1 con torch) + 10 `lento` en verde, ruff limpio, 6 migraciones, CI con `-m "not lento"`.
- Recogida CERRADA el 17: CSV extraído, base copiada en data/ccf_docker_2026-12-17.db. El compose sigue en marcha.
- Fase 11 hecha (sin commit): README (§Estructura real, §Capturas, §Resultados, CI parcial), docs/arquitectura.md al
  día, docs/documento_explicativo/apoyo.md (datos y fuentes por apartado del guion), 4 capturas en docs/img/.
- Captura del agente SIN hacer: el 17 a las ~17:20 /consulta respondía "el modelo no responde" en 0,7 s (3 intentos,
  0 tokens): NVIDIA rechaza al momento (¿clave caducada, 429 o modelo retirado?). Mirar `docker compose logs api`.

## Pendientes (anotados, sin hacer)
- Detección: falsos positivos de `fallo_fuente` motivo `hueco_sondeo`. medir_vaiven.py: "9999" como "sin límite".
- UI: al pasar de LD/MD a Cercanías se queda el tren seleccionado en LD en el panel lateral; menores en diseno_ui §7b.
- NVIDIA gratuito: 429 o llamadas colgadas 60 s. Agente: "el AVE de las 10", id interno en historial_tren, "Medina
  del Campo" ambiguo (ADR 0012, A-D10 y A-D18).
- Datos: núcleo "45" sin traducir; 5 LD con /stops fallido; `actualDeparture` de /stops sin usar.
- Monitorización: p95 por nodo pierde la primera medida (shortcut en metricas). `pydantic>=2.12` en pyproject.

## Próximo paso concreto
1) `docker compose logs api --tail 80` → arreglar el LLM y hacer la captura del chat (docs/img/ui_asistente.png,
añadir a README §Capturas). 2) Revisar las 4 "Lectura" del notebook 08 (escritas el 17, sin re-ejecutar). 3) Commit y push (agents/ ya borrado el 17).
4) Rediseño de la UI (conversación aparte, 17-dic). 5) Documento explicativo (Álvaro) con docs/documento_explicativo/apoyo.md. Después, `docker compose down` (sin -v).

## Mapa de archivos
- README.md · docs/plan_fases.md · docs/decisiones/ (ADR 0001-0014) · docs/arquitectura.md · docs/documento_explicativo/
- docs/no_repetir.md → trampas por área, incluidas Contenedores y Entorno de Claude (VM): leer la del área que se toque
- docs/: esquema_datos, fuentes_datos, diseno_ui, diseno_rag, diseno_agentes (§9 verificación), plan_agentes, mapa_preguntas_agente, img/
- docker-compose.yml (raíz, incluye monitoring/) · docker/Dockerfile · .dockerignore · .github/workflows/ci.yml
- src/ccf/: ingestion/ processing/ detection/ storage/ api/ ui/ rag/ (busqueda.buscar) agentes/ (servicio.ServicioAgente) observability/
- data/knowledge_base/ · data/evaluacion/ · notebooks/02, 03, 06, 07, 08 · data/metricas/ · scripts/ (evaluar_*, preguntar_agente, medir_*)

## Datos y recursos
- Unión entre fuentes: trainCode (Radar) = id (Trenalia) = 5 primeros dígitos del tripId LD (Renfe); Cercanías: tripId Radar = Renfe
- Local: sqlite:///data/ccf.db, data/vectorstore/ (no se suben). Docker: volúmenes ccf_datos y ccf_qdrant-datos;
  copia de la recogida en data/ccf_docker_2026-12-17.db.

## No repetir (lo que afecta a todo; el resto en docs/no_repetir.md)
- `uv sync` sin un extra lo desinstala: siempre `--extra rag --extra rag-modelos --extra ui --extra agentes`.
- Con ccf-todo en marcha, `uv sync`/`uv run` fallan en Windows (.exe bloqueado): `uv run --no-sync`.
- No editar un notebook que Álvaro tenga abierto en VS Code (su Ctrl+S lo pisa): avisar y esperar.
- Claude, desde la VM: leer la sección "Entorno de Claude (VM)" de docs/no_repetir.md antes de lanzar nada.
- Capturas desde Claude in Chrome: la imagen se guarda en el entorno de Claude (JPEG del viewport) y se sube con
  device_commit_files; `scale` < 1 también encoge el archivo guardado.

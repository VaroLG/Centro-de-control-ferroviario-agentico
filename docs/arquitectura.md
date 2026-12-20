# Arquitectura

Despliegue con Docker Compose (ADR 0014). Cada caja es un servicio del `docker-compose.yml` de la raíz (o un proceso de
`ccf-todo` en local); el detalle de cada pieza está en el ADR citado.

```
  RadarDeTrenes · Trenalia · Renfe (GTFS-RT)
          │  sondeo cada 10 s (ADR 0005)
          ▼
  ┌─ sondeo (ccf-sondeo) ──────────────────────────────┐
  │ ingestion → processing → detection                 │      knowledge_base/ (7 documentos)
  │ clientes    esquema común   6 tipos de alerta      │              │ ccf-indexar (bge-m3)
  │             (vaivén, fusión) por umbrales, sin LLM │              ▼
  └──────────────────────┬─────────────────────────────┘      qdrant (índice del RAG, ADR 0010-0011)
                         │ storage (SQLAlchemy)                       ▲
                         ▼                                            │ buscar() + reordenador
                 SQLite ccf.db (volumen, WAL)                         │
                         │ lee                                        │
                         ▼                                            │
  ┌─ api (ccf-api, FastAPI, ADR 0008) ────────────────────────────────┴──┐
  │ /trenes /alertas /incidencias /estaciones /umbrales …               │
  │ POST /consulta → agente LangGraph (ADR 0012): entender → planificar  │──► LLM por API
  │   → herramientas (8, por HTTP a la propia API + RAG) → redactar,     │    (NVIDIA Nemotron;
  │   guardrails en 3 capas; conversaciones en conversaciones.db         │     Groq / local a mano)
  │ /metrics (Prometheus, ADR 0013)                                      │
  └──────────┬──────────────────────────────────────────┬────────────────┘
             │ ClienteAPI (HTTP)                        │ cada 15 s
             ▼                                          ▼
  ui (Streamlit, ADR 0009)                     prometheus ──► grafana (panel aprovisionado)
  panel LD/MD y Cercanías + chat
```

Reglas que dan forma al dibujo:
- Un solo escritor en la base (el sondeo); la API y el agente solo leen (por eso SQLite basta, ADR 0014).
- La detección no usa el LLM: el agente explica y consulta, no decide qué es una anomalía.
- El agente no importa `ccf.storage`: llega al dato por la API, como la UI (diseno_agentes, A4).
- Logs en JSON de todos los procesos (`ccf.observability.logs`); métricas solo por `/metrics`.

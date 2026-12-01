# Arquitectura

> Se completará a medida que se tomen decisiones (ver docs/decisiones/).

```
 APIs (RadarDeTrenes, Trenalia, Renfe)
        │  ingestion
        ▼
  processing ──► storage (instantáneas + histórico)
                     │
                     ▼
                 detection ──► alertas
                     │
   knowledge_base ─► rag ◄──── agents (tools + guardrails) ◄── LLM
                                  │
                                 api ──► ui (panel + chat)

 observability: métricas de todas las capas ─► monitoring/ (panel de seguimiento)
```

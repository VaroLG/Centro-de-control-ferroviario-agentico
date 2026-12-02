# 0005 — Ingesta por sondeo periódico (no SSE)
Fecha: 2026-12-02 · Estado: aceptada

## Contexto
RadarDeTrenes publica la flota cada 20 s (medido). Ofrece SSE, pero Trenalia y las estaciones solo admiten consulta.

## Decisión
Sondeo periódico para todas las fuentes: flota cada 10 s (medio periodo); el resto según su ritmo.

## Consecuencias
- Desfase medio ~10 s: aceptable para un centro de control.
- Un único mecanismo, más simple de testear y de monitorizar.
- SSE queda como mejora opcional.

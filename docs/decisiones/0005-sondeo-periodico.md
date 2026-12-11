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
- 2026-12-11: Radar limita `/fleet` a 10 peticiones/min por IP. Se sigue con 10 s, pero en UNA petición
  (`/fleet?type=all`, 6/min) en vez de una por segmento (12/min: un 429 cada 30 s). Si falla, faltan las dos flotas
  a la vez (la regla D no se evalúa en ninguna). SSE (`/fleet/stream`) no cuenta para el límite.

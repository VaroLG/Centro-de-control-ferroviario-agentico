# Fuentes de datos

Revisado: 2026-12-01. Volver a comprobar antes de implementar cada cliente.

## RadarDeTrenes — https://radardetrenes.com/api/v1
Gratuita, sin clave. Docs: https://radardetrenes.com/docs

| Endpoint | Qué da |
|---|---|
| `GET /fleet?type=ld,commuter,all` | Trenes en circulación (posición) |
| `GET /fleet/stream?type=...` | Lo mismo por SSE cuando cambia |
| `GET /trains/{id}` · `/stops` · `/route` · `/status` | Tren concreto, paradas con retraso real, recorrido |
| `GET /stations` · `/stations/{code}` · `/detail` | Catálogo de estaciones con coordenadas |
| `GET /stations/{code}/alerts` | Avisos e incidencias de la estación |
| `GET /stations/{code}/board-renfe` | Panel oficial de salidas/llegadas |
| `GET /stats/station/{code}?window=24h\|7d\|30d` | Puntualidad por estación |
| `GET /stats/train/{trainCode}?window=` | Puntualidad por tren |
| `GET /routes` · `/lines` · `/rolling-stock` | Corredores, líneas Cercanías (GeoJSON), material |

Límites: 100 req/s por IP; `429` + `Retry-After`. Frescura: flota ~5 s, paneles ~15 s, líneas 1 h.
Usar `ETag`/`If-None-Match`, una sola suscripción SSE por proceso y `User-Agent` con contacto.
Atribución: Renfe y Adif como fuente original + RadarDeTrenes como intermediario; no presentar la API como propia.
Extra: tiene un servidor MCP de solo lectura (`POST /mcp`).

## Trenalia — https://trenalia.org/api/v1
Docs: https://trenalia.org/api · OpenAPI: https://trenalia.org/openapi.json (fuente de verdad de endpoints).
- API REST pública de solo lectura. Endpoints clave para el proyecto (base `https://trenalia.org/api/v1`):
  - Estado: `/status`, `/trains` (filtros `min_delay`, `bbox`, `company`…), `/trains/{id}` (+ `/route`)
  - Interpretado: `/delays` (≥5 min), `/incidents` (Adif, texto original), `/alerts` (trenes parados/lentos, saltos de retraso), `/hypotheses`, `/service-alerts` (Cercanías)
  - Histórico y análisis: `/history`, `/opendata` + `/opendata/{journeys|segments|incidents}-AAAA-MM.csv`, `/analysis/punctuality|segments|incidents|restrictions`
  - Contexto: `/risks` (avisos AEMET, incendios…), `/stations/{code}/board`
- GTFS-Realtime 2.0 (protobuf, o `?format=json`): posiciones, retrasos por parada, alertas. Filtro `?agency=renfe|ouigo|iryo`. Caché 15 s, ETag, gzip.
- CSV mensuales: histórico de viajes, minutos perdidos por tramo, incidencias con impacto estimado → **útil para el histórico de la detección de anomalías**.
- Limitaciones: posiciones GPS solo de Renfe; Iryo/Ouigo estimadas.
Licencia: CC BY 4.0. Crédito: "Trenalia (trenalia.org), basado en datos públicos de Renfe y ADIF".

## Renfe Data — https://data.renfe.com/
- Posición vehículos AV/LD/MD (PB y JSON, cada 15 s): https://data.renfe.com/dataset/posicion-vehiculos-av-ld-md
- Horarios de viaje AV/LD/MD en tiempo real (JSON y PB, cada 30 s): https://data.renfe.com/dataset/horarios-viaje-alta-velocidad-larga-media-distancia
- Incidencias y avisos Cercanías (GTFS-RT y JSON, cada 20 s): https://data.renfe.com/dataset/incidencias-avisos
- Catálogo completo: https://data.renfe.com/dataset · Condiciones: revisar https://data.renfe.com/legal

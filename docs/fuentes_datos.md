# Fuentes de datos: documentación, límites y condiciones de uso

Revisado: 2026-12-02, leyendo la documentación y los avisos legales de cada fuente.
Implicaciones para la arquitectura: ver `docs/decisiones/0007-cumplimiento-fuentes-de-datos.md`.

## Visión general: origen e intermediarios

```
 Renfe Data (oficial, CC BY 4.0)                       ADIF
  ├ AV/LD/MD: posiciones + trip updates                 ├ paneles de estación
  ├ Cercanías: posiciones + trip updates + avisos       └ incidencias / avisos de obras
  └ GTFS estático (horarios previstos)
            │                                             │
            └──────────────┬──────────────────────────────┘
                           ▼
        RadarDeTrenes / Trenalia (no oficiales): unen tiempo real con horarios, ponen nombres,
        calculan retrasos en minutos, estiman posiciones (Iryo, Ouigo, Cercanías), agregan
        estadísticas e histórico, estructuran avisos
                           ▼
                     Nuestro sistema
```
Trenalia lo declara en `/status.sources`: `renfeLdRt`, `cercaniasPos`, `cercaniasAlertas`, `horarios_renfe` (GTFS),
`adif`, `adifPaneles` (vía RadarDeTrenes), además de AEMET, IGN, OSM, etc.
- **Renfe Data** es la fuente **original y oficial**. Datos "en bruto": códigos sin nombres, retrasos en segundos.
- **RadarDeTrenes** y **Trenalia** son proyectos **no oficiales** que reelaboran esos datos públicos. Más cómodos
  (nombres, uniones con GTFS, análisis), pero sin garantía de disponibilidad.

| | Renfe Data | RadarDeTrenes | Trenalia |
|---|---|---|---|
| Oficial | Sí (Renfe Operadora) | No | No (proyecto personal sin ánimo de lucro) |
| Clave / registro | No | No (token Bearer opcional) | No |
| Límite publicado | No | 100 req/s por IP, ráfaga 100 | No (mismo límite por IP para API y feeds, sin cifra) |
| Licencia de datos | CC BY 4.0 (fichas de dataset) + condiciones del portal | Reutilización con cita de fuente (Ley 37/2007) | CC BY 4.0 |
| Garantía de disponibilidad | No | No | No |
| Coste | Gratis | Gratis (se financia con publicidad) | Gratis |

---

## 1 · Renfe Data — https://data.renfe.com/

### Feeds en tiempo real (GTFS-Realtime 2.0, protobuf o JSON)
| Dataset | URL (JSON; `.pb` para protobuf) | Actualización | Contenido |
|---|---|---|---|
| Posición vehículos AV/LD/MD | https://gtfsrt.renfe.com/vehicle_positions_LD.json | 15 s | `tripId`, lat/lon, `currentStatus`, `stopId`. **Sin retraso** |
| Horarios de viaje AV/LD/MD (trip updates) | https://gtfsrt.renfe.com/trip_updates_LD.json | 30 s | Retraso por viaje y por parada **en segundos** (negativo = adelanto); **cancelaciones** (`CANCELED`) |
| Incidencias y avisos (solo Cercanías) | https://gtfsrt.renfe.com/alerts.json | 20 s | Avisos: accesibilidad, servicios por autobús, incidencias en vía |
| Ubicación de vehículos Cercanías | ficha: https://data.renfe.com/dataset/ubicacion-vehiculos | — | Posición GPS y estado (parado / en marcha) |
| Horarios de viaje Cercanías (trip updates) | https://gtfsrt.renfe.com/trip_updates.json | 20 s | Cancelaciones, cambios de hora, servicios añadidos, estaciones sin servicio |

Observado (2026-12-02): ~150 vehículos; algunos `id` repetidos y `stopId` ausente en parte → limpieza necesaria.
Las paradas son solo códigos (`stopId`): para nombres hace falta el **GTFS estático** de Renfe (catálogo: https://data.renfe.com/dataset).
`tripId` (LD/MD) = número de tren (5 dígitos) + dígito de secuencia + **fecha de salida** (p. ej. `1803512026-12-01` → tren 18035, 1/12): permite unir con las otras fuentes.
Trenalia `/schedule-changes` no sirve para cancelaciones en tiempo real (0 resultados frente a 15 en Renfe, 2026-12-02).

### Condiciones
- Fichas de dataset: **CC BY 4.0**. Aviso legal del portal (https://data.renfe.com/legal): uso comercial y no comercial permitido, con condiciones:
  - Citar la fuente: **"Origen de los datos: Renfe Operadora"**.
  - Indicar la **fecha de última actualización** si el documento la incluye; no alterar sus metadatos.
  - No desnaturalizar el sentido de la información.
  - No sugerir que Renfe participa, patrocina o respalda la reutilización.
- Sin garantía de disponibilidad ni responsabilidad por errores; el reutilizador responde frente a terceros (régimen sancionador, art. 11 Ley 37/2007).
- Límites de peticiones: **no publicados** → no consultar más rápido que su ritmo de actualización.

---

### Medido el 2026-12-02 (notebooks/02_analisis_fuentes.ipynb §6b y §10)
- `vehicle_positions_LD.json`: sin hora por tren y **cabecera 1 h por detrás** de la hora real (error de zona horaria en origen).
- `vehicle_positions.json` (Cercanías, https://gtfsrt.renfe.com/vehicle_positions.json, 20 s, CC BY 4.0): la hora de cada
  vehículo es la del feed (~5 valores distintos para ~460 trenes); estados `STOPPED_AT` / `INCOMING_AT` / `IN_TRANSIT_TO`.
- Las posiciones de Renfe son los mismos trenes que Radar (100 % LD, 99,9 % Cercanías), con los mismos huecos y congelados:
  **no se usan como fuente**; quedan como respaldo si Radar cae.
- La fecha al final del `tripId` LD (trip updates y vehicle positions) **no es el día del tren**: es una fecha interna.

## 2 · RadarDeTrenes — https://radardetrenes.com/api/v1
Docs: https://radardetrenes.com/docs · OpenAPI 3.1: https://radardetrenes.com/openapi.json (última revisión de la doc: 2026-10-05)

### Endpoints útiles
| Endpoint | Qué da |
|---|---|
| `/fleet?type=ld\|commuter\|all` · `/fleet/stream` (SSE) | Trenes en circulación con posición y `delayMinutes` |
| `/trains/{id}` · `/stops` · `/route` · `/status` | Tren concreto, paradas con retraso real, recorrido |
| `/stations` · `/stations/{code}` · `/detail` | Catálogo (1005 estaciones con coordenadas) |
| `/stations/{code}/alerts` · `/board-renfe` | Alertas de estación; panel oficial de salidas y llegadas (ADIF) |
| `/stats/station/{code}?window=24h\|7d\|30d` · `/stats/train/{code}` | Puntualidad agregada |
| `/routes` · `/lines` · `/rolling-stock` | Corredores, líneas Cercanías (GeoJSON), material |
| `/healthz` · `/readyz` | Estado del servicio |

### Límites y buenas prácticas (obligatorio respetarlos)
- **100 peticiones/s por IP, ráfaga 100.** Cabeceras `RateLimit-Policy` y `RateLimit` (restantes y segundos).
- **Por ruta y minuto** (doc revisada el 2026-12-07, nuevo para nosotros el 2026-12-11): `/fleet` **10/min**
  (`"fleet";q=10;w=60`), `/board-renfe` 40/min, `/stats/*` 30/min; se reponen de forma continua. `/fleet/stream`
  (SSE) no cuenta. Por eso se piden las dos flotas juntas (`/fleet?type=all`, 6/min): ld + commuter cada 10 s
  eran 12/min y daban un 429 cada 30 s.
- Al superarlo: **429** + `Retry-After` (segundos) + cuerpo `application/problem+json` con `code: rate_limited`.
- SSE: máximo de conexiones por IP (sin cifra) → una sola suscripción por proceso; si se supera, **503**.
- `Cache-Control` indica la frescura (flota ~5 s, paneles 15 s, líneas 1 h); **la flota no cambia más de una vez cada ~20 s** (medido: 20,0 s).
- `ETag` + `If-None-Match` → **304** si no hay cambios.
- `User-Agent` descriptivo con URL o contacto (recomendado; evita bloqueos).

### Condiciones
- API pública, gratuita, de solo lectura, sin planes de pago.
- **Atribución:** mantener la de **Renfe y ADIF** como fuente original y citar **RadarDeTrenes (https://radardetrenes.com)** como intermediario.
- Si se inserta su panel (iframe): mantener el enlace «Datos: RadarDeTrenes».
- **Prohibido redistribuir la API «como si fuera tuya».** Uso responsable: caché (y SSE).
- No oficial; sin relación con Renfe, ADIF, Iryo ni Ouigo. Información **orientativa**: puede tener desfases o cortes;
  **que un tren no aparezca no demuestra que esté cancelado**; para decisiones, canales oficiales.

### Estabilidad
- `v1`: los campos existentes no cambian de significado; **pueden aparecer campos nuevos sin aviso** (ignorar desconocidos).
- Cambios incompatibles: aviso previo y cabeceras `Deprecation` / `Sunset`. Versión desplegada: `X-Radar-Version`.
- Criterio de puntualidad que usa: Cercanías ≤ 3 min por parada; resto ≤ 5 min.
- Servidor MCP de solo lectura (`POST /mcp`, 11 herramientas: buscar_tren, ver_tablero, puntualidad_*, incidencias_estacion…).
- Contacto: contacto@radardetrenes.com

---

## 3 · Trenalia — https://trenalia.org/api/v1
Docs: https://trenalia.org/api · OpenAPI: https://trenalia.org/openapi.json (fuente de verdad de endpoints) · Aviso legal: https://trenalia.org/legal

### Endpoints útiles
- Estado: `/status` (incluye estado de cada fuente: `sources.*.ok`), `/trains` (`min_delay`, `bbox`, `company`…), `/trains/{id}`
- Interpretado: `/delays` (≥ 5 min), `/incidents`, `/service-alerts` (Cercanías/Rodalies estructurado), `/alerts`, `/hypotheses`
- Histórico y análisis: `/history`, `/opendata` + `/opendata/{journeys|segments|incidents}-AAAA-MM.csv`, `/analysis/*`
- Contexto: `/risks` (AEMET, incendios, sismos), `/stations/{code}/board`
- GTFS-RT 2.0 (posiciones, retrasos por parada, alertas), `?agency=renfe|ouigo|iryo`, `?format=json`

### Límites y buenas prácticas
- **Sin cifra publicada.** Feeds con el mismo límite por IP que la API. Caché 15 s (`max-age=15`; alertas 30 s), `ETag`, gzip.
- Aviso legal: «no hagas pruebas que degraden el servicio».

### Condiciones
- Datos: **CC BY 4.0**. Crédito exigido: **"Trenalia (trenalia.org), a partir de datos públicos de Renfe y ADIF"**.
- Los datos pertenecen a sus fuentes (Renfe, ADIF, AEMET, IGN, OSM…) y se rigen por sus condiciones.
- Código: AGPL v3 (solo afecta si se reutiliza su código; **nosotros solo consumimos datos**).
- No usar las alertas de alcance, «tramos en riesgo» ni **hipótesis de incidencia para decisiones de seguridad u operativas**.
- No oficial; datos posiblemente incompletos, retrasados o erróneos; sin garantía de disponibilidad.
- Limitaciones: Iryo y Ouigo no publican retrasos en vivo; sus posiciones son estimadas; el CSV del mes en curso es parcial.
- Contacto: info@trenalia.org

---

## 4 · Cartografía
Teselas de mapa de OpenStreetMap: **"© colaboradores de OpenStreetMap"** (ODbL) y, en su caso, el proveedor de teselas.

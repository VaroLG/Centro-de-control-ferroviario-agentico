# Hallazgos de la exploración de datos (notebook 01)

Ejecuciones: `data/raw/2026-12-01_noche/` (00:38) y `data/raw/2026-12-02_punta/` (09:30, cola de hora punta).

## Clave común entre fuentes
- `trainCode` (RadarDeTrenes) == `id` (Trenalia), p. ej. "13946". Retraso coincidente (19 min en ambas).
- RadarDeTrenes `id` lleva prefijo (`ld-13946`, `c-<tripId>`): usar `trainCode` para unir.

## Retraso
- Siempre en minutos enteros: `delayMinutes` (Radar) / `delay`, `shownDelay`, `projectedDelay` (Trenalia).
- Trenalia indica el origen del dato (`delaySource`) y si la posición es estimada (`estimated`, `precisionM`).

## Formatos de tiempo (normalizar a UTC en processing)
- ISO 8601: `timestamp`, `updatedAt` de la flota; `generatedAt`, `firstSeen` de Trenalia.
- Epoch en milisegundos: panel de estación (`plannedTime`, `updatedAt`).
- Epoch en segundos: `start` de incidencias de Trenalia.

## Flota (Radar)
- LD/MD y Cercanías tienen campos distintos: Cercanías añade `tripId`, `line`, `currentStationCode`,
  `nextPlatform`, `clusterCode`; LD/MD añade `productCode`, `previousStationCode`, a veces `speedKmh`, `stale`.

## Estaciones
- Catálogo Radar: 1005 estaciones con coordenadas, provincia y nivel de servicio. Código numérico (int).
- Zaragoza-Delicias = 4040. (71801 = Barcelona-Sants.)
- `/stats/station/{code}`: agregados históricos ya calculados (media, mediana, % puntualidad, patrón
  horario, distribución) → **referencia de "lo normal" por estación** para la detección.

## Incidencias y alertas
- Trenalia `/incidents` y `/service-alerts`: 74 avisos estructurados (línea, núcleo, severidad, obras,
  periodo, estaciones y trenes afectados). Mejor fuente de incidencias.
- Radar `/stations/{code}/alerts`: vacío en la prueba.
- Trenalia `/hypotheses`: incidencias inferidas con confianza → comparable con nuestra detección.
- Trenalia `/status.sources` informa del estado de cada fuente (p. ej. `adif` caído) → útil para monitorización del dato.

## Histórico
- Trenalia opendata: meses 2026-09 a 2026-12 (diciembre parcial).
- `incidents-AAAA-MM.csv`: 13 columnas (day, source, title, level, cause, regions, firstSeen, closedAt,
  hours, trainsAffected, minutesAccumulated, maxDelay…); noviembre: 3945 filas.

## Frescura (medida 2026-12-02, sección 3)
- RadarDeTrenes `/fleet`: publica una versión nueva **cada 20 s exactos** (3 periodos medidos, desviación 0),
  aunque su documentación habla de ~5 s de frescura de caché.
- Desfase al recibir el dato: mediana 10 s, máximo 19,2 s. Es el que corresponde a sondear en un momento
  aleatorio dentro del ciclo de 20 s (media = medio periodo): no es latencia de red.
- Consecuencia: sondear más rápido que 10 s no aporta nada; con SSE (`/fleet/stream`) el desfase bajaría a ~0
  tras cada publicación.
- Trenalia: caché declarada de 15 s; `generatedAt` es común a todos sus endpoints (un único ciclo de cálculo).

### Confirmación en hora punta (2026-12-02 09:30, 30 peticiones cada 10 s)
- Radar `/fleet?type=ld`: 16 versiones en 5 min, periodo 20,0 s (desv. 0,1). Desfase mediana 9,9 s, máx 19,8 s.
- Cabeceras: Radar `max-age=5`; Trenalia `max-age=15` (status, trains, incidents) y `max-age=30` (alerts).
- Trenalia llegó con desfase 0,1–4,5 s: su ciclo es más corto que el de Radar.
- Muestreo a medio periodo validado: intervalos alternos con 0 cambios y con cambios (ninguna versión perdida).
- Por cada versión nueva (~137 trenes LD/MD): se mueven 74–96 (55–70 %); cambian de retraso 0–13 (≈3 %).
  → Los eventos de retraso son pocos: guardar solo cambios reduce el histórico ~30 veces.

### Alcance de la medición y sondeo provisional
- Provisional: 5 peticiones cada 15 s a `type=ld`, ~00:40, con 1 solo tren. Cercanías y el periodo de
  Trenalia no se han medido; el ritmo de cambio de los retrasos queda sin conclusión.
- `updatedAt`/`generatedAt` = cuándo se generó la respuesta, no cuándo se midió la posición del tren.
- `max-age`: Radar `/fleet` 5 s; Trenalia `/status`, `/trains`, `/incidents` 15 s y `/alerts` 30 s.

| Dato | Sondeo (descartando marcas de tiempo repetidas) | Motivo |
|---|---|---|
| Radar `/fleet` | 10 s | Mitad del periodo medido en LD/MD; en Cercanías es una suposición |
| Trenalia `/trains`, `/incidents`, `/status` | 30 s | Prudente frente a su `max-age` |
| Trenalia `/alerts` | 60 s | Prudente frente a su `max-age` |

## Pendiente
- Repetir 3.2 y 3.3 de día con `N, INTERVALO = 30, 10`, también con `type=commuter`.
- Repetir en hora punta para volúmenes y distribución de retrasos representativos.

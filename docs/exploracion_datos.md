# Hallazgos de la exploración de datos (notebook 01)

Ejecución: 2026-12-02 ~00:20 (noche: pocos trenes en circulación, repetir de día para volúmenes reales).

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

## Pendiente
- Medir frescura real (sección 3 del notebook).
- Repetir en hora punta para volúmenes y distribución de retrasos representativos.

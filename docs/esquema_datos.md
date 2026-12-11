# Esquema común de datos (borrador para revisión)

Fecha: 2026-12-02 · Estado: **aceptado** e implementado en modelos Pydantic (revisable durante la implementación). Base: respuestas reales en `data/raw/` y ADR 0007 (fuentes de la verdad).
Convenciones: horas siempre en **UTC** (`datetime` con zona); retrasos en **minutos enteros**; códigos de estación
como **texto de 5 dígitos** (`"04040"`); campos desconocidos de las APIs se ignoran.

Leyenda de origen: **R** = RadarDeTrenes · **T** = Trenalia · **N** = nuestro (calculado).

---

## 1 · Tren — estado actual de un tren en circulación
Una fila por tren; se sobrescribe en cada sondeo. Tabla `trenes`.
Solo trenes en circulación: al registrar su `desaparece` la fila se borra (el histórico queda en `eventos_retraso`).

| Campo | Tipo | Oblig. | Origen | Notas |
|---|---|---|---|---|
| `id` | str | sí | N | `"{segmento}-{codigo_tren}-{fecha_salida}"`, p. ej. `ld-13946-2026-12-02` |
| `codigo_tren` | str | sí | R `trainCode` · T `id` | **Clave de unión entre fuentes** |
| `segmento` | `ld` \| `cercanias` | sí | R `type` | `long_distance`→`ld`, `commuter`→`cercanias`. Decide la pestaña de la UI |
| `fecha_salida` | date | sí | R `/trains/{id}/stops` · N | Día (hora de Madrid) de salida desde el origen: `departureTime` de la primera parada. Una consulta por tren al aparecer (se cachea). Si no hay dato (p. ej. Cercanías): día en que se vio por primera vez |
| `trip_id` | str | no | R `tripId` | Solo Cercanías |
| `operador` | str | no | T `company` | Normalizado: `Renfe`, `Iryo`, `Ouigo` (llega "Renfe" y "RENFE") |
| `producto` | str | sí | R `productName` | AVE, Alvia, Avant, Media Distancia, Cercanías… |
| `categoria` | str | no | R `productCategory` · T `group` | `AV`, `LD`, `MD`, `CERC`… |
| `linea` | str | no | R `line` | Solo Cercanías (`C8a`, `R2N`) |
| `nucleo` | str | no | R `clusterCode` | Solo Cercanías; código → nombre (Madrid, Barcelona…) |
| `origen_codigo` / `origen_nombre` | str | sí / no | R `originCode` / `originName` | El nombre falta en ~3 % de Cercanías: se rellena desde `Estacion` por código |
| `destino_codigo` / `destino_nombre` | str | no | R `destinationCode` / `destinationName` | En Cercanías a veces llega `""` y sin nombre (~1/300) → `None` (destino desconocido) |
| `ultima_estacion_codigo` | str | no | R `previousStationCode` (LD) · `currentStationCode` (Cercanías) | Unifica dos campos distintos |
| `proxima_estacion_codigo` / `_nombre` | str | no | R `nextStationCode` / `nextStationName` | |
| `proxima_llegada` | datetime | no | R `nextStationArrival` | Llega con +01:00 → convertir a UTC |
| `anden_proximo` | str | no | R `nextPlatform` | Solo Cercanías |
| `lat` / `lon` | float | sí | R `latitude` / `longitude` | |
| `velocidad_kmh` | int | no | R `speedKmh` · T `speedKmh` | |
| `rumbo` | int | no | T `bearing` | Para orientar el icono en el mapa |
| `posicion_estimada` | bool | sí | T `estimated` · N | Cercanías de R = aproximada entre estaciones |
| `posicion_horario` | bool | sí | T `live` (negado) | Sin tiempo real: posición sacada del horario (medido: mediana 49 km de la real). Icono propio en el mapa |
| `precision_m` | int | no | T `precisionM` | |
| `retraso_min` | int | no | consolidado | Valor elegido a partir de `ObservacionFuente` (R si es reciente; si no, T) |
| `retraso_registrado_min` | int | no | N | Último retraso escrito en `eventos_retraso`: referencia de la histéresis de 2 min (notebook 02 §13) |
| `retraso_proyectado_min` | int | no | T `projectedDelay` | |
| `accesible` | bool | no | R `accessible` | |
| `material` | list[str] | no | R `rollingStock` | |
| `obsoleto` | bool | sí | R `stale` · N | `stale` de Radar **o** detector de congelados (anterior = siguiente y llegada prevista pasada > 60 min; notebook 02 §7c) **o**, en Cercanías, mismas coordenadas ≥ 20 min con el retraso subiendo ≥ 0,8 min/min (notebook 07). La UI lo marca; la detección no lo evalúa |
| `dato_incompleto` | bool | sí | N | El tren llegó mal formado en la última instantánea: se conserva el último dato bueno; vuelve a `False` al llegar bien |
| `en_marcha` | bool | no | N | Velocidad ≥ 5 km/h o desplazamiento > 150 m desde la actualización anterior; `None` si no se sabe |
| `visto_por_ultima_vez` | datetime | no | N | Último momento en que alguna fuente lo daba por vivo (Radar, Trenalia en tiempo real o su viaje en Renfe). Regla de desaparición |
| `ts_posicion` | datetime | sí | R `timestamp` | Momento de la posición |
| `ts_fuente` | datetime | sí | R `updatedAt` | Versión de la instantánea (cambia cada 20 s) |
| `ts_ingesta` | datetime | sí | N | Cuándo lo guardamos nosotros |
| `fuente` | str | sí | N | Fuente usada en la consolidación: `radar` o `trenalia` (respaldo) |

## 1b · ObservacionFuente — último dato de cada fuente para cada tren
Una fila por (tren, fuente); se sobrescribe en cada sondeo (no crece). Tabla `observaciones_fuente`.
De aquí sale la consolidación hacia `Tren` y la métrica de concordancia entre fuentes.

| Campo | Tipo | Oblig. | Origen | Notas |
|---|---|---|---|---|
| `tren_id` + `fuente` | str | sí | N | PK compuesta; `fuente` ∈ {`radar`, `trenalia`} (ampliable) |
| `retraso_min` | int | no | R `delayMinutes` · T `delay` | |
| `lat` / `lon` | float | no | R · T | |
| `posicion_estimada` | bool | no | T `estimated` · N | |
| `ts_fuente` | datetime | sí | R `updatedAt` · T `generatedAt` | Hora del dato **de esa fuente** (comparación honesta) |
| `ts_ingesta` | datetime | sí | N | |

**Regla de consolidación** (`processing/consolidacion.py`; análisis reproducible en `notebooks/02_analisis_fuentes.ipynb`).
Unión (`emparejar`): **mismo `codigo_tren` + mismo origen** (§4b: en LD coinciden 198/199, pero entre segmentos 12/32
parejas eran trenes distintos con el mismo número; esos tenían otro origen). Hasta el 2026-12-11 se exigía también el
destino; se quitó porque Radar da a veces solo el tramo de Cercanías de un regional y Trenalia el trayecto entero
(15856 R2N; 13 trenes así en las capturas: `scripts/medir_emparejamiento.py`). Segmento, fecha e id salen de Radar.
- Radar *al día* = instantánea < 60 s **y** tren no `stale`. Trenalia *sirve* = < 60 s **y** tiempo real (no `posicion_horario`).
1. Radar al día → manda Radar; si Trenalia sirve, aporta `operador`, `rumbo`, `retraso_proyectado_min`, `precision_m`
   (y `velocidad_kmh` si falta).
2. Radar no al día y Trenalia sirve → respaldo (lo estable de Radar + lo vivo de Trenalia). Si Radar lo marca `stale`,
   solo si Trenalia lo sitúa a > 250 m de la posición congelada (medido: 0–80 m en 99 casos) (medido: ambas heredan el congelado de Renfe).
3. Solo Trenalia → Tren de Trenalia (también de horario, con su marca).
4. Nada mejor → último dato con `obsoleto = True`.
Medido (captura 2026-12-02 12:00, 20 min): 1/441 trenes congelados; Trenalia cubre 10 de 12 huecos de Radar en LD y
3 de 49 en Cercanías; Renfe Data (viaje en servicio) cubre 8 de 8 en LD y 29 de 40 (en todo o en parte) en Cercanías.

## 1c · ParadaRecorrido — recorrido de un tren LD
Una fila por (tren, parada), de Radar `/trains/{id}/stops` (R). Se escribe una vez, en la vuelta en que se conoce la
`fecha_salida` del tren (es la misma petición); se borra con el tren (FK ON DELETE CASCADE). Tabla `paradas_recorrido`.
Cercanías no tiene /stops: sigue con `ultima_estacion_codigo`.

| Campo | Tipo | Oblig. | Origen | Notas |
|---|---|---|---|---|
| `tren_id` + `orden` | str + int | sí | N | PK compuesta; `orden` 1 = origen, en el orden de Radar |
| `estacion_codigo` | str | sí | R `stationCode` | 5 dígitos |
| `estacion_nombre` | str | sí | R `stationName` | |
| `tipo_parada` | str | no | R `stopType` | Tal cual (`COMMERCIAL_STOP`…) |
| `llegada_prevista` / `salida_prevista` | datetime | no | R `arrivalTime` / `departureTime` | Previstas (ms → UTC); el origen no trae llegada, el destino no trae salida (2026-12-10) |

Sin retraso ni horas reales: /stops se pide una vez por tren. Desde 2026-12-10 trae la hora real observada de las
paradas pasadas (`actualDeparture`…) y estimada de las que faltan (`predicted…`): se decide al usar el recorrido.
`fecha_salida` = día (Madrid) de la primera salida prevista del recorrido; sin ninguna, fallo de /stops.
Hora de paso aproximada = `salida_prevista` (en el destino, `llegada_prevista`) + `Tren.retraso_min` (vivo). Una parada
inválida descarta el recorrido entero (log `recorrido_descartado`); el tren se guarda igual. Si las horas no van en
orden (paso atrás o > 6 h entre paradas seguidas: el 15702 llegó con el origen el día 10 y el resto el 11), se guarda
sin horas (log `recorrido_horas_incoherentes`): estaciones y orden siguen sirviendo para "ya ha pasado".

Uso (2026-12-10, `processing/recorrido.py`): parada **pasada** = va antes de la próxima estación del tren en su recorrido
(sin próxima: terminó, todas; próxima fuera del recorrido: ninguna). Sin recorrido, "ya pasó por X" = X es su última
estación y no la próxima (en el andén Radar da las dos iguales), sin hora. API: `GET /trenes/{id}/recorrido` (paradas
marcadas) y `GET /estaciones/{codigo}/pasados` (trenes que ya pasaron, del más reciente al más antiguo).

## 2 · Estación — catálogo (cambia poco; refresco diario)
Tabla `estaciones`.

| Campo | Tipo | Oblig. | Origen | Notas |
|---|---|---|---|---|
| `codigo` | str | sí | R `code` | **Normalizar a 5 dígitos**: el catálogo lo da como número (`4040`) y la flota como texto (`"05000"`) |
| `nombre` | str | sí | R `name` | |
| `lat` / `lon` | float | sí | R `latitude` / `longitude` | |
| `ciudad` / `provincia` | str | no | R `city` / `province` | |
| `es_cercanias` | bool | sí | R `isCommuter` | |
| `tipo` | str | no | R `type` | |
| `nivel_servicio` | int | no | R `serviceLevel` | |
| `accesibilidad` | int | no | R `accessible` | Escala de la fuente (0–2) |

## 3 · Incidencia — avisos e incidencias activas o programadas
Unión de T `/incidents` y T `/service-alerts` (comparten `id`). Tabla `incidencias`.

| Campo | Tipo | Oblig. | Origen | Notas |
|---|---|---|---|---|
| `id` | str | sí | T `id` | p. ej. `AVISO_529806` |
| `fuente_original` | str | sí | T `source` | Renfe Cercanías, Rodalies (Generalitat), ADIF… (atribución) |
| `titulo` / `texto` | str | sí | T `title` / `text` | Texto original en español |
| `nivel` | str | sí | T `level` | Normalizado: `info`, `aviso`, `afecta` |
| `severidad` | int | no | T `severity` (service-alerts) | 0–3; ordenar y filtrar alertas |
| `es_obra` | bool | no | T `works` | Programada vs imprevista |
| `segmento` | str | sí | N | `cercanias` / `ld` según origen y líneas |
| `nucleo` | str | no | T `nucleo` | |
| `lineas` | list[str] | no | T `lines` | |
| `estaciones` | list[EstacionAfectada] | no | T `stations` | Trenalia da nombre + lat/lon, no código: `{nombre, lat, lon, codigo?}`; el código se busca en el catálogo por coordenadas (si no, `None`) |
| `trenes` | list[str] | no | T `trains` | `codigo_tren` afectados → enlaza con `Tren` |
| `inicio` / `fin` | datetime | no | T `start` (epoch s) / `end`, `period` | |
| `primera_vez_vista` | datetime | sí | T `firstSeen` | |
| `activa` | bool | sí | T `expired`, `upcoming` · N | Afecta **ahora**: ni caducada ni programada (`upcoming`). Las programadas se guardan con `False` |
| `causa` / `efecto` | str | no | T `cause` / `effect` | Suelen venir vacíos |
| `url` | str | no | T `url` | |
| `ts_fuente` / `ts_ingesta` | datetime | sí | T `generatedAt` / N | |

## 4 · EventoRetraso — histórico (solo se añaden filas)
Se escribe cuando un tren aparece, cambia de retraso o desaparece. `cambio_retraso` con **histéresis de 2 min**: cuando
el retraso se aleja ≥ 2 min del último valor registrado (medido, notebook 02 §13: el 76 % de los cambios son de ±1 min y
casi nunca vaivenes; la histéresis evita el 57 % de los eventos y conserva la tendencia con 1 min de error).
Base de "lo normal" y de la detección. Tabla `eventos_retraso`.

| Campo | Tipo | Oblig. | Origen | Notas |
|---|---|---|---|---|
| `id` | int | sí | N | Autoincremental |
| `tren_id` | str | sí | N | → `Tren.id` |
| `codigo_tren` / `segmento` / `producto` / `linea` | str | — | copia de `Tren` | Desnormalizado: consultas de histórico sin unir tablas |
| `tipo` | str | sí | N | `aparece` \| `cambio_retraso` \| `desaparece` |
| `ts` | datetime | sí | R `updatedAt` | |
| `retraso_anterior_min` / `retraso_min` | int | no | N / R | |
| `ultima_estacion_codigo` / `proxima_estacion_codigo` | str | no | R | Dónde ocurrió |
| `lat` / `lon` | float | no | R | |

`desaparece` es solo un hecho observado: **no implica cancelación** (ADR 0007).
**Cuándo se registra `desaparece`** (`processing/desaparicion.py`, regla D): el tren falta en Radar, ninguna otra fuente
lo tiene (Trenalia en tiempo real o su viaje en servicio en Renfe) y hace ≥ 5 min de `visto_por_ultima_vez`. Hasta el
2026-12-11 un tren cuya próxima parada era el destino se cerraba al momento si Renfe confirmaba el final del viaje; se
quitó porque parpadeaba (696 de 5951 cierres volvieron, la mitad en 18 s: `scripts/medir_parpadeo.py`). Simulado
(notebook 02 §8b): Cercanías 4/49 falsos sin Renfe y 5/40 con Renfe; LD 1/12 y 0/8; terminados cerrados en < 1 min con
Renfe. Mientras tanto el tren se muestra con su último dato, `obsoleto`.
Excepción (T2, 2026-12-11): un Cercanías que Radar da **parado en su destino** (última = próxima = destino,
`desaparicion.en_destino`) se cierra en esa misma vuelta con `llego_a_destino`, sin regla D ni Trenalia: Radar lo
mantenía hasta 24 h con Renfe dándolo en servicio (`scripts/medir_en_destino.py`).

**Contexto del `desaparece`** (base de las alertas de pérdida de seguimiento, fase 3): `motivo` (`llego_a_destino` |
`sin_senal`), `en_marcha`, `velocidad_kmh`, `visto_por_ultima_vez`, `simultaneos` (trenes del mismo segmento y núcleo
que cayeron en la misma instantánea). Notebook 02 §9: en marcha y sin señal ≈ 16/h (3 de 11 falsos); además aislados ≈ 6/h (0 falsos).

## 4b · Cancelación — trenes cancelados (dato explícito, nunca deducido)
Fuente: **Renfe Data** trip updates, entidades con `scheduleRelationship = CANCELED`
(LD/MD: `https://gtfsrt.renfe.com/trip_updates_LD.json`, 30 s · Cercanías: `https://gtfsrt.renfe.com/trip_updates.json`, 20 s).
Leyenda: **F** = Renfe Data. Tabla `cancelaciones`.

| Campo | Tipo | Oblig. | Origen | Notas |
|---|---|---|---|---|
| `id` | str | sí | N (calculado) | `trip_id` + `-` + `fecha_salida`, en LD y Cercanías |
| `trip_id` | str | sí | F `tripId` | LD: 5 dígitos + 1 dígito + una fecha **interna** que no es la del tren (`0019412026-12-01` en un tren del día 2; notebook 02 §6b). Cercanías: sin fecha (`1035X20448C4b`), igual al `tripId` de Radar |
| `codigo_tren` | str | LD sí · Cerc. no | N | LD/MD: 5 primeros dígitos del `tripId` (`00194`, coincide con `trainCode` de Radar). Cercanías: deducible del `tripId` solo en ~96 % (no siempre: `35713` ≠ tren `23713`) → se rellena al cruzar con `Tren` por `trip_id`, que es exacto |
| `fecha_salida` | date | sí | N | Día (Madrid) de `header.timestamp`, en LD y Cercanías |
| `segmento` | str | sí | N | Según el feed (`trip_updates_LD` → `ld`; `trip_updates` → `cercanias`) |
| `tren_id` | str | no | N | → `Tren.id` si ese tren está en nuestra base |
| `primera_vez_vista` | datetime | sí | N | |
| `ts_fuente` | datetime | sí | F `header.timestamp` (epoch s) | |
| `vigente` | bool | sí | N | Sigue apareciendo en el feed |

Observado (2026-12-02 ~09:50): 15 cancelaciones LD/MD en Renfe mientras Trenalia `/schedule-changes` devolvía 0 → ese
endpoint no refleja cancelaciones en tiempo real. (Corregido: no eran "13 del día anterior"; la fecha del `tripId` no es la del tren.)

## 5 · EstadoFuente — salud de cada fuente (monitorización del dato)
Una fila por endpoint, actualizada en cada sondeo. Tabla `estado_fuentes`.

| Campo | Tipo | Notas |
|---|---|---|
| `fuente` / `endpoint` | str | PK compuesta, p. ej. `radar` + `/fleet?type=ld` |
| `ultimo_ok` | datetime | Última respuesta correcta |
| `ultimo_error` / `error` | datetime / str | |
| `http_status` | int | Incluye 304 (sin cambios) y 429 |
| `latencia_ms` | int | |
| `desfase_s` | float | `ahora − ts_fuente` |
| `n_registros` | int | Trenes / incidencias recibidos |
| `n_descartados` | int | Elementos mal formados descartados en el último sondeo (alerta de calidad) |
| `etag` | str | Para la siguiente petición condicional |
| `version_api` | str | R `X-Radar-Version` |
| `aviso_deprecacion` | bool | Cabeceras `Deprecation` / `Sunset` presentes |

---

## 6 · Alerta — anomalías detectadas (fase 3)
Una fila por alerta; **mientras está activa se actualiza la misma** (estado con clave, no evento). Las cerradas se quedan
(histórico). La genera `ccf-sondeo` al final de cada vuelta, en la misma transacción (`detection/detector.py`). Análisis
de cada decisión: notebook 03. Tabla `alertas`.

| Campo | Tipo | Oblig. | Notas |
|---|---|---|---|
| `id` | str | sí | Calculado: `{tipo}-{clave}-{inicio}`. Si se cierra y vuelve a pasar, es otra alerta |
| `tipo` / `clave` | str | sí | Calculados de la evidencia. La detección fusiona por (tipo, clave) con las activas |
| `evidencia` | JSON | sí | Tipada por tipo (unión discriminada). Sin sus campos calculados |
| `severidad` / `severidad_max` | str | sí | `info` \| `aviso` \| `grave`: la actual y la peor que tuvo |
| `titulo` | str | sí | Frase para la UI, generada por la regla (sin LLM) |
| `segmento` / `nucleo` | str | no | |
| `trenes` / `estaciones` | lista | sí | `Tren.id` y códigos afectados |
| `primera_vez` / `ultima_vez` / `cerrada_en` | datetime | sí / sí / no | `activa` (calculado, guardado) = `cerrada_en` vacío |

**Tipos de alerta** (la clave entre paréntesis):

| Tipo | Cuándo | Severidad |
|---|---|---|
| `retraso` (tren) | Retraso ≥ aviso / grave del segmento (configurables; por defecto LD 30/60, Cercanías 15/30). Si es **inusual** para ese tren (> max(p95 + 5, 10), solo LD) sube un nivel; por debajo de aviso = info. Con la alerta abierta, los umbrales bajan 2 min (histéresis) | info · aviso · grave |
| `corredor` (línea en núcleo / trayecto LD) | ≥ 2 trenes retrasados (LD, mismo trayecto entre estaciones consecutivas) o ≥ 3 (Cercanías, misma línea en su núcleo) | aviso; grave con el doble |
| `incidencia` (incidencia) | Incidencia activa de nivel `afecta` (también obras) con ≥ 1 tren afectado retrasado (su línea en su núcleo, trenes o estaciones que nombra) | la del peor tren |
| `perdida_seguimiento` (tren) | `desaparece` sin señal, en marcha y aislado; dura hasta que el tren vuelve o 20 min | aviso |
| `fallo_fuente` (motivo-segmento-núcleo) | ≥ 5 trenes del mismo núcleo sin señal a la vez (`caida_nucleo`), o > 10 min sin ver al tren (`hueco_sondeo`: el sondeo estuvo parado); dura hasta que vuelve la mayoría o 20 min | aviso · info |
| `salto_posicion` (tren) | Dos posiciones a > 420 km/h y > 20 km; se mantiene 20 min tras el último salto | info |

**Cierre**: una alerta que deja de detectarse se cierra tras **2 min** de gracia (desde su `ultima_vez`).

### 6b · UmbralesAlerta y ReferenciaRetraso — configuración de la detección
- `umbrales_alerta` (clave `segmento`): `aviso_min`, `grave_min` (grave > aviso, CHECK en la base), `actualizado`. Los
  escribe la API (`PUT /umbrales/{segmento}`, ADR 0008) desde la UI; sin fila, valores por defecto del código. El detector los lee en cada vuelta.
- `referencia_retraso` (clave `nivel` + `clave` + `estacion_codigo`): p95 del retraso de un tren (`nivel = tren`, clave =
  código) o de un producto (`nivel = producto`, nombre de Trenalia) en una estación, con `n` (≥ 20) y el `mes` del CSV
  `journeys` de Trenalia (CC BY 4.0). La sustituye entera `uv run ccf-referencia --mes AAAA-MM`; `ccf-sondeo` la carga al
  arrancar. Solo LD (el CSV no trae Cercanías).

## Implementación
- Modelos de fuente (cada API tal cual): `src/ccf/ingestion/modelos_fuente.py`.
- Modelos de dominio (este esquema): `src/ccf/processing/modelos.py`. Validadores: horas → UTC (sin zona = error),
  códigos de estación → 5 dígitos, operador canónico. `Tren.id` y `Cancelacion.id` son calculados.
- Validación tren a tren (`processing/validacion.py`): un elemento mal formado se descarta con aviso y no tumba
  la respuesta; un tren descartado **no** cuenta como `desaparece`. Sobre (`updatedAt`…) inválido = respuesta rechazada.
- Normalización fuente → dominio: `processing/normalizacion.py` (Radar, Trenalia, Renfe). Categorías Trenalia→Radar:
  ave→AV, avlo→AVLO, avant→AV-MD, alvia/euromed→LD, md→MD, ouigo/iryo→AV. Estaciones de avisos: código del catálogo
  si hay una a ≤100 m (medido: o 0 m o >440 m).
- Tablas: `src/ccf/storage/tablas.py` (SQLAlchemy Core; una tabla por modelo, mismas columnas, comprobado por test).
  Listas en JSON; CHECK con los valores de los `Literal`; FK solo `observaciones_fuente.tren_id` y
  `paradas_recorrido.tren_id` → `trenes.id` (ON DELETE CASCADE); horas con `HoraUTCSQL` (UTC con zona también en SQLite). Migraciones: Alembic (`migraciones/`).
- Eventos de un sondeo: `processing/eventos.py` (`calcular_cambios`, sin base) devuelve el plan; `storage/repositorio.py`
  lo aplica en una sola transacción por sondeo. `cambio_retraso`: histéresis de 2 min respecto a `retraso_registrado_min`.
- Vigencia (`processing/vigencia.py`, notebook 02 §11): una cancelación o incidencia guardada que falta en un feed leído
  correctamente pasa a `vigente`/`activa = False` en la primera ronda; si el feed no está disponible o trae descartes, no se
  toca. `vigente = False` = Renfe ya no la publica (no que el tren se haya restablecido): "cancelaciones de hoy" se consulta
  por `fecha_salida`. Al guardar se conserva la `primera_vez_vista` más antigua y el `tren_id` ya enlazado.
- Ingesta: `ingestion/cliente.py` + `fuentes.py` (una función por endpoint); bucle `ingestion/bucle.py` (`ccf-sondeo`).
  Si la flota de Radar de un segmento no está disponible, la regla D no se evalúa para ese segmento.
- Detección (`src/ccf/detection/`): `modelos.py` (Alerta, evidencias, umbrales, referencia), una regla por fichero
  (`retraso.py`, `corredor.py`, `incidencia.py`, `seguimiento.py`, `salto.py`, funciones puras), `detector.py` (las aplica
  todas), `ciclo.py` (abrir / actualizar / cerrar con gracia) y `referencia.py` (comando `ccf-referencia`).

## Pendiente
- (resuelto 2026-12-02) Formato del `tripId` de Cercanías: sin fecha y sin código → unión por `trip_id`.

## Decisiones
1. ✅ 2026-12-02 · Nombres de campo en **español**.
2. ✅ 2026-12-02 · Clave del tren: `codigo_tren + fecha_salida` (día de salida desde el origen, convención ferroviaria).
   Nota: `launchingDate` de la API **no** sirve (es la hora de la consulta, no la fecha del tren).
3. ✅ 2026-12-02 · Retraso por fuente en tabla aparte `observaciones_fuente` + consolidación en `Tren`
   (cada fuente con su hora; respaldo natural; nuevas fuentes sin cambiar el esquema).
4. ✅ 2026-12-02 · Dos capas de modelos: fuente (`ingestion/`) y dominio (`processing/`); las convenciones las aplica el modelo de dominio.
5. ✅ 2026-12-02 · Cancelaciones de Cercanías: unión con `Tren` por `trip_id`; `codigo_tren` opcional.
6. ✅ 2026-12-02 · `Incidencia.estaciones`: objetos con nombre, coordenadas y código opcional.
7. ✅ 2026-12-02 · Validación tren a tren; alerta en log + `EstadoFuente.n_descartados` + `Tren.dato_incompleto`. Umbral de consolidación: 60 s.
8. ✅ 2026-12-02 · `destino_codigo` opcional (llega vacío en algunos Cercanías).
9. ✅ 2026-12-02 · Consolidación: respaldo = Radar estable + campos vivos de Trenalia; enriquecimiento siempre; unión solo por código.
10. ✅ 2026-12-02 · `Incidencia.activa` = vigente ahora (programadas con `False`).
11. ✅ 2026-12-02 · Tras medir: respaldo de un tren `stale` solo si Trenalia lo ve moverse; `posicion_horario` con icono propio.
12. ✅ 2026-12-02 · Regla D para `desaparece` (margen 5 min con Renfe/Trenalia como evidencia; cierre inmediato al llegar a destino). Tolerancia de movimiento 250 m.
13. ✅ 2026-12-02 · Unión por código + origen + destino; cierre por destino solo con Renfe disponible; contexto de `desaparece` para alertas (notebook 02).
14. ✅ 2026-12-02 · Cancelación: fecha_salida = día del feed e id = trip_id + fecha (la fecha del tripId LD es interna). Detector de congelados como segunda señal de `obsoleto`. Posiciones de Renfe Data no se usan (mismos datos que Radar).

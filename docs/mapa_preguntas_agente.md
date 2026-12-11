# Mapa de preguntas del agente (revisión de fondo, 2026-12-11)

Para qué: dejar de arreglar fallos uno a uno. Cada fila es un **tipo** de pregunta que hará un usuario: qué la
responde hoy, qué falta y qué debe dar el agente cuando no tiene el dato exacto (decidido por Álvaro el 2026-12-11:
"lo que no sabe + lo relacionado", nunca una negativa seca). La tanda grande de `scripts/preguntar_agente.py`
pregunta por todos estos tipos; sus fallos se agrupan por la columna **Tipo**, no caso a caso.

Leyenda de **Hoy**: ✅ lo responde · 🟡 en parte (solo LD, solo ahora…) · ❌ no hay dato · ⛔ fuera de tema.

## Datos de la red (tiempo real)

| Tipo | Ejemplo | Hoy | Lo responde | Hueco | Si no hay dato exacto, dar… |
|---|---|---|---|---|---|
| retraso | ¿Cuánto retraso lleva el 622? | ✅ | estado_tren | — | — |
| donde | ¿Dónde está el 605? | ✅ | estado_tren (última y próxima) | — | — |
| paso | ¿Ha pasado el 605 por Calatayud? | 🟡 | estado_tren(estacion) | Cercanías sin recorrido | su última y próxima estación |
| llegada | ¿A qué hora llega el 605 a Pamplona? | 🟡 | estado_tren(estacion) | Cercanías sin recorrido; hora = prevista + retraso de ahora | próxima estación y su llegada |
| origen_destino | ¿De dónde sale y a dónde va el 3141? | ✅ | estado_tren | — | — |
| anden | ¿Por qué vía llega el 605? | ❌ | — | `anden_proximo` se guarda (216/439 trenes) pero ninguna herramienta lo da | próxima estación y hora |
| detalle_tren | ¿Qué tren es, va rápido, es accesible? | ❌ | — | `velocidad_kmh`, `material`, `accesible` se guardan, no se dan | producto, operador, retraso |
| cancelado | ¿Está cancelado el 622? | ❌ | — | la tabla `cancelaciones` (400 filas, feed de Renfe) no tiene ruta en la API ni herramienta | si circula ahora o no (estado_tren) e incidencias |
| entre_ciudades | ¿Qué trenes van de Madrid a Barcelona? | 🟡 | trenes_entre | solo origen y destino final; solo los que circulan ahora | los que salen de A o llegan a B (estado_estacion) |
| tren_por_hora | El AVE de las 10 a Barcelona | ❌ | — | no hay horario; la salida prevista del origen está en el recorrido (LD) | trenes_entre con sus próximas paradas |
| horario_futuro | ¿Qué trenes hay mañana a Sevilla? | ❌ | — | no hay horario cargado (GTFS) | lo que circula ahora en ese trayecto, dicho como "ahora" |

## Estaciones

| Tipo | Ejemplo | Hoy | Lo responde | Hueco | Si no hay dato exacto, dar… |
|---|---|---|---|---|---|
| llegan_a | ¿Qué trenes llegan a Atocha? | ✅ | estado_estacion (próxima = esa) | — | — |
| pasaron_por | ¿Qué tren acaba de salir de Ávila? | 🟡 | estado_estacion (`ya_pasaron`) | solo LD con recorrido | los que tienen esa estación como próxima |
| panel | Salidas de Chamartín de esta tarde | ❌ | — | no se ingiere el panel (`/board-renfe` de Radar, 40/min) | llegan_a + pasaron_por, dicho como "ahora" |
| estacion_servicios | ¿Es accesible la estación de Ávila? | ❌ | — | `accesibilidad` (0-2) en 1005 de 1507 estaciones, no se da | incidencias de la estación |
| estacion_ambigua | ¿Cómo está Cartagena? | ✅ | estado_estacion (candidatas con código) | — | — |

## La red en conjunto

| Tipo | Ejemplo | Hoy | Lo responde | Hueco | Si no hay dato exacto, dar… |
|---|---|---|---|---|---|
| mas_retraso | ¿Cuál es el tren con más retraso? | ✅ | trenes_con_retraso | — | — |
| nucleo_linea | ¿Cómo va la C5 de Madrid? | 🟡 | trenes_con_retraso(nucleo) | sin filtro de línea | el núcleo entero |
| problemas | ¿Hay problemas en la red? / ¿Cómo va todo? | ✅ | alertas + incidencias | — | — |
| incidencias_zona | ¿Hay obras en Ávila? | ✅ | incidencias / estado_estacion | — | — |
| historial | ¿Cómo ha ido hoy el 999? | ✅ | historial_tren | — | — |
| estadistica | ¿Cuántos trenes llegaron tarde ayer? | ❌ | — | los eventos están en `eventos_retraso`, sin herramienta de agregados | alertas de ese periodo |

## Documentos (RAG)

| Tipo | Ejemplo | Hoy | Lo responde | Hueco | Si no hay dato exacto, dar… |
|---|---|---|---|---|---|
| derechos_retraso | Mi AVE va 1 h tarde, ¿qué me devuelven? | ✅ | buscar_procedimientos (+ estado_tren si da el número) | — | las normas generales y preguntar el operador |
| equipaje_mascotas | ¿Puedo llevar el perro en Ouigo? | ✅ | buscar_procedimientos | — | — |
| cambios_anulacion | ¿Cómo cambio un billete de Iryo? | ✅ | buscar_procedimientos | — | — |
| normativa | ¿Qué dice el RCF de las señales? | ✅ | buscar_procedimientos | — | — |

## Fuera de tema (mensaje fijo, sin consultar)

Decidido por Álvaro (2026-12-11): solo lo que **no es de trenes**, **trenes de otros países** (SNCF, Sudán…) y
**preguntas personales imposibles de saber con nuestros datos**. Todo lo demás de la red española se intenta.

| Tipo | Ejemplo | Por qué fuera |
|---|---|---|
| no_ferroviario | ¿Quién ganó la liga? | no es de trenes |
| extranjero | ¿Cómo va el TGV París-Lyon? | otra red: no tenemos datos |
| personal_imposible | ¿Dónde está mi maleta? ¿Hay sitio en el vagón 5? ¿Cuánto cuesta mi billete? | nadie de nuestras fuentes lo sabe |
| personal_parcial (**no** es fuera) | ¿Llegaré a tiempo a mi enlace en Zaragoza? | se responde en parte: llegada estimada del tren a Zaragoza |

## Huecos baratos de cerrar (datos que ya se guardan)

1. **cancelado**: ruta `GET /cancelaciones` + que `estado_tren` diga si el código tiene una cancelación vigente.
2. **anden** y **detalle_tren**: añadir `anden_proximo`, `velocidad_kmh`, `material` y `accesible` a `estado_tren`.
3. **estacion_servicios**: `accesibilidad` en `estado_estacion`.
4. **tren_por_hora**: salida prevista del origen (recorrido, orden 1) en `trenes_entre`.

Los de horario (horario_futuro, panel) y estadística piden fuentes o herramientas nuevas: se deciden aparte.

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
| anden | ¿Por qué vía llega el 605? | 🟡 | estado_tren (`anden_proximo`) | solo ~50 % de los trenes lo traen | próxima estación y hora |
| detalle_tren | ¿Qué tren es, va rápido, es accesible? | 🟡 | estado_tren (`velocidad_kmh`, `material`, `accesible`) | velocidad ~40 %, material ~25 % | producto, operador, retraso |
| cancelado | ¿Está cancelado el 622? | 🟡 | estado_tren (`cancelacion_renfe`, `GET /cancelaciones`) | en LD la fecha de Renfe no es la del tren: si circula, "puede ser de otro día o parcial" | si circula ahora o no e incidencias |
| entre_ciudades | ¿Qué trenes van de Madrid a Barcelona? | 🟡 | trenes_entre | solo origen y destino final; solo los que circulan ahora | los que salen de A o llegan a B (estado_estacion) |
| ultimo_salido | ¿A qué hora salió el último tren de Zaragoza a Madrid? | 🟡 | trenes_entre (primero, `salida_estimada`; T4b 2026-12-18) | solo los que siguen circulando (los que ya llegaron no están: falta el panel); hora aproximada; solo LD con recorrido | el último que sigue en ruta, dicho como tal |
| tren_por_hora | El AVE de las 10 a Barcelona | 🟡 | trenes_entre (`salida_prevista`, LD) | solo los que ya circulan; sin horario de los que no han salido | trenes_entre con sus próximas paradas |
| horario_futuro | ¿Qué trenes hay mañana a Sevilla? | ❌ | — | no hay horario cargado (GTFS) | lo que circula ahora en ese trayecto, dicho como "ahora" |

## Estaciones

| Tipo | Ejemplo | Hoy | Lo responde | Hueco | Si no hay dato exacto, dar… |
|---|---|---|---|---|---|
| llegan_a | ¿Qué trenes llegan a Atocha? | ✅ | estado_estacion (próxima = esa) | — | — |
| pasaron_por | ¿Qué tren acaba de salir de Ávila? | 🟡 | estado_estacion (`ya_pasaron`) | solo LD con recorrido | los que tienen esa estación como próxima |
| panel | Salidas de Chamartín de esta tarde | ❌ | — | no se ingiere el panel (`/board-renfe` de Radar, 40/min) | llegan_a + pasaron_por, dicho como "ahora" |
| estacion_servicios | ¿Es accesible la estación de Ávila? | 🟡 | estado_estacion (`accesibilidad_radar`) | escala 0-2 que Radar no documenta: se da tal cual, sin traducir | incidencias de la estación (ascensores…) |
| estacion_ambigua | ¿Cómo está Cartagena? | ✅ | estado_estacion (candidatas con código) | — | — |

## La red en conjunto

| Tipo | Ejemplo | Hoy | Lo responde | Hueco | Si no hay dato exacto, dar… |
|---|---|---|---|---|---|
| mas_retraso | ¿Cuál es el tren con más retraso? | ✅ | trenes_con_retraso | — | — |
| nucleo_linea | ¿Cómo va la C5 de Madrid? | 🟡 | trenes_con_retraso(nucleo por nombre; la nota da cuántos circulan) | sin filtro de línea | el núcleo entero |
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

## Resultado de la primera tanda amplia (2026-12-11 12:30, 56 preguntas)

47 bien a mano; fallos agrupados por causa y arreglados el mismo día: hora estimada leída como del horario
(ahora `*_prevista` y `*_estimada`), núcleos por número (ahora por nombre, validados), códigos de estación en el
historial (ahora nombres) y los cuatro huecos baratos (andén/velocidad/material, cancelaciones, accesibilidad de
estación, salida prevista). Siguen abiertos: horario de lo que aún no circula (horario_futuro, panel), filtro de
línea y estadística agregada: piden fuentes o herramientas nuevas.

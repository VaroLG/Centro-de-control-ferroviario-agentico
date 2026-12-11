# Revisión anticipada de fallos del agente (2026-12-11)

Encargo de Álvaro (noche del 10 al 11): adelantarse a los fallos que encontraría en la siguiente tanda. Claude no
llega al LLM desde su VM, así que la revisión es **sin el modelo**: herramientas ejecutadas contra una copia de la
base real (`scripts/auditar_herramientas.py`, informe en `data/evaluacion/resultados/auditoria_*.md`) y lectura del
código. Nada de esto está arreglado todavía salvo que se diga: cada punto necesita una decisión de Álvaro.

Gravedad: **A** = respuesta falsa o bucle sin salida · **B** = respuesta inútil o confusa · **C** = mejora.

## 1 · Estaciones: nombres que escribe una persona

Medido con 67 nombres habituales (ciudades, nombres cortos, castellano) contra el catálogo (1.507 estaciones).

| # | Gravedad | Caso | Qué pasa hoy | Arreglo propuesto |
|---|---|---|---|---|
| E1 | A | "Cartagena", "Vallecas", "Santa Cruz", "La Hoya", "Torreblanca" | Dos estaciones con el MISMO nombre en el catálogo: `estado_estacion` devuelve candidatas y el agente pregunta "¿cuál?"; conteste lo que conteste, vuelve a ser ambiguo | Admitir el código en `estado_estacion` (`codigo` opcional) y que las candidatas lo lleven; o desempatar por `ciudad`/Cercanías · **Hecho** (2026-12-11: API `/estaciones` + `estado_estacion`) |
| E2 | B | "Atocha" (la más preguntada), "Madrid Atocha" | 2 candidatas (Cercanías y AV): el agente pregunta siempre | Tratar los complejos (Atocha, Málaga M. Zambrano + Cercanías…) como una estación: devolver los datos de las dos juntas · **Hecho** (2026-12-11: API `/estaciones` + `estado_estacion`) |
| E3 | A | "Puerta de Atocha" | No existe: en el catálogo es "Madrid Pta.Atocha - Almudena Grandes" | Alias de estaciones (glosario: "Puerta de Atocha", "Gerona", "Lérida", "Orense", "La Coruña", "Plaza de Cataluña") · **Hecho** (2026-12-11: API `/estaciones` + `estado_estacion`) |
| E4 | A | "Gerona", "Lérida", "Orense", "La Coruña", "Plaza de Cataluña" | "No hay ninguna estación que se llame…" | El mismo glosario de alias · **Hecho** (2026-12-11: API `/estaciones` + `estado_estacion`) |
| E5 | B | "Madrid" (18), "Barcelona" (10), "Oviedo" (12) | Candidatas por orden alfabético y como mucho 10: en "Madrid" no salen ni Atocha ni Chamartín | Ordenar candidatas por importancia (LD antes que Cercanías, o por nº de trenes) · **Hecho** (2026-12-11: API `/estaciones` + `estado_estacion`) |
| E6 | B | "Delicias" | Resuelve sin avisar a Delicias (Madrid, Cercanías); quien dice "Delicias" suele querer Zaragoza-Delicias | Con un nombre exacto y otras candidatas que lo contienen, avisar ("también: Zaragoza - Delicias") · **Hecho** (2026-12-11, decidido por Álvaro: se PREGUNTA siempre que otra la contenga como palabra entera; 119 estaciones, también Ávila o Granada) |

## 2 · Trenes y herramientas

| # | Gravedad | Caso | Qué pasa hoy | Arreglo propuesto |
|---|---|---|---|---|
| T1 | A | `trenes_con_retraso` filtrado (`segmento=cercanias`, `nucleo`) | La nota decía "el primero es el que más retraso lleva **de toda la red**" (error de Claude del 2026-12-10) | **Arreglado** (2026-12-11, con test): "…de los trenes de Cercanías", "…del núcleo 10" |
| T2 | B | Cercanías parados en su destino (última = próxima = destino) | Salen como en circulación con próxima estación = destino: "¿qué trenes llegan a Atocha?" incluye trenes que ya llegaron | Marcar `en_destino` (o nota "ya ha llegado a su destino") y sacarlos de "llegan a" · **Hecho** (2026-12-11, en el sondeo: `desaparicion.en_destino` → se cierra en esa vuelta con `llego_a_destino`, sin Trenalia; medido con `scripts/medir_en_destino.py`) |
| T3 | B | "¿A qué hora llega el 605 a Pamplona?" | `estado_tren` solo da la llegada a la PRÓXIMA parada; las siguientes no (decidido el 2026-12-10: solo pasadas) | `proximas`: las 3 siguientes paradas y el destino, con hora estimada (prevista + retraso) · **Hecho** (2026-12-11: `proximas_paradas` con la llegada estimada y `estacion` opcional → `parada_pedida`; solo LD, que tiene recorrido) |
| T4 | B | "¿Qué trenes van de Madrid a Barcelona?", "el AVE de las 10" | No hay herramienta que busque por origen/destino u hora: el agente improvisa con estado_estacion | Herramienta nueva `trenes_entre(origen, destino)` (filtro en /trenes) · **Hecho** (2026-12-11: solo origen y destino final; ciudad = todas sus estaciones; sin hora de salida: "el AVE de las 10" sigue sin respuesta) |
| T5 | B | Trenes sin última estación (solo Trenalia: 13946, 35828) | "¿Dónde está?" solo puede dar la próxima | Aceptable; la nota podría decirlo · **Hecho** (nota en estado_tren) |

## 3 · Lo que no cubre todavía `scripts/preguntar_agente.py`

- Conversaciones de varios turnos ("¿y el siguiente?", "¿y a qué hora llega?"): todas sus preguntas son de un turno.
- Las de documentos (normativa, condiciones de viaje) y las mixtas: las cubre la Tarea 10 con preguntas de
  `preguntas_rag.yaml`.
- Preguntas sobre estaciones con nombres de la tabla 1 (Atocha, Gerona…): se pueden añadir como tipo nuevo.

## 4 · Con tráfico de día (09:39, 542 trenes; `auditoria_2026-12-11_0939.md` y data/logs)

La revisión programada de las 09:31 no pudo hacerse (el ordenador dormía); se hizo a las 09:39 tras arrancar
`ccf-todo`. Lo nuevo respecto a la noche:

| # | Gravedad | Caso | Qué pasa hoy | Arreglo propuesto |
|---|---|---|---|---|
| T6 | B | 24 trenes en las DOS flotas de Radar (LD y Cercanías) con el mismo código, origen y destino: regionales de Rodalies (15003 França → Reus, 14437 Vinaròs → Castelló…) | `estado_tren` devuelve dos trenes; `trenes_con_retraso`, alertas y recuentos los duplican | En la consolidación, un mismo código + origen + destino en los dos segmentos = un tren (quedarse con el LD, que tiene /stops y recorrido) · **Hecho** (2026-12-11: `fusionar_segmentos`; basta código + origen, la copia de Cercanías a veces trae solo su tramo; la LD hereda núcleo y línea) |
| T7 | C | `estado_estacion` en estaciones grandes (Chamartín 7.000 caracteres, Sants 6.000, Atocha Cercanías 5.200) | ~2.000 tokens por estación: más latencia y más ruido para el modelo | Menos campos por tren en `trenes`/`ya_pasaron` (sin `operador`, `fuente`, `hora_del_dato` repetidos) · **Hecho** (2026-12-11: sin repetidos ni vacíos y 5 trenes por lista: Chamartín 6.400 → 2.500, Sants 7.000 → 3.400) |
| T8 | C | 93 trenes sin última estación (los que solo da Trenalia) | "¿Dónde está?" solo puede dar la próxima | Aceptable; la nota de `estado_tren` puede decirlo · **Hecho** (con T5) |
| T9 | B (a futuro) | Log: "Deserializing unregistered type ccf.agentes.modelos.Comprension from checkpoint. This will be blocked in a future version" | Hoy es un aviso; con una versión futura de LangGraph las conversaciones guardadas dejarían de cargarse | Registrar los tipos propios en el serializador del checkpointer (`allowed_msgpack_modules`) · **Hecho** (conversaciones.TIPOS_GUARDADOS; test que relee un turno completo) |

Sin novedad (bien): ninguna próxima estación fuera de su recorrido; 1 recorrido con horas incoherentes (15904) guardado
sin horas, como se diseñó; 5 trenes con fecha por defecto (sin horas en /stops). Los 51 avisos 429 de Radar son de
anoche (00:26-00:51, sondeo y tanda de preguntas a la vez); esta mañana, ninguno.

## 5 · Trabajo de la noche (Claude, sin tocar los archivos pendientes de commit)

- `scripts/auditar_herramientas.py` (+ test): esta auditoría, repetible en segundos y sin LLM. Primer informe:
  `data/evaluacion/resultados/auditoria_2026-12-11_0105.md` (de noche: 10 trenes).
- Tarea 10, pasos 1-3: `data/evaluacion/escenario_agente.yaml` (red pequeña con los casos que han fallado),
  `data/evaluacion/preguntas_agente.yaml` (32 preguntas, 8 categorías; **pendiente de validar por Álvaro**),
  `src/ccf/evaluacion_agente.py` (carga y puntuación), `scripts/evaluar_agente.py` (reanudable, resumen .md) y
  `tests/unit/test_agentes_evaluacion.py` (incluye que cada pregunta de datos se puede acertar con el escenario).
  Paso 4 (Álvaro): `uv run python scripts/evaluar_agente.py` con el modelo real; el resumen va al ADR 0012.
- Revisión con tráfico de día programada a las 09:31 (añadirá sus hallazgos aquí).

- T1 arreglado (nota de `trenes_con_retraso` con filtro), con test.

Commits (los tres de la tanda 1 ya los hizo Álvaro): `fix(agentes): la nota de trenes_con_retraso describe el filtro`,
`feat(agentes): evaluación del agente con escenario fijo (Tarea 10, pasos 1-3)` y
`feat: auditoría de herramientas sin LLM y revisión anticipada de fallos`.

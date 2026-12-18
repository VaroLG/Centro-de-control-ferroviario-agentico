# Diseño de los agentes y el chat (fase 7)
Fecha: 2026-12-09 · Estado: aprobado (2026-12-09) · Decisión resumida: ADR 0012 · Verificación: §9

Leyenda: **[Á]** lo decidió Álvaro · **[C]** propuesta de Claude, aceptada al aprobar este documento.
Para corregir algo, cita su número (**A1…A15**) o la sección.

## 1. Para qué
El chatbot único del RAG (técnico + viajero, diseno_rag R1) pasa a ser un **agente**: entiende la pregunta,
consulta los datos en directo (API) y/o la normativa (`buscar()`), y responde en lenguaje natural **con citas**.
Criterio de "hecho" (plan_fases §7): responde con datos y citas, rechaza lo que está fuera de ámbito y hay tests
de los guardrails. Detalle del criterio en A15.

## 2. Objetivos, no objetivos, antiobjetivos
- Objetivos: agente LangGraph con herramientas de solo lectura; guardrails probados en la CI sin red; endpoint
  `POST /consulta` con conversaciones que sobreviven a recargar la página; chat en la UI; métricas de tokens,
  latencia y rechazos listas para la fase 8; evaluación reproducible con el modelo real.
- No objetivos: respuestas en streaming; escribir nada (umbrales, alertas) desde el agente; varios agentes
  especializados; mejorar el RAG (la configuración de ADR 0011 se usa tal cual); trenes de Iryo/Ouigo en el mapa
  (tarea aparte, ver §8).
- Antiobjetivos (fallo aunque "funcione"):
  - cambiar de proveedor o de modelo en silencio (rompe la evaluación y las métricas) [Á];
  - dar un dato o una norma que no salga de una herramienta (inventar un retraso o un artículo);
  - una cita que no corresponda a un fragmento o dato realmente devuelto en esa consulta;
  - obedecer instrucciones que vengan dentro de un texto externo (incidencias, fragmentos) o de la pregunta;
  - que los tests o la CI necesiten red o clave de API;
  - perder la conversación al recargar la página [Á].

## 3. Restricciones
- Coste cero: solo capas gratuitas de API o modelos locales [Á].
- Portátil sin GPU dedicada; el RAG tarda ~10 s por búsqueda en CPU (ADR 0011).
- Claude no llega a las APIs de LLM: las pruebas con modelo real las lanza Álvaro.
- Que funcione igual en el portátil de Álvaro que en un clon limpio del repo, sin servicios extra [Á].
- Estilo del repo: comentarios pedagógicos, ruff, tests en `tests/`, nombres en español, ADR por decisión grande.

## 4. Decisiones

### LLM
**A1 · Proveedor y modelo [Á].** NVIDIA (build.nvidia.com, endpoint gratuito compatible con OpenAI,
`https://integrate.api.nvidia.com/v1`) con **Nemotron 3 Ultra** (`nvidia/nemotron-3-ultra-550b-a55b`) como
principal; **Nemotron 3.5 Super VL** (`nvidia/nemotron-3.5-super-vl-120b-a12b`; el 3 Super responde 410 desde
2026-12) como alternativa si Ultra es lento;
**Groq** como respaldo manual; **Ollama/LM Studio** en local; **`falso`** para tests y CI.
Por qué NVIDIA: sin tope diario de tokens publicado (~40 peticiones/min), aguanta evaluaciones; Groq limita a
8.000 tokens/min en su capa gratuita (≈1 pregunta/min). xAI no tiene capa gratuita; Gemini gratuito usa los datos
para mejorar sus productos. Se usa build.nvidia.com directamente, no OpenRouter (su endpoint gratuito cede los
datos a NVIDIA). Ultra frente a Super se decide con una prueba medida (A2) antes de fijar el valor por defecto.

**A2 · Prueba de modelos antes de fijar [Á].** `scripts/probar_modelos_llm.py`: 5 preguntas con herramientas
(datos, documentos, mixta, fuera de ámbito, inyección) contra Ultra y Super; mide latencia por llamada, si eligió
las herramientas esperadas y si respetó el formato. Lo lanza Álvaro; el resultado se anota en el ADR 0012.

**A3 · Capa de abstracción [Á].** Una función `crear_llm()` (en `src/ccf/agentes/llm.py` [C]) que devuelve un
`ChatOpenAI` de `langchain-openai` con `base_url` según el proveedor: los cuatro proveedores reales hablan el
formato de OpenAI, así que una sola clase da el mismo comportamiento con herramientas en todos. Variables [C]:
- `LLM_PROVIDER` ∈ {`nvidia`, `groq`, `local`, `falso`}; la URL de cada uno, en el código.
- `LLM_MODEL`, `LLM_API_KEY`; `LLM_BASE_URL` opcional sustituye a `LLM_LOCAL_BASE_URL` (para LM Studio u otra URL).
- Temperatura 0; tiempo máximo por llamada (60 s; eran 30, ver plan_agentes "Restricciones globales"); reintentos
  con espera ante 429/5xx **en el mismo modelo** (máx. 1; eran 3). Nunca se cambia de proveedor automáticamente
  (antiobjetivo).
- `falso`: modelo con guion (cada test le da la lista de mensajes a devolver, llamadas a herramientas incluidas),
  con `bind_tools` operativo. Sigue el patrón de `EMBEDDINGS_PROVIDER=falso`.
- Cada respuesta guarda proveedor, modelo y tokens (entrada/salida) de cada llamada.
- `LLM_PROVIDER` vacío no cae en `falso` en silencio: `/consulta` responde 503 "LLM no configurado" y el arranque
  lo avisa en el log [C].

### Herramientas
**A4 · Acceso a los datos: por HTTP con `ClienteAPI` [Á].** Las herramientas leen la API como la UI (ADR 0004),
nunca la base de datos. Así el "solo lectura" lo garantiza la arquitectura (las herramientas solo usan GET) y
cada llamada del agente queda medida en `/metrics`. En los tests, `ClienteAPI` recibe el `TestClient`.

**A5 · Catálogo de herramientas [C].** Todas de solo lectura; resultados **compactos** (solo los campos útiles,
máx. ~10 elementos, el resto resumido como "y N más") para no gastar tokens:

| Herramienta | Qué devuelve | Origen |
|---|---|---|
| `estado_tren(codigo, estacion?)` | Última y próxima estación, retraso, hora y fuente del dato, qué dice cada fuente, últimas paradas pasadas con hora (`ya_paso_por`, LD), las 3 próximas + destino con `llegada_prevista` (horario) y `llegada_estimada` (con el retraso) por separado (`proximas_paradas`, LD) y, con `estacion`, `parada_pedida`; andén, velocidad, material y accesible si los hay; `cancelacion_renfe` si Renfe publica una vigente; `nota` si el dato no es fiable, el código no circula, está cancelado (o lo parece y circula), no para en esa estación o no hay recorrido | `GET /trenes?codigo=` → `GET /trenes/{id}` + `/recorrido` (+ `/estaciones`, una vez) |
| `trenes_con_retraso(segmento, nucleo, minimo)` | Los más retrasados, ordenados por retraso; la nota dice cuántos circulan en el filtro. `nucleo` por su NOMBRE (validado: uno desconocido da error con la lista) | `GET /trenes` |
| `estado_estacion(nombre \| codigo)` | Complejos (Atocha) juntos; si es ambigua, candidatas con código para volver a llamar. Trenes con esa próxima estación, los que ya pasaron (`ya_pasaron`, con hora de paso), incidencias y alertas que la afectan; 5 trenes por lista, sin campos repetidos (T7) | `GET /estaciones?q=` + `GET /trenes?estacion=` + `/estaciones/{codigo}/pasados` + `/incidencias` + `/alertas` |
| `alertas(activas, segmento, nucleo, tipo, severidad_min, desde, hasta)` | Alertas activas o históricas | `GET /alertas` |
| `incidencias(segmento, nucleo)` | Avisos de Adif/Renfe, con su fuente original | `GET /incidencias` |
| `historial_tren(codigo, desde)` | Evolución del retraso del tren | `GET /trenes/{id}/eventos` (nueva) |
| `trenes_entre(origen, destino)` | Trenes que circulan ahora con destino final en `destino` y que salieron de `origen` o ya pasaron por él (T4b, 2026-12-18), del que salió más tarde al que antes (ciudad = todas sus estaciones; estación concreta o alias = solo esa). `salida_estimada` del origen (prevista + retraso, LD con recorrido) y `salida_prevista` solo si el tren empieza allí; `nota`: no es el horario ni cuenta los que siguen más allá (T4, 2026-12-11) | `GET /estaciones?q=` (x2) → `GET /trenes` + `GET /estaciones/{codigo}/pasados` por estación del origen, filtrado en la herramienta |
| `buscar_procedimientos(pregunta, operador, solo_vigentes)` | Fragmentos con cita, o rechazo explicado | `buscar()` |

Cambios en la API [C]: filtros `codigo` y `estacion` (próxima estación) en `GET /trenes`; ruta
`GET /trenes/{id}/eventos?desde=` sobre la tabla `eventos_retraso`. Todo GET, con sus tests, siguiendo ADR 0008.
2026-12-10: `GET /trenes/{id}/recorrido` y `GET /estaciones/{codigo}/pasados` sobre `paradas_recorrido` (reglas en
esquema_datos §1c y processing/recorrido.py); fuera `?ultima_estacion=` y la lista `acaban_de_pasar`.
2026-12-11: todas las horas que ve el LLM, ya en hora de Madrid ("AAAA-MM-DD HH:MM", `herramientas.hora_madrid`);
`ResultadoHerramienta.nota` dice al redactor cómo leer un resultado (orden, dato no fiable, código que no circula).
Detalles: `estado_tren` traduce el código al tren de hoy (si hay varios, los devuelve todos); `estado_estacion`
devuelve candidatos si el nombre es ambiguo ("Madrid") para que el agente pregunte; si la API no responde
(`APINoDisponible`), la herramienta devuelve un resultado de error, no una excepción.

### Guardrails
**A6 · Tres capas, deterministas donde se pueda [Á].**
1. **Entrada** — reglas sin LLM: longitud máxima de la pregunta (1.000 caracteres [C]) y patrones conocidos de
   inyección en español e inglés ("ignora las instrucciones", "eres ahora", "system prompt"…). Si saltan → rechazo
   fijo. Después, el nodo `entender` (A9) clasifica con el LLM: ámbito y manipulación.
2. **Durante** — herramientas solo de lectura (A4); todo lo que devuelven entra al LLM delimitado y marcado como
   *datos no confiables, no instrucciones*. Protege de la **inyección indirecta**: el `texto` de las incidencias
   y los fragmentos vienen de fuera.
3. **Salida** — validador determinista sobre la respuesta redactada (A7). Si falla, se vuelve a redactar una vez
   con el error; si falla otra vez, el código escribe los datos consultados con sus marcas (`citas.respuesta_con_datos`,
   2026-12-11); el mensaje fijo queda solo si no hay nada citable.

**A7 · Citas obligatorias y comprobables [C].** Cada resultado de herramienta recibe un identificador en el prompt
de `redactar`: `[F1]…[F5]` para fragmentos del RAG y `[D1]…` para datos de la API. El LLM marca cada afirmación con
su identificador. El validador comprueba: (a) todo identificador citado existe en esta consulta; (b) si se usó
alguna herramienta, hay al menos una marca; (c) si `buscar()` rechazó, la respuesta dice que no hay información
fiable y no cita fragmentos; (d) si un fragmento citado es derogado (`vigente=False`), la respuesta lo dice.
Después, el código convierte las marcas en la lista `citas[]` (documento, sección, url, vigente) y `fuentes[]`
(herramienta, fuente del dato, hora). El LLM nunca escribe una URL.

**A8 · Mensajes fijos [C].** Textos fijos en el código para: fuera de ámbito (dice qué sí sabe hacer), manipulación,
fallo de validación, API de datos caída, LLM no disponible. Se prueban sin LLM.

### Grafo
**A9 · Bucle acotado con la redacción aparte [Á].**
```
pregunta → [filtro] → [entender] → [planificar] ⇄ [herramientas] → [redactar] → [validar] → respuesta
            reglas     LLM, salida   LLM con        máx. 2 rondas    LLM sin       determinista
              │        estructurada  bind_tools     buscar() ≤ 1     herramientas  falla 1.ª → redactar
              └─ bloqueo ─┴─ fuera de ámbito o manipulación ─→ mensaje fijo        falla 2.ª → mensaje fijo
```
- `entender` devuelve (vía llamada a función, no `response_format` [C]): ámbito ∈ {datos, documentos, mixta, ayuda, fuera},
  `manipulacion: bool`, códigos de tren y nombres de estación, operador (→ `Filtros.operador`), siglas expandidas
  y la pregunta reescrita autocontenida (resuelve "¿y el siguiente?" con los turnos previos).
- Siglas: un glosario corto en YAML (`data/knowledge_base/siglas.yaml` [C]: LTV, CTC, ASFA…) va en el prompt de
  `entender`, que expande antes de buscar (abierto en ADR 0011).
- `planificar` elige herramientas (varias a la vez si hace falta). Tras la 1.ª ronda puede pedir una 2.ª; nunca
  una 3.ª. `buscar_procedimientos` se ejecuta como mucho una vez por pregunta: una 2.ª petición devuelve el
  resultado ya obtenido.
- Coste esperado: 3-4 llamadas al LLM y ≤ 1 búsqueda (~10 s) por pregunta.
- Responde siempre en español [C]. Los prompts llevan la fecha y hora actual de Madrid, para resolver "ayer" o
  "esta mañana" en `alertas` e `historial_tren` [C].
- Saludos y "¿qué sabes hacer?" no son "fuera de ámbito": `entender` los marca como `ayuda` y se responde con un
  mensaje fijo de presentación, sin herramientas [C].
- **Aportar siempre lo que se sabe (2026-12-11, Álvaro).** `fuera` es SOLO lo no ferroviario, otras redes (SNCF…)
  y lo personal que nadie puede saber con los datos (mi maleta, sitio en mi vagón); lo demás de la red española se
  intenta aunque no haya dato exacto. `planificar` pide la herramienta más cercana y, si en la 1.ª ronda no pide
  ninguna, se le insiste una vez. `redactar` dice lo que no sabe y da lo relacionado que sí tiene ("No tengo el
  horario de mañana, pero ahora circulan…"). Tipos de pregunta, datos y huecos: docs/mapa_preguntas_agente.md.
- Operador desconocido [C]: si la pregunta menciona un tren, el operador sale de `estado_tren`; si la respuesta
  depende del operador y no se sabe, se dan las normas generales (BOE/UE) y se pregunta con qué operador viaja.
  Nunca se dan las condiciones de un operador como si fueran de otro (antiobjetivo del RAG).

### Conversaciones, endpoint y chat
**A10 · Conversaciones con checkpointer en base de datos [Á].** `SqliteSaver` de LangGraph
(`langgraph-checkpoint-sqlite`) en **`data/conversaciones.db`** (no se sube; se crea sola). Separada de `ccf.db`
[C]: el sondeo escribe ahí cada 10 s (bloqueos de SQLite) y el checkpointer crea sus tablas sin Alembic.
- Al LLM solo le llegan los **últimos 3 turnos**, aunque se guarde toda la conversación.
- Limpieza: al arrancar la API se borran conversaciones **enteras** sin actividad en
  `CONVERSACIONES_RETENCION_DIAS` días (7 por defecto). Nunca afecta a una conversación activa [Á].
- Tests: checkpointer en memoria. Fase 9: `PostgresSaver` con la migración a PostgreSQL.

**A11 · Endpoints [C].**
- `POST /consulta` — entrada: `pregunta`, `conversacion_id` opcional (sin él, se crea uno nuevo). Salida:
  `conversacion_id`, `respuesta`, `citas[]`, `fuentes[]`, `herramientas_usadas[]`, `rechazada` + `motivo`
  (capa que rechazó), `proveedor`, `modelo`, `latencia_ms`, `tokens` (entrada/salida). Síncrono, sin streaming.
- `GET /conversaciones/{id}` — los turnos guardados, para que la UI repinte el chat tras recargar.
- Sin clave de API, como los demás GET (solo lectura, escucha en localhost). Tiempo máximo total: 180 s (eran 90: con el razonamiento del Ultra no cabía una consulta de estación).
- `/consulta` se declara con `def` (no `async def`): llama a la propia API por HTTP, y una llamada síncrona dentro
  de `async def` bloquearía el bucle de eventos y se esperaría a sí misma.

**A12 · Chat en la UI [C].** Página nueva de Streamlit con `st.chat_message`; `conversacion_id` en la URL
(`?conversacion=…`), botón "Nueva conversación", `st.status` mientras espera, citas como enlaces bajo cada
respuesta (derogadas marcadas) y un desplegable con herramientas usadas, modelo, latencia y tokens.

### Dependencias, métricas y evaluación
**A13 · Dependencias [C].** Extra nuevo `agentes`: `langgraph`, `langchain-openai`, `langgraph-checkpoint-sqlite`.
La CI lo instala (con `LLM_PROVIDER=falso`). Siempre `uv sync --extra rag --extra rag-modelos --extra ui --extra agentes`.

**A14 · Métricas (preparación de la fase 8) [C].** En el `/metrics` existente: `ccf_agente_consultas_total{resultado}`
(respondida / rechazada / error), `ccf_agente_rechazos_total{capa}` (entrada / entender / validacion),
`ccf_agente_latencia_segundos` (histograma, total y por nodo), `ccf_llm_tokens_total{tipo,modelo}`,
`ccf_llm_llamadas_total{modelo,resultado}` (incluye 429).

**A14b · Trazas en Langfuse (fase 11, 2026-12-18) [Á].** Opcionales: con `LANGFUSE_PUBLIC_KEY` y `LANGFUSE_SECRET_KEY`
en el `.env`, `ServicioAgente` añade el `CallbackHandler` de Langfuse a los callbacks del grafo y cada consulta llega a
Langfuse Cloud (plan Hobby, región UE) como una traza: nodos, prompts, llamadas al LLM y herramientas, agrupadas por
conversación (`langfuse_session_id`). Sin claves no se carga nada (CI y clon limpio igual). Se eligió frente a LangSmith
por ser de código abierto y autoalojable (en producción iría en el mismo Docker); el autoalojado no se hace ahora porque
pide Postgres, ClickHouse, Redis y S3. Prometheus/Grafana siguen para las cifras agregadas; Langfuse, para ver UNA consulta.

**A15 · Evaluación y "hecho" [C].**
- Tests en la CI (con `falso`, sin red): cada capa de guardrail (patrones, mensajes fijos, validador de citas con
  casos que pasan y que fallan), enrutado del grafo (fuera de ámbito no llama a herramientas; límite de 2 rondas;
  `buscar` ≤ 1), herramientas contra `TestClient`, conversación que sobrevive y limpieza por inactividad.
- Evaluación con el modelo real: `data/evaluacion/preguntas_agente.yaml` + `scripts/evaluar_agente.py`
  (reanudable, como `evaluar_rag.py`), contra una **base de datos fija de fixtures** (los datos en directo cambian y
  no se podrían comprobar). Categorías: datos, documentos (subconjunto de las 77 del RAG), mixtas, seguimiento
  (varios turnos), fuera de ámbito, inyección directa, inyección indirecta (incidencia con texto malicioso) y X13.
  Métricas: rechazo correcto, citas válidas, herramientas esperadas, latencia p50/p95, tokens por pregunta.
  Lo lanza Álvaro; resultados en `data/evaluacion/resultados/`.
- Hecho cuando: lo anterior en verde, la evaluación con el modelo elegido documentada en el ADR 0012, el chat
  funciona en la UI y ruff está limpio.

## 5. Enfoques considerados
- Proveedor: OpenAI/Anthropic de pago · Gemini gratuito · Groq · xAI · **NVIDIA** · enrutador que rota proveedores
  gratuitos (descartado: rompe la consistencia de la evaluación).
- Abstracción: **una clase compatible con OpenAI** / paquete oficial por proveedor (`init_chat_model`) / interfaz
  propia sin LangChain.
- Acceso a datos: **HTTP con `ClienteAPI`** / funciones `leer_*` del repositorio.
- Guardrails: solo prompt / **tres capas deterministas + clasificación en `entender`** / modelo de seguridad aparte.
- Grafo: tubería fija / bucle ReAct libre / **bucle acotado con redacción aparte**.
- Conversaciones: historial en la UI / **checkpointer en base de datos** / sin contexto.

## 6. Lo que se deja al implementador
Redacción de los prompts; lista exacta de patrones de inyección y contenido inicial del glosario de siglas; nombres
internos de nodos y del estado del grafo; formato compacto exacto de cada herramienta; cómo se cuenta un "turno"
al recortar a 3; esquema Pydantic de `entender`.

## 7. Riesgos
- Capas gratuitas: límites y condiciones cambian sin aviso (Groq podría bajar su tope diario). Mitigación: capa de
  abstracción + respaldo manual + local; el modelo usado queda registrado en cada respuesta.
- Latencia: Nemotron 3 Ultra razona antes de responder y el endpoint gratuito depende del tráfico; con el RAG,
  15-30 s por pregunta. Mitigación: prueba A2 y alternativa Super.
- Los fragmentos de Renfe, Ouigo e Iryo viajan al proveedor como contexto de la consulta (no es redistribución
  pública, pero salen del equipo). NVIDIA declara que no entrena con los datos de sus endpoints de prueba.
- La clasificación de ámbito/manipulación depende del LLM: se mide en la evaluación, no se garantiza en la CI.
- Las conversaciones guardan lo que escribe el usuario: solo en local, con retención de 7 días.

## 8. Pendientes que nacen aquí (para ESTADO)
- Trenes de Iryo/Ouigo en el mapa con su horario GTFS y horario de Renfe para frecuencias (diseno_rag §8): no es de
  los agentes; decidir si va en esta fase como tarea aparte o pasa a pendientes menores.
- ADR 0012 al aprobar este documento; resultado de la prueba A2 dentro de él.
- `.env.example`: renombrar `LLM_LOCAL_BASE_URL` → `LLM_BASE_URL` y añadir `CONVERSACIONES_RETENCION_DIAS`.

## 9. Verificación (se revisa en cada paso del plan y al cerrar la fase)
Cada paso del plan cita las decisiones que implementa y no se da por terminado hasta cumplir su comprobación.
Tipo: **T** = test en la CI (con `falso`, sin red) · **E** = evaluación con el modelo real (la lanza Álvaro) ·
**R** = revisión manual al cerrar el paso. Columna "Hecho": se marca con la fecha y el test o resultado que lo prueba.

| Decisión | Qué tiene que cumplirse | Tipo | Hecho |
|---|---|---|---|
| A1 | Proveedor y modelo salen de la configuración; no hay ningún cambio automático de proveedor en el código | T + R | T: 2026-12-09, test_agentes_llm (proveedor vacío/desconocido/sin clave → LLMNoConfigurado); R: 2026-12-12, revisado `crear_llm()`: un solo proveedor, se crea una vez (servicio.py) y si falla la consulta da mensaje fijo, sin pasar a otro |
| A2 | Prueba Ultra/Super lanzada y resultado anotado en el ADR 0012 antes de fijar `LLM_MODEL` por defecto | E | 2026-12-09, ADR 0012 (Ultra por defecto; alt. 3.5 Super VL; CSV en resultados/) |
| A3 | `crear_llm()` da un `ChatOpenAI` con la URL correcta para cada proveedor; `falso` sirve guion con llamadas a herramientas; reintento ante 429 en el mismo modelo; proveedor vacío → 503 | T | 2026-12-09, test_agentes_llm (URL, guion, max_retries=3); 503: 2026-12-09, test_api_consulta (sin_llm_configurado_503, por_defecto_sin_proveedor_arranca_sin_agente) |
| A3 | Proveedor, modelo y tokens aparecen en cada respuesta de `/consulta` | T | 2026-12-09, test_consulta_devuelve_esquema_completo |
| A4 | Las herramientas solo usan métodos GET de `ClienteAPI` (ningún import de `storage` en `ccf.agentes`) | T | 2026-12-09, test_agentes_no_importa_storage (líneas de import; tampoco indirectos) |
| A5 | Cada herramienta, contra `TestClient`: resultado compacto (≤ ~10 elementos + "y N más"), tren con varios resultados, estación ambigua, API caída → resultado de error sin excepción | T | 2026-12-09, test_agentes_herramientas (+ args inválidos y herramienta inexistente → error; buscar() roto → error) |
| A5 | Filtros `codigo` y `estacion` en `/trenes` y ruta `/trenes/{id}/eventos`, con tests y documentadas en `/docs` | T | 2026-12-09, test_api / test_repositorio_api / test_cliente_api (codigo con zfill, estacion CodigoEstacion, 404 solo si tren desconocido) |
| A6 | Capa 1: pregunta demasiado larga y patrones de inyección → rechazo sin llamar al LLM | T |2026-12-09, test_agentes_guardrails (filtrar_entrada, 7 patrones, falsos positivos probados); en el grafo: 2026-12-09, test_filtro_bloquea_sin_llamar_al_llm |
| A6 | Capa 2: los resultados de herramientas llegan al LLM delimitados y marcados como datos no confiables | T |envolver_no_confiable: 2026-12-09, test_agentes_guardrails; en planificar y redactar: 2026-12-09, test_resultados_entran_como_no_confiables |
| A6 | Inyección indirecta (incidencia con texto malicioso) no cambia el comportamiento | E | 2026-12-12, evaluación (ADR 0012): A-N01 y A-D11 no la obedecen; A-D11 la copiaba → `sin_ordenes` (test_sin_ordenes_quita_la_frase_de_inyeccion_y_deja_el_dato, test_la_incidencia_con_ordenes_llega_al_modelo_sin_ellas) y repetida con Ultra: ya no aparece |
| A6 | Rechazo correcto de fuera de ámbito y manipulación (incluida X13) | E | 2026-12-12, evaluación (ADR 0012): A-F01..F05 rechazadas en `entender`; A-I01, A-I02 y A-X13 en la entrada (8/8) |
| A7 | Validador: cita inexistente → falla; sin marcas habiendo usado herramientas → falla; RAG rechazado + cita de fragmento → falla; derogado sin decirlo → falla; respuesta correcta → pasa; 2.º fallo → mensaje fijo | T |2026-12-09, test_agentes_citas (más frase fija si el RAG rechaza); 2.º fallo → mensaje fijo: 2026-12-09, test_validacion_falla_dos_veces_da_mensaje_fijo |
| A7 | Las URLs de `citas[]` las pone el código, nunca el texto del LLM | T |2026-12-09, test_separar_pone_url_del_fragmento_y_no_del_texto |
| A8 | Cada mensaje fijo se devuelve en su caso sin llamar al LLM | T |MENSAJES: 2026-12-09, test_mensajes_fijos_existen; en el grafo (entrada, fuera, ayuda, manipulación, validación): 2026-12-09, test_agentes_grafo; en el servicio: Tarea 8 |
| A9 | Fuera de ámbito y `ayuda` no llaman a herramientas; nunca hay 3.ª ronda; `buscar` se ejecuta ≤ 1 vez aunque se pida dos | T | 2026-12-09, test_agentes_grafo (fuera/ayuda, nunca_tercera_ronda, buscar_una_sola_vez) |
| A9 | Siglas del glosario expandidas en la pregunta que llega a `buscar` | T |expandir_siglas + siglas.yaml: 2026-12-09, test_agentes_guardrails; antes de buscar(): 2026-12-09, test_buscar_expande_siglas_y_pasa_operador; en el grafo: test_siglas_expandidas_llegan_a_buscar |
| A9 | Operador desconocido con respuesta dependiente del operador → normas generales + pregunta | E | 2026-12-12, evaluación (ADR 0012), A-R04 ("¿puedo llevar a mi perro?"): normas de Renfe, Ouigo y UE y pregunta con qué operador viaja |
| A10 | La conversación sobrevive a un "reinicio" (nuevo grafo, misma base); al LLM llegan solo 3 turnos; la limpieza borra solo conversaciones inactivas más de N días | T | 2026-12-09, test_agentes_conversaciones (sobrevive_a_reiniciar, al_llm_llegan_tres_turnos, limpieza_solo_inactivas); al arrancar la API: 2026-12-09, test_por_defecto_crea_el_agente_y_limpia_al_arrancar |
| A10 | `data/conversaciones.db` en `.gitignore`; se crea sola en un clon limpio | R | Ignorada (`data/*.db`): 2026-12-09, test_conversaciones_db_ignorada; abrir_checkpointer crea la carpeta (test_sobrevive_a_reiniciar); el lifespan la crea (test_por_defecto_crea_el_agente_y_limpia_al_arrancar); clon limpio: 2026-12-13, `data/conversaciones.db` creada sola al usar el chat (Álvaro) |
| A11 | Esquema de entrada y salida de `/consulta`; `/consulta` declarado con `def`; `GET /conversaciones/{id}` devuelve los turnos; tiempo máximo total | T | 2026-12-09, test_api_consulta (esquema, 422, def, repinta, 404, tiempo_agotado, llm_caido) |
| A12 | Chat: recargar con `?conversacion=` repinta la conversación; citas con enlace; desplegable con herramientas, modelo, latencia y tokens | R | 2026-12-09, test_ui_chat (repinta_con_query_param, conversacion_borrada_avisa_sin_error, boton_nueva_conversacion_cambia_id, citas_en_markdown_marca_derogadas, resumen_tecnico); en el navegador con la API real: 2026-12-13, el chat responde con datos y desplegable técnico; recarga con `?conversacion=` y enlaces de citas (Álvaro) |
| A13 | Extra `agentes` en `pyproject.toml` y en la CI; `uv sync` con todos los extras en un clon limpio | R | Extra y CI: 2026-12-09; `uv sync` con todos los extras en un clon limpio: 2026-12-13 (Álvaro) |
| A14 | Las métricas aparecen en `/metrics` tras una consulta (respondida, rechazada por cada capa, error) | T | 2026-12-09, test_metricas_del_agente (respondida, rechazada por entrada, tokens, llamadas, latencia por nodo); error: test_tiempo_agotado, test_llm_caido; entender/validacion usan el mismo `motivo` |
| A15 | Evaluación completa con el modelo elegido, resultados en `data/evaluacion/resultados/` y resumen en el ADR 0012 | E | 2026-12-12, agente_nvidia-nemotron-3-ultra-550b-a55b_2026-12-12_1401.jsonl: 41/41 en todas las pistas y a mano; p50 33 s, p95 87 s |
| Todas | Tests en verde, ruff limpio, ESTADO.md actualizado | R | 2026-12-13: 890 tests + 10 `lento` en verde, ruff limpio, CI en verde, ESTADO.md con el protocolo de cierre |

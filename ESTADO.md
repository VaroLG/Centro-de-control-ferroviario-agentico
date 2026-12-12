# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-12 (fase 7 en curso: Tarea 10 hecha; falta la Tarea 11, cierre)

## Cómo trabajamos
- Una conversación por fase; al cerrarla, Claude da el mensaje de arranque (plantilla en docs/plan_fases.md).
- Preguntar antes de cada decisión de diseño; código con comentarios pedagógicos; análisis de datos en notebook reproducible.
- Commits cortos, sin Co-Authored-By, los hace Álvaro (desde la VM git deja .lock: no hay permiso de borrado).
- El documento explicativo de la entrega lo redacta Álvaro, no la IA.

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA): centro de control ferroviario con IA agéntica
(datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización).

## Objetivo actual
Fases 0-6 ✅. Fase 7 🔄: diseño de agentes aprobado (docs/diseno_agentes.md, ADR 0012); plan listo (docs/plan_agentes.md).
Paréntesis cerrado: auditoría ponytail 2026-12-09 subsanada (8 de 8 puntos, un commit por punto).

## Decisiones (una línea; el detalle está en el ADR o documento citado)
- 2026-12-01 · Python, src layout, paquete `ccf`; detección determinista separada de agentes (solo lectura) · ADR 0001-0004
- 2026-12-02 · Sondeo 10 s, SQLite → PostgreSQL en fase 9, fuentes por dato, esquema en español · ADR 0005-0007, esquema_datos
- 2026-12-03 · Alertas (7 tipos, umbrales por segmento) · esquema_datos §6, notebook 03
- 2026-12-03 · API FastAPI, PUT umbrales con X-API-Key, /metrics · ADR 0008 · UI Streamlit (extra `ui`) · ADR 0009, diseno_ui
- 2026-12-04 · RAG: un chatbot técnico + viajero, 7 documentos, troceado por estructura (1.500/200), Qdrant embebido
  (una colección por modelo denso, ficha data/vectorstore/indice.json), búsqueda → 5 trozos con cita o rechazo,
  filtros operador/vigencia, 77 preguntas de evaluación · ADR 0010, diseno_rag (R1-R13)
- 2026-12-04 · Embeddings tras interfaz (EMBEDDINGS_PROVIDER local|api|falso), extras `rag` (CI) y `rag-modelos`
  (portátil); modelos locales siempre en float32; BM25 propio y disperso bge-m3 disponibles (LEXICO_TIPO) · docstrings src/ccf/rag/
- 2026-12-08 · Configuración: bge-m3 solo denso + gte-multilingual-reranker-base (20 candidatos) + umbral 0,5.
  Recall@5 0,94 (0,91 con rechazo), rechazo correcto 91 %, ~10 s/pregunta en CPU; línea base BM25 0,55 · ADR 0011, notebook 06
- 2026-12-08 · Experimentos: scripts/evaluar_rag.py por bloques (B1-B6) reanudable, resultados en data/evaluacion/resultados/
- 2026-12-09 · Agentes: NVIDIA Nemotron 3 Ultra (alt. Super; Groq respaldo manual; nunca cambio silencioso), ChatOpenAI
  con base_url, herramientas por HTTP (ClienteAPI), guardrails en 3 capas, grafo acotado (2 rondas, buscar ≤ 1),
  conversaciones en SqliteSaver (data/conversaciones.db, 3 turnos, 7 días) · ADR 0012, diseno_agentes A1-A15
- 2026-12-09 · Índice limpio: solo la colección ccf_bge-m3 (1.445 trozos); fuera e5, Qwen3 y los índices t1000/t2500
  (repetir B2/B3/B5 obliga a reindexar)
- 2026-12-09 · Chat (Tarea 9): st.navigation (panel + chat), id de conversación lo crea la UI y va en ?conversacion=,
  se carga solo si cambia el de la URL, turnos en session_state · plan_agentes Tarea 9
- 2026-12-09 · Tras probar el chat: búsqueda de estaciones por palabras sin signos ni orden; una consulta a la vez por
  conversación; razonamiento del Ultra ACTIVADO (decisión de Álvaro) → 180 s por consulta (UI 190 s), 60 s y
  1 reintento por llamada; Super VL descartado como alternativa (no rellena Comprension); respaldo sigue manual (ADR 0012)
- 2026-12-09 · estado_estacion: `acaban_de_pasar` (sustituido el 2026-12-10 por `ya_pasaron`), sin los del andén;
  `hora` → `hora_del_dato` en los trenes de las herramientas
- 2026-12-09 · Auditoría ponytail: LD sin /stops → día en Madrid tras 3 vueltas (log `fecha_por_defecto`); endpoint
  fallido se reintenta a min(ritmo, 60 s); /stops sin caché ETag; buscar() exige índice completo (7 docs, 1500/200;
  si no, IndiceIncompatible) y crea el buscador con lock; una sola `copiar_validado` (processing/modelos.py)
- 2026-12-09 · Recorrido LD: tabla `paradas_recorrido` (migración 5) con el /stops que ya se pedía para la fecha;
  solo horas previstas (el retraso de /stops es una foto); CASCADE con trenes; parada inválida → tren sin
  recorrido (log `recorrido_descartado`); hora de paso ≈ salida prevista + retraso vivo · esquema_datos §1c
- 2026-12-10 · /stops cambió de formato: origen sin llegada, destino sin salida, algunos sin ninguna hora → se
  rechazaba para TODOS los LD (causa de los "/stops rechazados"). Horas opcionales (migración 6), fecha = primera
  salida prevista (sin ninguna: fallo → fecha por defecto). Hora real observada en /stops: sin guardar, se decide
  en la tarea siguiente · fixtures radar_paradas_tren_2026-12-10 / _origen_sin_horas, no_repetir
- 2026-12-10 · Recorrido en la API y el agente: pasada = antes de la próxima estación (sin próxima: todas); hora de
  paso ≈ prevista + retraso ACTUAL (sin pedir /stops al consultar); sin recorrido, última estación y sin hora.
  GET /trenes/{id}/recorrido y /estaciones/{codigo}/pasados; estado_tren `ya_paso_por` (últimas 10) y
  estado_estacion `ya_pasaron` (sustituye a `acaban_de_pasar`; fuera ?ultima_estacion=) · processing/recorrido.py
- 2026-12-10 · `uv run ccf-todo`: sondeo + API + UI en una terminal (python -m de cada uno, logs mezclados);
  Ctrl+C para todo; si cae uno, para los demás y sale con su código · src/ccf/todo.py, README
- 2026-12-10 · `ResultadoHerramienta.nota` (redactar no ve las descripciones de las herramientas): trenes_con_retraso
  avisa de que van de mayor a menor y de que los no mostrados llevan menos · no_repetir (Agentes)
- 2026-12-10 · Cercanías congelados: mismas coordenadas ≥ 20 min y retraso subiendo ≥ 0,8 min/min → obsoleto (sin
  alertas); solo Cercanías (un LD parado es avería real); quietud en memoria del sondeo; sin respaldo de Trenalia
  (mismo retraso inflado: reabría la alerta del 15255); trenes_con_retraso deja fuera los obsoletos y lo dice en la
  nota · notebook 07, normalizacion.congelado_por_posicion
- 2026-12-11 · Un solo sondeo: ocupa el puerto 47811 de 127.0.0.1; un segundo no arranca (dos sondeos dieron 429 y
  se pisaban) · bucle.reservar_sondeo. `ccf-todo` copia la salida de los tres a data/logs/ccf-AAAA-MM-DD.log (JSON
  {"proceso","linea"}, fuera de git) · todo.py
- 2026-12-11 · Revisión continua de fallos del agente: scripts/preguntar_agente.py (Álvaro lo lanza con ccf-todo en
  marcha; la VM no llega al LLM): 20 preguntas autogeneradas con datos reales y la respuesta correcta apuntada al
  momento → data/evaluacion/resultados/en_vivo_*.jsonl. Claude revisa JSONL + data/conversaciones.db + data/logs
  (copias) → por fallo: test que falla, arreglo, no_repetir, commit; cada fallo pasa luego a preguntas_agente.yaml (T10)
- 2026-12-11 · Tanda 1 (en_vivo_2026-12-11_0031, 14/20 bien): recorrido con horas incoherentes → sin horas; estado_tren
  con `nota` (dato no fiable / no circula), `ultima_estacion` y sin lat/lon; horas al LLM en hora de Madrid
- 2026-12-11 (noche, Claude solo) · Revisión anticipada SIN LLM: scripts/auditar_herramientas.py (herramientas contra
  una copia de la base; informe en resultados/auditoria_*.md) → docs/revision_agente_2026-12-11.md (E1-E6 estaciones,
  T1-T5 trenes; solo T1 arreglado, el resto espera decisión). Tarea 10 pasos 1-3: escenario fijo + 32 preguntas
  (pendientes de validar) + evaluar_agente.py; `espera` admite contiene_alguno/no_contiene
- 2026-12-11 · Estaciones (E1-E5): alias en data/estaciones_alias.json (JSON: PyYAML es del extra rag) aplicados en
  GET /estaciones?q=, con `complejo` (alias de varias: Atocha, María Zambrano) y orden por nivel_servicio;
  estado_estacion admite `codigo` (nombres repetidos) y junta los complejos · api/alias_estaciones.py

## Estado
- 889 tests rápidos (+1 que necesita torch: extra `rag-modelos`) + 10 `lento` en verde (2026-12-11), ruff limpio, 6 migraciones, CI con extra `rag` y `-m "not lento"`.
  Tests que necesiten Streamlit: `pytest.importorskip("streamlit")` (la CI no instala `ui`).
- Panel y API probados con datos reales (2026-12-03/04). Corpus RAG en data/knowledge_base/; Renfe/Ouigo/Iryo solo en local.
- Pendientes menores: núcleo "45" sin traducir; núcleo con dos nombres
  ("Madrid"/"madrid") → unificar en la normalización; menores de la UI en diseno_ui §7b; corredor RFIG si hace falta.
- Abierto para la fase 7 (ADR 0011): ~10 s por búsqueda en CPU; siglas (T04, LTV) sin relación con su forma larga
  (el agente puede expandirlas); X13 (manipulación) saca 0,478, cerca del umbral (el agente debe defenderse solo);
  umbral apoyado en 11 preguntas de fuera. Trenes de Iryo/Ouigo en el mapa con horario GTFS (¿NAP?) y Renfe (frecuencias).

## Próximo paso concreto
Fase 7: ejecutar docs/plan_agentes.md (cada tarea cierra filas de diseno_agentes §9). Tareas 1-9 ✅ (detalle en el
plan y en git log). Recorrido LD guardado (migraciones 5 y 6): Álvaro debe hacer `uv run alembic upgrade head`
y comprobar con el sondeo que se llena paradas_recorrido (los trenes ya guardados no tendrán recorrido: su /stops
no se repite; para verlo con todos a la vez, sondear un minuto contra una base de prueba aparte).
Recorrido ya usado por el agente (ya_paso_por, ya_pasaron); falta probarlo en el chat con datos reales.
Mejora posible si la hora aproximada falla mucho: /stops trae la hora REAL observada (`actualDeparture`).
SIGUIENTE (bucle de revisión): tanda 2 con los arreglos de la 1 (reiniciar ccf-todo: la API carga el código al
arrancar; esperar 20 min y `uv run python scripts/preguntar_agente.py`); Claude revisa el JSONL nuevo, los logs y
conversaciones.db. Mejora anotada: confirmar con trip_updates de Renfe que un congelado no es una avería real.
T6 hecho (2026-12-11): un tren en las dos flotas de Radar (mismo código y origen) se guarda una vez, como LD con
núcleo y línea (que conserva si en una vuelta falla la flota de Cercanías); la copia ya guardada se borra sin evento.
T2 hecho (2026-12-11): un Cercanías que Radar da parado en su destino se cierra en esa vuelta (llego_a_destino,
sin Trenalia). Comprobado en vivo (10:34): ningún Cercanías parado en su destino.
429 de Radar arreglados (2026-12-11): /fleet tiene cuota de 10/min; las dos flotas van en una petición
`/fleet?type=all` (6/min). Comprobado en vivo (11:13): 20 vueltas sin 429, los dos segmentos llegan.
Emparejar Radar–Trenalia por código + origen, sin exigir destino (2026-12-11, decidido por Álvaro): Radar puede dar
solo el tramo de Cercanías de un regional (15856 R2N) · scripts/medir_emparejamiento.py, docs/esquema_datos.md.
Parpadeo desaparece/aparece arreglado (2026-12-11): era el cierre inmediato por destino de la regla D (la fuente
omite un tren una respuesta y lo vuelve a dar: 696 de 5951 cierres volvieron). Ahora 5 min para todos (Álvaro) ·
scripts/medir_parpadeo.py. Los que llegan de verdad tardan 5 min en cerrarse (salvo Cercanías parados: T2).
T3 hecho (2026-12-11): estado_tren da `proximas_paradas` (3 + destino, llegada prevista + retraso actual) y, con
`estacion`, `parada_pedida`; Cercanías sin recorrido: lo dice la nota. Probado en el chat (00605): sin recorrido,
lo dijo bien. Causa: 32 de 115 LD sin recorrido (/stops solo se pedía para la fecha); arreglado: se vuelve a pedir
hasta 3 vueltas, también tras reiniciar. 5 LD con /stops fallido 3 veces sin 429 (10:07-10:41): causa sin mirar.
T4 hecho (2026-12-11): herramienta `trenes_entre(origen, destino)` (8.ª): circulando ahora, origen y destino final,
ciudad = todas sus estaciones. "el AVE de las 10" (hora de salida) sigue sin respuesta. En el chat, "¿qué trenes van
de Madrid a Barcelona?" salió como fuera de tema (entender): el ámbito datos y el mensaje de ayuda ya lo incluyen;
pregunta A-D13 en preguntas_agente.yaml (33). Falta volver a probarlo en el chat.
Revisión de fondo (2026-12-11, Álvaro: "dejar de corregir uno a uno"): docs/mapa_preguntas_agente.md (tipos de
pregunta → dato → hueco → qué dar si no hay dato exacto). El agente aporta siempre lo que sabe: `fuera` solo lo no
ferroviario, otras redes y lo personal imposible; planificar insiste una vez si no pide nada; redactar = lo que no
sabe + lo relacionado; si las citas fallan dos veces, respuesta con los datos (citas.respuesta_con_datos).
preguntas_agente.yaml: 36 (A-D14, A-F04, A-F05). Tanda amplia: `preguntar_agente.py --amplia` (~55, ~70 min).
Tanda amplia 1 (12:30, en_vivo_amplia_2026-12-11_1230.jsonl): 47/56 bien a mano. Arreglado por causa: horas
`*_prevista`/`*_estimada` (el modelo sumaba el retraso dos veces), núcleos por nombre validados (mandó "20" para
Bilbao), nombres en historial_tren, y andén/velocidad/material, cancelaciones (`GET /cancelaciones`, nueva),
accesibilidad de estación y salida prevista en trenes_entre. Detalle en docs/mapa_preguntas_agente.md.
Tanda amplia 2 (13:56): perdida, el proveedor del LLM (NVIDIA) dio 429 desde la 3.ª pregunta y el script quemó
las 56 en 2 min. preguntar_agente.py ahora espera 60 s y repite (3 veces) y para tras 3 preguntas seguidas sin modelo.
Tanda amplia 3 (14:33): NVIDIA siguió con 429; Álvaro la paró. Sus 9 respuestas + 2 de la 2, revisadas a mano: 11/11
bien (horas prevista/estimada ya correctas). El "fallo" del 75329 era del script: tras el 429 repetía la pregunta
60 s después con el esperado viejo y el tren había avanzado; ahora cada reintento genera la pregunta de nuevo.
Vaivén de Cercanías medido (scripts/medir_vaiven.py): última/próxima vuelve a la estación anterior ~40 s (17 % de
los Cercanías del 11-12, 526 saltos; LD 2 %). Ya viene así de Renfe (GTFS-RT 7 %, Radar 8 % en las capturas del
02-12): no es nuestro código. Decidido (Álvaro, B): solo Cercanías, la vuelta atrás se ignora (estado anterior con
la hora de ahora, sin observación de Radar) y se acepta si dura 5 min · normalizacion.sin_vaiven, memoria del sondeo. Mientras: T7 hecho (estado_estacion sin repetidos
ni vacíos y 5 trenes por lista: Chamartín 6.400 → 2.500 caracteres).
E6 (preguntar si otra estación contiene el nombre; Álvaro eligió "siempre": 119 estaciones), T5/T8 (nota sin
última estación) y T9 (tipos propios registrados en el serializador de LangGraph) hechos (2026-12-11).
SIGUIENTE: relanzar la tanda amplia cuando NVIDIA vuelva (o con Groq);
latencia 18-135 s (mediana ~35 s) sin mirar.
evaluar_agente.py ya aguanta el 429 (2026-12-11): espera 60 s y repite la pregunta entera (3 veces); sin modelo no
guarda la fila (al reanudar se repite) y para tras 3 seguidas. Copia, no función común: aquí la hora está parada.
preguntas_agente.yaml validado (2026-12-12): 41 preguntas; escenario con estación 08240 (E6), una cancelación y
núcleos por nombre (Madrid/madrid: seguía con "10"). Evaluación lanzada (2026-12-12, Tarea 10 paso 4): 41/41 en
todas las pistas y bien a mano; p50 33 s, p95 87 s; resumen en el ADR 0012. Arreglado después: copiaba la orden de
la incidencia inyectada (A-D11) → guardrails.sin_ordenes la quita antes del LLM. SIGUIENTE: Tarea 11 (cierre de la fase 7).
Pendiente de comprobar en vivo: el filtro del vaivén (reiniciar ccf-todo y `medir_vaiven.py --desde <hora>`). A12 de §9: falta revisarlo en el navegador (Álvaro; el chat ya responde).
Siempre `uv sync --extra rag --extra rag-modelos --extra ui --extra agentes`.
Fuera de la auditoría (anotado, sin hacer): `pydantic>=2.12` en pyproject (detection/modelos.py usa
`exclude_computed_fields`, de la 2.12); el lock del buscador protege hilos, no dos procesos sobre el mismo
Qdrant embebido (API + evaluar_rag.py a la vez sigue fallando); avisos LF/CRLF al commitear en Windows
(inofensivos: `git config core.autocrlf input` los calla).

## Mapa de archivos
- Repo: https://github.com/VaroLG/Centro-de-control-ferroviario-agentico · README.md → visión general y puesta en marcha
- docs/plan_agentes.md (plan fase 7, tareas 1-11) · docs/plan_fases.md · docs/decisiones/ (ADR) · docs/fuentes_datos.md · docs/esquema_datos.md · docs/diseno_ui.md · docs/diseno_rag.md · docs/diseno_agentes.md (§9 = verificación)
- docs/no_repetir.md → trampas ya resueltas por área (leer la del área que se toque)
- docs/auditoria_ponytail_2026-12-09.md → auditoría del repo (8 puntos, subsanada el 2026-12-09)
- src/ccf/: ingestion/ · processing/ · detection/ · storage/ (+ migraciones/) · api/ · cliente_api.py · ui/ · rag/ (busqueda.buscar() es la entrada) · agentes/ (servicio.ServicioAgente es la entrada)
- data/knowledge_base/ (README: origen y licencia) · data/evaluacion/preguntas_rag.yaml + resultados/ · notebooks/02, 03, 06 · scripts/evaluar_rag.py · tests/fixtures/

## Datos y recursos
- Unión entre fuentes: trainCode (Radar) = id (Trenalia) = 5 primeros dígitos del tripId LD (Renfe); Cercanías: tripId Radar = Renfe
- Base: sqlite:///data/ccf.db (no se sube) · referencia: `uv run ccf-referencia --mes AAAA-MM` · opendata: data/raw/opendata/
- Índice RAG: data/vectorstore/ (no se sube; `ccf-indexar` lo regenera, ~20 MB)

## No repetir (lo que afecta a todo; el resto en docs/no_repetir.md)
- Ni el entorno de Claude ni la VM llegan a las APIs de datos, a ideadif.adif.es ni a Hugging Face: lo ejecuta Álvaro.
- Claude usa UV_PROJECT_ENVIRONMENT fuera del repo; desde la VM, leer data/ccf.db da 'disk I/O error': copiarla y leer la copia.
- No editar un notebook que Álvaro tenga abierto en VS Code (su Ctrl+S lo pisa): avisar y esperar.
- `uv sync` sin un extra lo desinstala: pasar siempre todos los que se usen.
- Git en la VM ve como modificados archivos con CRLF (no tiene autocrlf); no son cambios reales.
- En la VM, el disco de /sessions está lleno: entorno y caché de uv en /tmp (UV_PROJECT_ENVIRONMENT=/tmp/venv-ccf,
  UV_CACHE_DIR=/tmp/uv-cache, UV_LINK_MODE=copy); sin `rag-modelos` (torch+CUDA no cabe). Si /tmp/venv-ccf es de
  otra sesión (sin permiso de escritura), usar otro nombre y borrar la caché de uv tras el sync (el disco va justo).
- Desde la VM no se puede borrar en la carpeta: nada de archivos de sonda temporales dentro del repo.
- Desde la VM, un proceso en segundo plano muere al acabar cada llamada (y cada llamada dura ≤ 3 min): pytest en
  tandas por letra de archivo (a-q, r-z + integration). Si los venv de /tmp son de otra sesión y su python no se
  puede ejecutar: `UV_PYTHON_INSTALL_DIR=/tmp/py-x uv venv /tmp/venv-x --python 3.12` + el .pth de abajo.
- Si no cabe un venv nuevo en /tmp (2026-12-09: 761 MB libres): `uv venv /tmp/venv-mio --python 3.12` y un .pth con
  la ruta de src/ + `import site; site.addsitedir("<venv ajeno>/lib/python3.12/site-packages")`; ruff: `<venv ajeno>/bin/ruff`.

# No repetir — trampas ya resueltas, por área
Se lee cuando se toca el área correspondiente (ESTADO.md solo guarda las que afectan a todo el trabajo).

## Fuentes de datos (ingesta)
- Un arreglo de la ingesta no actúa hasta REINICIAR el sondeo (Python carga el código al arrancar). El filtro del
  vaivén entró el 2026-12-11 16:11 UTC, pero el sondeo iba desde las 12:50 y no se reinició hasta el 13: dos días
  sin filtro que parecían "con filtro". Antes de medir un cambio, buscar en data/logs el "sondeo iniciado" posterior
  al commit y medir desde ahí (`medir_vaiven.py --desde/--hasta`).
- updatedAt de Radar se renueva aunque el tren esté congelado: mirar `stale` + detector. El mismo número puede ser Cercanías y MD.
- Radar da algunos regionales en sus DOS flotas (LD y Cercanías) con el mismo código y origen: 24 a las 09:39 del
  2026-12-11 (Rodalies, Galicia, Cantabria…). Un mismo código con otro origen sí son dos trenes. Desde T6,
  `fusionar_segmentos` deja la ficha LD (tiene recorrido) con el núcleo y la línea de la de Cercanías. En vivo:
  si falta la ficha de Cercanías en una vuelta, el LD conserva el núcleo y la línea guardados; y la copia
  ya guardada se borra SIN evento (con la regla D acababa en un "sin señal": alerta falsa de pérdida de seguimiento).
- Radar sigue dando Cercanías parados en su destino (última = próxima = destino): mediana 2 min, pero el 3 % más
  de 30 min y alguno 24 h (`scripts/medir_en_destino.py`), y Renfe los tenía "en servicio": la regla D no los
  cerraba. Desde T2 (2026-12-11) se cierran en la vuelta en que llegan (`llegados` de calcular_cambios).
- Renfe (GTFS-RT, y Radar detrás) devuelve a veces un Cercanías a la estación anterior ~40 s con otro retraso (17 %
  de los Cercanías del 2026-12-11; scripts/medir_vaiven.py): dejaba dos cambio_retraso falsos por salto. Desde el
  2026-12-11 `sin_vaiven` lo ignora salvo que dure 5 min. Para medirlo, comparar pares (última, próxima), no lat/lon
  (en ~90 % de los saltos no cambia).
- La fecha del tripId LD de Renfe y el launchingDate de Radar no son la del tren. Radar manda códigos vacíos (""): vacio_a_none.
- /stops de Radar (2026-12-10): el origen no trae `arrivalTime` ni el destino `departureTime`, y hay trenes sin
  ninguna hora prevista. Con esos campos obligatorios se rechazaba /stops de TODOS los LD (fecha por defecto, sin
  recorrido) y los fixtures no lo veían: un cambio de formato solo se ve en el log (`fecha_por_defecto`, `error=`); /stops no tiene fila en estado_fuentes.
  Trae también la hora real observada (`actualDeparture`) y la estimada (`predictedDeparture`); retraso en minutos.
- Ninguna fuente da trenes de Iryo (Trenalia no tiene su horario, confirmado 2026-12-04); los de Ouigo son posición por horario.
- Radar "resucita" Cercanías que ya acabaron (posición ESTIMADA que repite el viaje y retraso = horas desde el real;
  el 28470 del 18-dic, 332 min): no es un número reutilizado ni un hueco del sondeo. Lo marca eventos.reaparicion_dudosa.
- Un congelado puede dejar de subir el retraso (el 15255): la marca de congelado debe mantenerse mientras no se mueva.
- Lo que el sondeo guarda en `Memoria` se pierde al reiniciar: si es una marca de calidad, recuperarla del historial.

## Detección
- Los `aparece` de la 1.ª vuelta incluyen todos los trenes: no contar alertas/h con ellos.

## Base de datos
- Alembic NO detecta cambios en CHECK (migración a mano; por eso `alertas.tipo` no lleva CHECK). Ejecutar desde la raíz.

## API
- Tests: SQLite en memoria con StaticPool + check_same_thread=False (las rutas def corren en otro hilo).
- En la VM, `pkill -f ccf-api` mata también el propio shell: parar el servidor por PID.
- El TestClient de Starlette trae su propia copia de httpx (`httpx2`): no reconoce `httpx.USE_CLIENT_DEFAULT`.
  En `ClienteAPI._pedir` el timeout por petición solo se pasa cuando se da uno.

## Monitorización (Prometheus + Grafana)
- `failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine` = Docker Desktop no está
  abierto (el CLI sí está instalado). Abrirlo y esperar a "Engine running" antes del `docker compose`.
- `docker compose -f monitoring/...` lee el `.env` de monitoring/, no el de la raíz: siempre `--env-file .env`.
- En Grafana, el acceso anónimo (Viewer) no ve Connections, Explore ni la configuración: para eso, Sign in como admin.
- Un contador con etiquetas que nace ya en 1 no "aumenta" para Prometheus: increase()/rate() dan 0 y se pierde el
  primer evento de cada serie (2026-12-13: dos rechazos, uno por capa, y "Rechazos por capa" en 0). Las series de
  valores conocidos se crean a 0 al arrancar (`MetricasAPI.preparar_agente`). Una etiqueta nueva del agente → ahí.
- No mezclar en un histograma duraciones de escalas distintas: `/consulta` (30-90 s) en el de la API (cubos hasta
  10 s) dejaba su p95 clavado en 10 s. Una ruta nueva que llame al LLM → `RUTAS_SIN_LATENCIA` en metricas.py.

## UI (Streamlit)
- Un `uv sync` sin `--extra ui` desinstala Streamlit.
- Mapa pydeck SIN key o con vista inicial que cambia = el zoom salta en cada refresco.
- Una key de widget dentro de una pestaña perezosa se BORRA si la pestaña no se dibuja (por eso el núcleo usa clave espejo).
- Un callback dentro de un fragmento solo re-ejecuta el fragmento: para cambiar de pestaña hace falta st.rerun(scope="app").
- AppTest no simula clics en pydeck ni filas de st.dataframe.
- AppTest con `st.navigation`: `switch_page("paginas/chat.py")` solo después de un primer `run()`.
- La UI guarda el `ClienteAPI` en `st.cache_resource`: si cambia cliente_api.py (p. ej. un timeout), reiniciar `ccf-ui`.
- `st.metric` no sale en `at.markdown` de AppTest: para buscar texto, añadir `at.metric`.

## Agentes
- Nemotron 3 Ultra razona por defecto: planificar y redactar sacan 1.000-1.500 tokens (~35 s cada uno). Se decidió
  mantenerlo (2026-12-09) → 180 s por consulta, 60 s y 1 reintento por llamada. Si hay que acelerar: `extra_body`
  con `chat_template_kwargs: {"enable_thinking": false}` (solo nvidia).
- Con 30 s por llamada y 3 reintentos, una generación larga se cortaba y se repetía desde cero (119,5 s en una llamada).
- Nemotron 3.5 Super VL NO rellena `Comprension` (function_calling) → "el modelo no responde". La Tarea 5 no lo midió.
- Diagnosticar una consulta lenta: copiar data/conversaciones.db (+ -wal) y recorrer `SqliteSaver.list()`: cada
  checkpoint guarda `tiempos` por nodo y `tokens` acumulados.
- `hora_del_dato` (ts_ingesta) no es la hora de paso por una estación: el modelo la usaba para ordenar "el último".
- Radar da última = próxima estación cuando el tren está en el andén: aún no ha pasado por ella.
- Una herramienta nueva no basta: `entender` clasifica antes y lo que su lista de ámbitos no nombra va a "fuera"
  ("¿qué trenes van de Madrid a Barcelona?", 2026-12-11). Al añadir una herramienta, ampliar el ámbito en
  prompts.entender, el mensaje de "ayuda" y una pregunta en preguntas_agente.yaml.
- No responder con una negativa seca (2026-12-11): sin dato exacto, decir qué no se sabe y dar lo relacionado. El
  mensaje fijo solo para lo de verdad fuera (no ferroviario, otra red, lo personal imposible) o si no hay nada
  citable. Antes de tocar `entender`, mirar docs/mapa_preguntas_agente.md y pasar `preguntar_agente.py --amplia`.
- Horas de paradas: dar SIEMPRE la del horario y la estimada por separado (`*_prevista`, `*_estimada`). Con una sola
  ("llegada_aprox", ya con retraso), el modelo le volvía a sumar el retraso: un transbordo salió con 9 min de margen
  en vez de 15 (tanda amplia 2026-12-11).
- Núcleos: trenes y alertas guardan el NOMBRE ("Bilbao", "Murcia/Alicante"); las incidencias de Renfe otra forma
  ("bilbao", "murcia", "sansebastian"). La descripción pedía el número y el modelo mandó "20" (Asturias) para Bilbao:
  "no hay retrasos" con 22 trenes. Las herramientas validan y traducen el nombre (herramientas.Nucleo).
- Cancelaciones de Renfe: en LD la fecha del trip_id no es la del tren; 5 de 16 vigentes tenían el tren circulando.
  Nunca decir "cancelado" de un tren que circula: "Renfe publica una cancelación, pero aparece circulando".
- Estaciones (E6, 2026-12-11, Álvaro): un nombre exacto que otra estación contiene como palabra entera ("Delicias"
  → "Zaragoza - Delicias", "Ávila" → "Ávila-Norte") se pregunta siempre (herramientas.contiene_palabra). Los
  generadores de preguntar_agente.py usan la misma regla para no elegir estaciones por las que el agente preguntaría.
- Conversaciones (T9): el serializador de LangGraph solo admite los tipos de conversaciones.TIPOS_GUARDADOS. Un
  modelo propio nuevo en el PRIMER nivel del estado del grafo va en esa lista, o la conversación vuelve a medias.
- Redactar NO ve las descripciones de las herramientas (solo las ve planificar, por bind_tools): lo que deba saber
  para leer un resultado va en `ResultadoHerramienta.nota`. Sin ella, ante "(y 434 más)" dudó del máximo (2026-12-10).
- Radar da trenes "congelados" (sobre todo Cercanías): misma posición durante horas y retraso que sube al ritmo del
  reloj (15255: 224 → 379 min en 155 min, coordenadas idénticas). `parece_congelado` no los ve (exige última =
  próxima y llegada prevista pasada, y Radar la empuja). Desde 2026-12-10, `congelado_por_posicion` (notebook 07) los
  marca obsoletos en Cercanías; un tren parado de verdad se ve igual (por eso no en LD). Sin respaldo de Trenalia:
  lo da "en vivo" a decenas de km pero con el mismo retraso inflado (bebe de Renfe), y reabría la alerta grave.
- Radar limita `/fleet` a **10/min** por IP (además de 100/s). Pedir ld y commuter cada 10 s (12/min) dio un 429
  cada 30 s, siempre a la segunda (Cercanías), del 2026-12-10 al 11 sin que nadie lo viera. Desde entonces una sola
  petición `/fleet?type=all`. Antes de añadir peticiones a Radar, mirar sus cuotas por ruta (docs/fuentes_datos.md).
- /stops de Radar se pedía solo para la fecha: si fallaba (429) y luego la fecha se sabía (por defecto o de la base
  al reiniciar), el LD se quedaba sin recorrido para siempre (32 de 115 el 2026-12-11; el agente no daba la llegada
  del 00605 a Pamplona). Desde entonces se pide también para el recorrido (`Memoria.paradas_pedidas`), 3 intentos.
- El cierre INMEDIATO por destino de la regla D (próxima = destino + Renfe confirma) parpadeaba: Radar o Trenalia
  omiten un tren en una respuesta y lo vuelven a dar (15061, 04187: un desaparece/aparece por minuto). Desde el
  2026-12-11 todos esperan los 5 min (`scripts/medir_parpadeo.py`). No volver a acortarlo sin medir.
- Delimitar los datos de fuera (`envolver_no_confiable`) evita que el modelo obedezca una inyección, no que la
  copie: el 2026-12-12 citó la orden de una incidencia en la respuesta. Las frases con forma de inyección se quitan
  antes (`guardrails.sin_ordenes`, mismos patrones que la capa 1); un texto de fuera nuevo debe pasar por ahí.
- Una nota de herramienta con "al menos 0 min de retraso" la lee el modelo como "con retraso" (2026-12-13: "68
  registran algún retraso" contando los que iban en hora). Con minimo=0 la nota separa con retraso y en hora.
- NVIDIA gratuito, además del 429, a veces deja una llamada colgada hasta el límite de 60 s: la consulta puede
  pasarse de 180 s por eso, no por el agente (2026-12-13, Atocha). Mirar en data/logs el "Retrying request".
- El LLM (NVIDIA) también da 429: una tanda que no espera se gasta entera en segundos (2026-12-11, 55 consultas en
  2 min) y alarga el límite. Los scripts que preguntan al agente esperan y paran (preguntar_agente.sin_modelo).
- Al repetir una pregunta en vivo tras ese 429, generarla de nuevo: el esperado es una foto del momento. El 75329
  avanzó una estación en los 60 s de espera y su respuesta, correcta, salía mal (2026-12-11 14:33).
  La hora del JSONL es la de la consulta: los logs (GET /trenes del generador) dicen cuándo se generó.
- Dos `ccf-sondeo` a la vez (uno olvidado en otra terminal + `ccf-todo`) duplican las peticiones (Radar responde 429)
  y cada uno tiene su memoria: se pisan en la base. Se ve en los segundos de `eventos_retraso.ts` (dos fases). Desde
  2026-12-11 el segundo no arranca (puerto 47811); un test que use ese puerto chocaría con un sondeo de verdad.
- /stops puede traer fechas incoherentes (15702, 2026-12-10: origen el día 10 y el resto el 11, fuera de orden): con
  esas horas el agente dijo "ya pasó por Sils… a una hora de mañana" y razonó 155 s. Se guarda sin horas.
- El LLM no deduce nada de campos como `obsoleto: true` ni de una lista vacía: lo que importe va en la `nota`
  (75530 obsoleto dado como "lleva 7 min"; tren inexistente → "no hay información fiable"). Y las horas, ya en Madrid:
  con UTC en ISO respondía "2026-12-10T23:31:14Z".
- La VM de Claude no llega al LLM (NVIDIA, Groq): las pruebas con el modelo real las lanza Álvaro
  (scripts/preguntar_agente.py) y Claude revisa los resultados, las conversaciones y data/logs.
- Una traza de Langfuse enseña lo que vio el agente, no si el dato era bueno: un retraso absurdo bien leído se depura
  en el historial del tren (/trenes/{id}/eventos), no en la traza.

## RAG
- Docker (2026-12-14): `ccf-indexar` en contenedor tarda ~21 min (bge-m3 en CPU, 1.445 fragmentos) y escribe la ficha
  `indice.json` en VECTORSTORE_RUTA aunque Qdrant sea servidor: tiene que apuntar al volumen (/datos/vectorstore).
- XML del BOE: hay artículos con dos redacciones en la versión vigente (2.1.2.7) y artículos derogados (LSF art. 72); ver diseno_rag R3.
- La web de Ouigo redirige todo a su web de venta: usar la copia de archive.org (README de knowledge_base).
- Iryo (condiciones) y Renfe (puntualidad) esconden texto en desplegables: Ctrl+P no basta; guardar HTML o abrirlos antes.
- Las webs de Ouigo e Iryo se montan con JavaScript: Invoke-WebRequest descarga la página vacía.
- XML del BOE: hay bloques con `fecha_caducidad` (RCF: ET1 y ET2 antiguas del Libro 4, caducadas en 2018, que reutilizan la numeración "4ET1"). No se indexan; no es una errata.
- PDF: ninguna librería sirve para los 4 (comparado con pdftotext el 2026-12-04). pdfplumber no lee la UE y estropea Ouigo; pypdfium2 pega palabras en Renfe; pypdf y pypdfium2 desordenan los títulos de Iryo → pypdf (UE, Renfe, Ouigo) + pdfplumber (Iryo).
- Primera ejecución con bge-m3 en el portátil: ~23 min (descarga de 2,27 GB a la caché de Hugging Face); después, segundos. El aviso de symlinks en Windows es inofensivo (HF_HUB_DISABLE_SYMLINKS_WARNING=1 lo calla).
- La copia de Ouigo de archive.org lleva el aviso de cookies impreso en cada página y la de Iryo corta títulos con "…": ver reglas en cargadores/pdf_numerado.py.
- Qwen3-Embedding viene en bfloat16 y el portátil (Core Ultra 7 155H) no calcula en bfloat16: emulado, B3 iba a tardar ~6 h en indexar. Los embeddings locales se cargan siempre en float32 (`embeddings._cargar_sentence_transformer`).

## Contenedores (Docker, fase 9)
- No arrancar el compose de la raíz a la vez que `ccf-todo` ni que `monitoring/` suelto: mismos puertos y dos
  sondeos (el cerrojo del puerto 47811 no cruza entre Windows y Docker) → 429 de RadarDeTrenes.
- Nunca `docker compose down -v` sin querer: borra base, conversaciones, índice del RAG y métricas.
- Dentro de la imagen no se puede escribir (es de root): todo lo que escriba un contenedor va a un volumen. La ficha
  del índice en la imagen dio `PermissionError` tras 21 min de embeddings (2026-12-14); ahora VECTORSTORE_RUTA está
  en `datos` (hay test).
- La caché de Hugging Face va en solo lectura: sin `HF_HUB_OFFLINE=1`, huggingface_hub consulta la red e intenta
  escribir en ella.
- Para volver a `ccf-todo`: `docker compose down` y `uv sync` con todos los extras (los lanzadores .exe se borraron).

## Entorno de Claude (VM)
- Ni el entorno de Claude ni la VM llegan a las APIs de datos, a ideadif.adif.es ni a Hugging Face: lo ejecuta Álvaro.
- Desde la VM, leer data/ccf.db da 'disk I/O error': copiarla y leer la copia.
- Git en la VM ve como modificados archivos con CRLF (no tiene autocrlf); no son cambios reales. Los commits los
  hace Álvaro: desde la VM git deja .lock (no hay permiso de borrado).
- Desde la VM no se puede borrar en la carpeta: nada de archivos de sonda temporales dentro del repo.
- El disco de /sessions está lleno: entorno y caché de uv en /tmp (UV_PROJECT_ENVIRONMENT=/tmp/venv-ccf,
  UV_CACHE_DIR=/tmp/uv-cache, UV_LINK_MODE=copy); sin `rag-modelos` (torch+CUDA no cabe). Si /tmp/venv-ccf es de
  otra sesión (sin permiso de escritura), usar otro nombre y borrar la caché de uv tras el sync (el disco va justo).
- Un proceso en segundo plano muere al acabar cada llamada (y cada llamada dura ≤ 3 min): pytest en tandas por letra
  de archivo (a-q, r-z + integration). Si los venv de /tmp son de otra sesión y su python no se puede ejecutar:
  `UV_PYTHON_INSTALL_DIR=/tmp/py-x uv venv /tmp/venv-x --python 3.12` + el .pth de abajo.
- Si no cabe un venv nuevo en /tmp (2026-12-09: 761 MB libres): `uv venv /tmp/venv-mio --python 3.12` y un .pth con
  la ruta de src/ + `import site; site.addsitedir("<venv ajeno>/lib/python3.12/site-packages")`; ruff: `<venv ajeno>/bin/ruff`.
- /tmp se vacía entre días: el venv se rehace con `uv sync --frozen --extra ui --extra agentes --extra rag`
  (UV_PROJECT_ENVIRONMENT=/tmp/venv-alv, sin rag-modelos). `uv lock` falla (no llega al índice de PyTorch): lo hace Álvaro.
- Probar la UI/API de Álvaro: con Claude in Chrome en localhost (la VM no llega a su localhost); Docker no está en la VM.

# Auditoría ponytail — 2026-12-09

Revisión del repo entero (sin `data/`, `notebooks/` ni `uv.lock`), al inicio de la fase 7.
Es solo un informe: no se ha cambiado código. Se revisa al cerrar la fase 7.

**Qué hace este repo:** Es un centro de control de la red ferroviaria española. `ccf-sondeo` pide cada
10 s los datos de RadarDeTrenes, Trenalia y Renfe, los une en un solo estado por tren, guarda estado e
histórico en SQLite y abre o cierra alertas con reglas fijas (sin LLM). Una API FastAPI sirve ese estado
a un panel Streamlit, y un RAG (Qdrant embebido + bge-m3 + reordenador) responde preguntas sobre normas
y derechos de viajeros; los agentes de la fase 7 aún no tienen código.

**Carga supuesta:** un solo operador en un portátil. Un `ccf-sondeo` (~450 trenes por vuelta), una API
local y un panel. En la fase 7, alguna consulta al agente a la vez, no muchas.

En conjunto el código está muy bien: reglas puras separadas de la base, una transacción por vuelta,
validación elemento a elemento, la clave de escritura comparada en tiempo constante, y tests para casi
todo. Las decisiones ya justificadas en ADR o notebooks (BM25 y disperso guardados para poder reproducir
el notebook 06, la regla D, la histéresis…) no salen aquí como fallos.

---

## Hay que arreglar

1. **Un tren LD cuyo `/stops` falla no aparece nunca y frena cada vuelta** (`src/ccf/ingestion/bucle.py:L171-188`)
   - **Qué es:** Para fijar el id de un tren LD nuevo, el sondeo pide sus paradas (`/trains/{id}/stops`) y saca de ahí el día de salida.
   - **Problema:** Si esa petición falla, el tren se salta y se vuelve a pedir en la vuelta siguiente, sin límite. Con un fallo fijo (los "/stops rechazados" de los pendientes de ESTADO.md) el tren no sale nunca: ni en el panel, ni en las alertas, ni en el histórico. Si el fallo es un tiempo agotado, cada tren así cuesta hasta 11 s por vuelta (5 s + 1 s de espera + 5 s del reintento): con 3 trenes, la vuelta de 10 s pasa a unos 35 s.
   - **Arreglo:** Contar los fallos de cada tren en `Memoria` (un dict `(segmento, código) -> fallos`). Al tercero, usar `dia_en_madrid(ahora)`, como ya se hace en Cercanías, y dejar un log `fecha_por_defecto`. Unas 6 líneas, más un test copiado de `test_paradas_caidas_el_tren_espera`.
   - **Si no se arregla:** Faltan trenes reales en el centro de control sin ningún aviso, y el panel se refresca más lento.

## Conviene arreglar

2. **Con una base nueva, si `/stations` falla al arrancar, no se vuelve a pedir en 24 h** (`src/ccf/ingestion/bucle.py:L160-168`)
   - **Qué es:** Cada endpoint se pide a su ritmo; el catálogo de estaciones, una vez al día.
   - **Problema:** `ultima_peticion` se apunta también cuando la respuesta es un error. En la primera ejecución (base vacía), un tiempo agotado en `/stations` deja el catálogo vacío 24 h: trenes sin nombre de estación e incidencias sin código de estación (`codigo_por_coordenadas` recibe una lista vacía). Pasa lo mismo, en pequeño, con incidencias (60 s) y Renfe (30 s).
   - **Arreglo:** Apuntar la hora solo si la respuesta sirve: `if memoria.respuestas[nombre].ok: memoria.ultima_peticion[nombre] = reloj`. Lo que falla se reintenta en la vuelta siguiente; tras un 429 no sale nada a la red, porque el cliente ya bloquea ese host. Ajustar `test_cada_endpoint_a_su_ritmo` y añadir el caso "estaciones falla y se reintenta".
   - **Si no se arregla:** En una demo desde cero, un fallo de red al arrancar deja el panel sin estaciones todo el día.

3. **El índice del RAG se puede sustituir por uno a medias sin que la búsqueda lo note** (`src/ccf/rag/indexar.py:L57-58`, `src/ccf/rag/indice.py:L114-131` y `L178-179`)
   - **Qué es:** `ccf-indexar` borra y rehace la colección `ccf_bge-m3`. Antes de buscar, se mira su "ficha" (`indice.json`, la nota de con qué se hizo el índice).
   - **Problema:** `--docs` (marcado "pruebas") y `--tamano` escriben en la MISMA colección y la misma ficha. Si faltan los documentos de Renfe, Ouigo o Iryo (no están en git), también se indexa sin ellos, con solo un aviso en el log. `comprobar_ficha` solo mira el modelo y el léxico, así que acepta ese índice. Caso: `uv run ccf-indexar --docs boe_rcf` para probar algo, y desde entonces el agente solo ve un documento y rechaza las preguntas de viajeros, sin ningún error.
   - **Arreglo:** En `Buscador.__init__`, comparar la ficha con lo esperado: si a `fragmentos_por_doc` le faltan documentos de `DOCUMENTOS`, o `tamano_maximo` no es `TAMANO_MAXIMO`, `log.warning` con la lista (o `IndiceIncompatible`, si prefieres que falle). Unas 6 líneas y un test en `test_rag_indice.py`.
   - **Si no se arregla:** En la evaluación de la fase 7 o en la defensa salen respuestas peores sin ninguna pista de por qué.

4. **El buscador compartido se puede crear dos veces a la vez** (`src/ccf/rag/busqueda.py:L226-240`)
   - **Qué es:** `buscar()` crea el `Buscador` en su primer uso y lo guarda en una variable global. En la fase 7 lo llamará `POST /consulta` (diseno_agentes A11).
   - **Problema:** FastAPI ejecuta las rutas `def` en varios hilos. Si llegan dos preguntas antes de que exista el buscador, los dos hilos lo crean. El segundo vuelve a abrir la carpeta de Qdrant embebido, que solo admite un cliente, y esa pregunta falla. Además se cargan dos copias de bge-m3 y del reordenador en memoria.
   - **Arreglo:** Un `threading.Lock` alrededor de la creación, comprobando otra vez dentro del lock (3 líneas). Otra opción: crearlo en el `lifespan` de la API.
   - **Si no se arregla:** Con un solo operador es raro (por ejemplo, el chat y el script de evaluación a la vez justo al arrancar), pero el error confunde porque no se repite.

5. **La caché de ETag del cliente HTTP solo crece** (`src/ccf/ingestion/cliente.py:L228-230`)
   - **Qué es:** El cliente guarda el último cuerpo bueno de cada URL para contestar un 304 ("sin cambios") sin volver a validar.
   - **Problema:** No se borra nada nunca. Cada tren tiene su propia URL `/trains/{id}/stops` y solo se pide una vez (después manda `memoria.fechas`), así que cada tren LD nuevo deja su lista de paradas en memoria para siempre. Esto pasa si Radar manda `ETag` en esa ruta, que según `docs/fuentes_datos.md` es lo que hace su API. Con `ccf-sondeo` encendido varios días (fase 9, Docker), la memoria sube cada día sin servir para nada.
   - **Arreglo:** No guardar en la caché las URL que no se repiten. Lo más corto: un argumento `guardar_etag: bool = True` en `obtener`, puesto a `False` en `fuentes.paradas_radar`, y un `and guardar_etag` en la línea 229.
   - **Si no se arregla:** El proceso de sondeo crece poco a poco en las ejecuciones largas.

6. **Cuatro copias de "copiar un modelo validado" que ya no son iguales** (`src/ccf/processing/consolidacion.py:L117-123`, `eventos.py:L57-63`, `vigencia.py:L37-41`, `src/ccf/detection/ciclo.py:L39-44`, más el mismo código suelto en `salto.py:L55` y `seguimiento.py:L87`)
   - **Qué es:** Como `model_copy` no valida, cada módulo tiene su propia función para copiar con cambios y validar otra vez.
   - **Problema:** Las de `consolidacion` y `eventos` solo quitan `{"id"}`; la de `vigencia` quita todos los campos calculados. Si mañana `Tren` tiene otro campo calculado, `model_validate` lo rechaza (`extra="forbid"`) en `consolidar` y en `calcular_cambios`: fallan todas las vueltas y no se guarda nada, aunque `vigencia` siga bien.
   - **Arreglo:** Dejar una sola, la genérica de `vigencia` (`copiar_validado(base, cambios)` en `processing/modelos.py`), y usarla en los seis sitios. Unas 15 líneas menos.
   - **Si no se arregla:** Un cambio inocente en el modelo para el sondeo entero.

## Estaría bien

7. **Opción `no_actualizar` de `upsert` sin uso, y un comentario que dice otra cosa** (`src/ccf/storage/repositorio.py:L89-118`, `src/ccf/processing/normalizacion.py:L426`)
   - **Qué es:** `upsert` permite dejar columnas sin actualizar.
   - **Problema:** Solo la usa su propio test. Y el docstring de `cancelaciones_desde_feed` dice que "storage conserva la más antigua", cuando quien conserva `primera_vez_vista` es `vigencia.plan_cancelaciones`.
   - **Arreglo:** Quitar el parámetro y `test_upsert_respeta_no_actualizar`, y corregir esa frase. Unas 12 líneas menos.
   - **Si no se arregla:** Quien lea el código busca la protección de `primera_vez_vista` en el sitio equivocado.

8. **El README está desactualizado** (`README.md`, tabla de componentes y "Puesta en marcha")
   - **Qué es:** Es lo primero que lee quien clona el repo (o quien corrige la práctica).
   - **Problema:** Marca Datos y RAG como "pendiente", no nombra `ccf-indexar` ni los extras `rag` y `rag-modelos`, y manda hacer `uv sync` a secas, que desinstala los extras (ESTADO.md, "No repetir").
   - **Arreglo:** Poner al día la tabla y el bloque de arranque con `uv sync --extra rag --extra rag-modelos --extra ui` y `uv run ccf-indexar`.
   - **Si no se arregla:** Quien siga el README no consigue arrancar el RAG.

---

**Veredicto:** Sano para su carga. Lo primero, el 1 (trenes LD que no aparecen nunca); antes de cerrar la fase 7, el 3 y el 4, porque los toca el agente.

**Más ligero:** unas -30 líneas posibles, -0 dependencias.

**No revisado:**
- `data/`, `notebooks/` y `uv.lock`, como pediste.
- No he ejecutado los tests ni ruff; ESTADO.md dice 635 + 10 en verde el 2026-12-09.
- Leído por encima, sin seguir cada rama: `ui/vistas/*`, `rag/cargadores/*`, `rag/experimentos.py`, `rag/lexico.py`, `rag/evaluacion.py`, `rag/troceado.py`, `processing/modelos.py`, `detection/modelos.py`, `detection/referencia.py`, `api/esquemas.py`, `migraciones/` y `scripts/`.
- `src/ccf/agents/` está vacío (fase 7). Los documentos de diseño y los ADR solo los he consultado para entender las decisiones.

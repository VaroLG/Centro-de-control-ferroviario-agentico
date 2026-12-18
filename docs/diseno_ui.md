# Diseño de la UI v1 — panel de estado (fase 5)
Fecha: 2026-12-03 · Estado: aprobado (2026-12-03) · Decisión resumida: ADR 0009

Leyenda: **[Á]** lo decidió Álvaro · **[C]** propuesta de Claude, aceptada al aprobar este documento.
Para corregir algo, cita su número de decisión (**D1…D24**, índice en §8) o la sección (§5.x).

## 1. Para qué
Panel visual e interactivo del centro de control: ver de un vistazo el estado de la red (LD/MD y Cercanías)
y poder investigar: pinchar un tren o una alerta y ver el porqué. Criterio de "hecho" (plan_fases §5): se
refresca solo y muestra datos reales. Debe dejar preparadas las fases siguientes (7 chat/agentes, 9 contenedores) [Á].

## 2. Objetivos, no objetivos, antiobjetivos
- Objetivos: pestañas LD/MD y Cercanías (mapa, retrasos, incidencias); zona común de alertas; editar umbrales;
  filtro "retraso ≥ X"; ocultar alertas info; detalle de tren y de alerta; salto de una alerta a su tren.
- No objetivos (v1): chat (fase 7), gráficos históricos, usuarios/roles, acceso directo a la base o a las fuentes,
  escribir algo distinto de los umbrales, corredor RFIG, versión móvil.
- Antiobjetivos (fallo aunque "funcione"): que el refresco borre la selección o lo que se está escribiendo;
  que la UI se caiga si la API no responde; que la clave se guarde en disco o salga en logs; que la UI llame
  a las fuentes o a la base (ADR 0004).

## 3. Restricciones
- Solo consume la API (ADR 0004/0008). Streamlit como extra opcional `ui` [Á]: `uv sync --extra ui`.
- Streamlit ≥ 1.68: pestañas perezosas (`st.tabs(..., key=, on_change="rerun")` + `.open`) y selección en
  `st.pydeck_chart` (`on_select`). Subir el mínimo de `>=1.41` a `>=1.68` [C].
- Claude no llega a las APIs de datos: la prueba con datos reales la hace Álvaro (ESTADO, "No repetir").
- Estilo del repo: comentarios pedagógicos, ruff, tests en `tests/`, nombres en español.

## 4. Enfoques considerados
- A) Un solo script `app.py`: arranque rápido, pero inmanejable con salto entre pestañas y chat; difícil de probar.
- **B) Paquete `ccf/ui/` por capas + cliente de API tipado y reutilizable — elegido [Á]**: contrato tipado
  (si API y UI dejan de coincidir, falla un test), y cliente y selección central reutilizables en fases 7 y 9.
  Coste: la UI importa `ccf` (esquemas; sin FastAPI).
- C) Como B con diccionarios/DataFrames: UI totalmente desacoplada, pero sin validación y no reutilizable por agentes.

## 5. Diseño

### 5.1 Pantalla
```
┌ barra lateral ─────────┐┌ Centro de control ─────────────────── ● datos hace 8 s ┐
│ Retraso ≥ [ 0 ] min    ││ [ LD/MD ] [ Cercanías ]   (Cercanías: Núcleo [Madrid ▾]) │
│ ☐ Mostrar alertas info ││ ┌──────── mapa ─────────────┐ ┌ panel del tren ───────┐ │
│ ── Umbrales ────────── ││ │  ● verde ● ámbar ● rojo   │ │ (vacío hasta elegir)  │ │
│ Clave [••••••]         ││ │  ● gris  ▲ incidencia     │ │                       │ │
│ LD    aviso/grave      ││ └───────────────────────────┘ └───────────────────────┘ │
│ Cerc. aviso/grave      ││ [Retrasos (tabla)] [Incidencias (tabla)]                 │
│ [Guardar]              │├──────────────────────────────────────────────────────────┤
└────────────────────────┘│ Alertas (ambas redes) · tabla seleccionable + detalle    │
                          └──────────────────────────────────────────────────────────┘
```

### 5.2 Refresco [C]
- Cada bloque de datos es un `@st.fragment(run_every=CCF_UI_REFRESCO_S)` (10 s por defecto, = sondeo). La
  barra lateral y los formularios quedan FUERA de los fragmentos: escribir no se pierde.
- Interactuar dentro de un fragmento (clic en el mapa, fila de alerta) solo re-ejecuta ese fragmento. Lo que
  cambia otra zona (salto de una alerta a un tren: pestaña, núcleo, panel) hace `st.rerun(scope="app")`.
- Sin `st.cache_data` para datos (caducarían en 10 s igualmente). El cliente HTTP sí se crea una vez
  (`st.cache_resource`).

### 5.3 Estado central de la sesión (`ui/estado.py`) [C]
- Única fuente de verdad de la selección en `st.session_state`: `pestana` ("LD/MD" | "Cercanías"),
  `nucleo` (código o None = todos), `tren_id`, `alerta_id`, `clave_api`.
- `seleccionar_tren(tren_id, segmento=None, nucleo=None)`: fija pestaña (por `segmento` o el prefijo del id:
  `ld-` / `cercanias-`), núcleo y tren. Hoy la usan el mapa y las alertas; en la fase 7, el chat.
- El mapa NO guarda la selección: se lee su evento y se copia al estado. Así un refresco que redibuja el
  mapa no borra el tren elegido.

### 5.4 Pestañas [Á + C]
- `st.tabs(["LD/MD", "Cercanías"], key="pestana", on_change="rerun")` y contenido solo si `.open`: cada
  refresco pide a la API solo el segmento visible. Cambiar de pestaña desde código = escribir
  `st.session_state["pestana"]` antes de dibujar las pestañas.

### 5.5 Mapa [Á: LD España entera; Cercanías por núcleo que adapta la vista · resto C]
- pydeck: capa `ScatterplotLayer` id `trenes` (seleccionable, `selection_mode="single-object"`), capa id
  `seleccionado` (anillo sobre el tren elegido) y capa id `incidencias` (triángulo en las estaciones afectadas
  de incidencias activas con lat/lon; solo tooltip). Todas con `id` fijo (lo exige Streamlit para la selección).
- Color por retraso con los umbrales del segmento (`/umbrales`): verde < aviso (incluye adelantos), ámbar
  ≥ aviso, rojo ≥ grave, gris si `retraso_min` es None u `obsoleto`. Función pura en `ui/mapa_logica.py`.
- Tooltip al pasar: código, línea/producto, retraso.
- Vista LD: fija sobre la España peninsular. Cercanías: selector de núcleo con los núcleos que tienen trenes
  ahora (de `/trenes?segmento=cercanias`), nombre de `NUCLEOS` (si falta: "Núcleo 45"), más "Todos".
  Al elegir núcleo, la vista encuadra sus trenes; sin trenes → vista de España. El selector filtra también
  incidencias y tabla de retrasos.
- Mapa en directo CON zoom libre [Á]: el refresco no debe resetear el zoom/paneo del usuario. Mantener
  `initial_view_state` idéntico entre refrescos y cambiarlo solo al cambiar pestaña/núcleo. Es lo primero que se
  comprueba al construir (un mini-prototipo con datos falsos que se mueven).
- Plan B si no es posible [Á]: interruptor "Mapa en directo" (encendido por defecto, refresco cada 10 s). Apagado,
  el mapa se queda quieto para explorar con zoom y el resto (tablas, alertas, panel del tren) sigue refrescándose.
  Solo se construye si el plan A falla.

### 5.6 Panel del tren [Á: contenido y posición lateral]
- `GET /trenes/{id}`: origen → destino, próxima estación y hora, retraso y proyectado, velocidad, antigüedad
  del dato (`ts_posicion`) y si la posición es estimada/de horario, lo que dice cada fuente (`observaciones`),
  alertas activas del tren (filtradas en cliente de las alertas ya pedidas, por `tren_id in alerta.trenes`).
- 404 → "Este tren ya no está en circulación" + botón para quitar la selección.
- Se muestra aunque el filtro "retraso ≥ X" oculte el tren en el mapa.

### 5.7 Tablas de la pestaña [C]
- Retrasos: trenes del segmento/núcleo ordenados por retraso desc (código, línea, origen→destino, retraso, próxima estación).
  Seleccionar una fila = `seleccionar_tren`.
- Incidencias: `GET /incidencias?segmento=&nucleo=` activas (nivel, título, líneas, desde), con atribución `fuente_original`.

### 5.8 Zona de alertas [Á: opción C, con salto al tren]
- `GET /alertas?estado=activas&limit=500` una vez por refresco (todas las severidades); "Mostrar info"
  filtra en cliente. Si `total > limit`, aviso visible.
- `st.dataframe(on_select="rerun", selection_mode="single-row")`: tipo, severidad, título, segmento (o "ambas"),
  desde. Seleccionar fila → detalle: evidencia (campos por tipo, legibles), severidad máxima, primera/última vez.
- Si la alerta tiene trenes: botón "Ver en el mapa" (si hay varios, desplegable) → `seleccionar_tren` +
  `st.rerun(scope="app")`. Botón y no salto al seleccionar la fila: leer la alerta no te mueve de pestaña [C].

### 5.9 Barra lateral: filtros y umbrales [Á: clave pedida en el panel]
- "Retraso ≥ X" (`number_input`, 0 = sin filtro) → `retraso_min` en `/trenes`. "Mostrar alertas info" (desmarcado).
- Clave: `text_input(type="password")`, solo en `session_state` (se pierde al cerrar el navegador; nunca a disco ni a logs).
- Un `st.form` por segmento con aviso/grave (valores actuales de `/umbrales`, indicando si son por defecto).
  Validación previa grave > aviso. Respuestas: 200 → toast "Se aplicará en la siguiente vuelta del sondeo (≤ 10 s)";
  401 → clave incorrecta; 503 → la API no tiene clave configurada; 422 → mensaje de la API; sin clave → botón deshabilitado.

### 5.10 Estado de los datos y errores [C]
- `/health` en cada refresco: ok → "● datos hace N s"; `datos_antiguos` → aviso; `sin_datos` → "el sondeo aún
  no ha escrito"; 503 → error de base. API caída (conexión/timeout) → `st.error` con la URL y se reintenta en el
  siguiente refresco; ningún error de red rompe la página.

### 5.11 Cliente de la API (`src/ccf/cliente_api.py`) [C, reutilizable por la fase 7]
- `ClienteAPI(url_base, timeout=5, transport=None)` sobre `httpx.Client`; `User-Agent: ccf-ui`.
  Métodos: `salud()`, `trenes(segmento, nucleo, retraso_min)`, `tren(id) -> TrenDetalle | None`,
  `incidencias(...)`, `alertas(...) -> Pagina[AlertaSalida]`, `umbrales()`, `guardar_umbrales(segmento, aviso, grave, clave)`.
- Devuelve los esquemas de `ccf.api.esquemas`. Errores propios: `APINoDisponible`, `ErrorAPI(codigo, detalle)`.
- Problema detectado (probado): el JSON de una alerta NO se puede volver a validar con `AlertaSalida`: la evidencia
  trae campos calculados (`distancia_km`...) y los modelos del dominio tienen `extra="forbid"`. Solución: el cliente
  quita de la evidencia los `model_computed_fields` de su clase antes de validar (se recalculan solos). Test de
  contrato: ida y vuelta de una alerta de cada uno de los 6 tipos.
- Config nueva en `ccf.config`: `api_url()` (`CCF_API_URL`, por defecto `http://127.0.0.1:8000`; en Docker `http://api:8000`)
  y `ui_refresco_s()` (`CCF_UI_REFRESCO_S`, 10). Añadir a `.env.example`.

### 5.12 Archivos y arranque [C]
- `src/ccf/cliente_api.py` · `src/ccf/ui/app.py` (compone) · `ui/estado.py` · `ui/mapa_logica.py` (color, encuadre,
  datos de capas; sin Streamlit) · `ui/vistas/` (`barra_lateral`, `salud`, `pestana`, `mapa`, `panel_tren`, `tablas`,
  `alertas`) · `ui/lanzador.py` (`main`: lanza `streamlit run` sobre `app.py`).
- Script `ccf-ui = "ccf.ui.lanzador:main"`. Uso: `uv sync --extra ui` y, con `ccf-sondeo` y `ccf-api` en marcha, `uv run ccf-ui`.
- README y ESTADO: cómo arrancar los tres procesos.

### 5.13 Pruebas [C]
- `test_cliente_api.py`: `httpx.MockTransport` con respuestas fabricadas desde los esquemas; errores 401/404/422/503 y caída.
- `test_ui_logica.py`: colores, encuadre, `seleccionar_tren` (pestaña por prefijo).
- `test_ui_app.py`: `streamlit.testing.v1.AppTest` con un cliente falso inyectado (p. ej. sustituyendo la función
  que crea el cliente): pinta sin errores, filtro, umbrales sin clave/401, salto alerta → tren, API caída.
- Los tests de la UI se saltan si Streamlit no está instalado (`pytest.importorskip`), para que un entorno sin el extra
  no falle. Pero la CI SÍ los ejecuta: `uv sync --frozen --extra ui` en el workflow [C] (si no, el salto alerta → tren
  solo se probaría en local).

### 5.14 Preparado para las fases siguientes
- Fase 7: el agente usa `ClienteAPI`; el chat llamará a `seleccionar_tren`. Hueco para el chat sin tocar lo demás
  (página o zona nueva en `app.py`).
- Fase 8: toda petición de la UI pasa por la API, que ya mide peticiones, latencias y errores.
- Fase 9: `CCF_API_URL` + extra `ui` → imagen de la UI separada de la de la API.

## 6. Lo que queda al constructor
Disposición fina (anchos de columnas, alturas), textos y formato de cada tabla, iconos, estilo del mapa base,
nombres internos de funciones, cómo se renderiza cada tipo de evidencia, forma exacta de inyectar el cliente en AppTest.

## 7. Hecho cuando
Tests en verde (incluido el contrato de alertas), ruff limpio y, con datos reales (lo prueba Álvaro), el panel se
refresca solo sin perder selección ni formularios, el clic en tren y el salto desde una alerta funcionan y el PUT de
umbrales responde como en 5.9.

## 7b. Notas de la implementación (2026-12-03)
- Núcleos: `Tren.nucleo` llega traducido ("Madrid") y `Incidencia.nucleo` como slug de Trenalia ("madrid"); la UI los
  concilia con `clave_nucleo`. Pendiente unificarlo en la normalización.
- D19: hay DOS peticiones de alertas por refresco (zona de alertas + panel del tren), porque son fragmentos independientes.
- El encuadre de un núcleo se calcula una vez por mapa (key) y se guarda; así el refresco no mueve la cámara (D14).
- Limitación conocida de Streamlit 1.68: el mapa y las tablas recuerdan su propia selección por posición; tras elegir un
  tren desde una alerta o quitar la selección, el mapa puede seguir resaltando el último tren pinchado. El anillo y el
  panel lateral son siempre los correctos.

## 7c. Rediseño de la fase 11 (2026-12-17/18)
Revisión de las capturas: la pantalla no daba "el estado de la red de un vistazo" (§1). Cambios [Á aprobó el alcance]:
- Fallo arreglado: al pasar de LD/MD a Cercanías seguía el tren de LD en el panel. Cada pestaña solo enseña trenes de
  su red; la selección no se borra (al volver, reaparece).
- Cabecera compacta (subheader + salud en la misma fila). Tema oscuro fijo, acento azul (el rojo de Streamlit se
  confundía con "grave") y sin botón Deploy: variables STREAMLIT_* en `ui/lanzador.py` (valen en local y en Docker).
- Fila de 6 indicadores sobre el mapa (trenes, % en hora, aviso, grave, alertas, incidencias), contados con la misma
  regla que los colores (`mapa_logica.resumir`); leyenda bajo el mapa; anillo del tren elegido en blanco.
- Alertas: graves primero, 🔴/🟠/🔵 y etiquetas legibles ("Red" en vez de "Segmento"); tabla de retrasos de 6 filas.
- Panel del tren: retraso y proyectado como `st.metric`, en un recuadro.
- **D20 cambia:** la barra lateral ya no pide la clave ni edita umbrales; los enseña (solo lectura, "por defecto" o
  "cambiados por la API"). Se cambian en `detection/modelos.UMBRALES_POR_DEFECTO` o con `PUT /umbrales` (con clave).
- No se hizo: mover la zona de alertas (exigía rehacer los fragmentos), gráficos históricos, el título del chat.

## 8. Índice de decisiones
Cada fila es una decisión que se puede corregir por separado. Si cambias una, revisa las que dependen de ella.

| Nº | Decisión | Quién | Dónde | Depende de |
|---|---|---|---|---|
| D1 | Panel visual e interactivo: clic en tren → detalle | Á | §1 | — |
| D2 | Paquete `ccf/ui/` por capas + cliente tipado reutilizable (enfoque B) | Á | §4 | — |
| D3 | Streamlit como extra opcional `ui` | Á | §3 | — |
| D4 | Streamlit ≥ 1.68 (pestañas perezosas + selección en el mapa) | C | §3 | D5, D8 |
| D5 | Refresco por fragmentos cada 10 s (`CCF_UI_REFRESCO_S`); barra lateral fuera del refresco | C | §5.2 | — |
| D6 | Sin caché de datos; cliente HTTP creado una vez | C | §5.2 | D5 |
| D7 | Estado central de la selección y `seleccionar_tren()` | C | §5.3 | D2 |
| D8 | Pestañas perezosas: solo se pide el segmento visible | C | §5.4 | D4 |
| D9 | LD/MD: mapa de España entera | Á | §5.5 | — |
| D10 | Cercanías: selector de núcleo que encuadra la vista y filtra tablas | Á | §5.5 | — |
| D11 | Núcleos del selector = los que tienen trenes ahora; sin trenes → vista de España | C | §5.5 | D10 |
| D12 | Color por retraso con los umbrales del segmento (verde/ámbar/rojo/gris) | C | §5.5 | — |
| D13 | Incidencias en el mapa como triángulos en las estaciones afectadas (solo tooltip) | C | §5.5 | — |
| D14 | Mapa en directo con zoom libre; plan B: interruptor "Mapa en directo" — **verificado: A** (key + vista inicial idéntica; prototipo, 2026-12-03) | Á | §5.5 | D5 |
| D15 | Tooltip al pasar + panel LATERAL al hacer clic, con la lista de §5.6 | Á | §5.6 | D7 |
| D16 | Tablas de retrasos e incidencias; fila de retraso = seleccionar tren | C | §5.7 | D7 |
| D17 | Alertas: tabla seleccionable + detalle con evidencia + salto al tren (opción C) | Á | §5.8 | D7 |
| D18 | El salto al tren es un botón, no la selección de la fila | C | §5.8 | D17 |
| D19 | Alertas activas en una sola petición (limit 500); "mostrar info" filtra en cliente | C | §5.8 | — |
| D20 | ~~Clave del PUT pedida en el panel~~ → umbrales solo lectura en la UI (fase 11) | Á | §5.9, §7c | — |
| D21 | Indicador de salud y errores de red sin romper la página | C | §5.10 | — |
| D22 | El cliente quita los campos calculados de la evidencia antes de validar + test de contrato | C | §5.11 | D2 |
| D23 | `CCF_API_URL` y `CCF_UI_REFRESCO_S` en `ccf.config`; arranque con `uv run ccf-ui` | C | §5.11-5.12 | — |
| D24 | Tests de cliente, lógica y AppTest; la CI instala el extra `ui` | C | §5.13 | D3 |

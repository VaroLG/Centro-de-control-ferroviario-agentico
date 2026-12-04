# UI v1 (panel de estado) — Plan de implementación

> **Para quien lo ejecute (agente):** usar superpowers:subagent-driven-development o superpowers:executing-plans,
> tarea a tarea. Los pasos usan casillas (`- [ ]`) para seguir el avance.

**Objetivo:** panel Streamlit que se refresca solo con datos reales de la API: pestañas LD/MD y Cercanías (mapa,
retrasos, incidencias), alertas comunes con salto al tren, panel lateral del tren, filtros y edición de umbrales.

**Arquitectura:** cliente HTTP tipado `ccf/cliente_api.py` (devuelve los esquemas de `ccf.api.esquemas`), lógica pura
sin Streamlit (`ui/mapa_logica.py`, `ui/estado.py`) y vistas finas en `ui/vistas/` que compone `ui/app.py`. Los
bloques de datos son `st.fragment(run_every=…)`; la selección vive en `st.session_state`.

**Tecnología:** Streamlit ≥ 1.68 (extra `ui`), pydeck, httpx, pydantic 2, pytest + `streamlit.testing.v1.AppTest`.

**Diseño:** `docs/diseno_ui.md` (D1-D24) · ADR 0009. Este plan cita las decisiones por número.

## Restricciones globales
- Solo se habla con la API; nunca con la base ni con las fuentes (ADR 0004).
- Streamlit en el extra `ui`, `streamlit>=1.68` (D3, D4). Comandos: `uv sync --extra ui`, `uv run --extra ui pytest -q`, `uv run ruff check .`.
- Variables: `CCF_API_URL` (por defecto `http://127.0.0.1:8000`), `CCF_UI_REFRESCO_S` (por defecto `10`) (D23).
- La clave de la API solo en `st.session_state`; nunca en disco, logs ni mensajes de error (D20).
- Comentarios pedagógicos en español, nombres en español, ruff limpio (line-length 120), tests en `tests/unit/`.
- Commits cortos y sin línea `Co-Authored-By`. En la VM de Claude, git deja `.lock` si no hay permiso de borrado:
  pedir ese permiso al empezar o que Álvaro haga los commits.
- Claude ejecuta uv con `UV_PROJECT_ENVIRONMENT` fuera del repo (ESTADO, "No repetir").

## Foco de revisión (fallos que ningún test obvio cubre; cada uno tiene su test en la tarea indicada)
1. El tren seleccionado deja de circular entre dos refrescos → el panel dice "ya no está en circulación", sin excepción (Tarea 8).
2. El núcleo elegido se queda sin trenes → el selector vuelve a "Todos" sin `StreamlitAPIException` por valor fuera de las opciones (Tarea 7).
3. La API se cae con la página abierta → aviso visible y la barra lateral sigue usable; vuelve sola al siguiente refresco (Tarea 5).
4. Red vacía (de noche, `sin_datos`) → mapa con vista de España, tablas vacías con mensaje, sin errores (Tarea 6).
5. Alerta que afecta a los dos segmentos (`segmento=None`) con trenes de ambos → el salto elige la pestaña por el prefijo del tren (Tarea 9).

---

### Tarea 1: Base — dependencia, configuración, comando y CI

**Archivos:**
- Modificar: `pyproject.toml` (extra `ui` → `streamlit>=1.68` con comentario; script `ccf-ui = "ccf.ui.lanzador:main"` con comentario como los otros)
- Modificar: `uv.lock` (con `uv add --optional ui "streamlit>=1.68"`)
- Modificar: `src/ccf/config/__init__.py`, `.env.example` (sección "UI (fase 5)"), `.github/workflows/ci.yml` (`uv sync --frozen --extra ui`)
- Crear: `src/ccf/ui/lanzador.py`
- Test: `tests/unit/test_config_ui.py`

**Interfaces — produce:**
- `api_url() -> str` (sin barra final) y `ui_refresco_s() -> float` en `ccf.config`.
- `ccf.ui.lanzador.main() -> None`: `cargar_env()` y ejecuta `streamlit run <ruta de ui/app.py>` (vía `streamlit.web.cli`), pasando los argumentos extra.

- [ ] **Paso 1: tests que fallan**
```python
def test_api_url_por_defecto(monkeypatch):
    monkeypatch.delenv("CCF_API_URL", raising=False)
    assert api_url() == "http://127.0.0.1:8000"

def test_api_url_quita_la_barra_final(monkeypatch):
    monkeypatch.setenv("CCF_API_URL", "http://api:8000/")
    assert api_url() == "http://api:8000"

def test_refresco_por_defecto_y_configurable(monkeypatch):
    monkeypatch.delenv("CCF_UI_REFRESCO_S", raising=False)
    assert ui_refresco_s() == 10
    monkeypatch.setenv("CCF_UI_REFRESCO_S", "5")
    assert ui_refresco_s() == 5
```
- [ ] **Paso 2:** `uv run pytest tests/unit/test_config_ui.py -v` → FALLA (ImportError).
- [ ] **Paso 3:** implementar las dos funciones (mismo estilo que `api_puerto()`), el lanzador, el extra, el script, `.env.example` y la CI.
- [ ] **Paso 4:** `uv run --extra ui pytest -q` y `uv run ruff check .` → todo en verde (394 + 3).
- [ ] **Paso 5:** commit `Fase 5: base de la UI (extra ui, config, ccf-ui, CI)` incluyendo `docs/diseno_ui.md`, ADR 0009 y `docs/plan_fases.md`.

### Tarea 2: Prototipo del zoom del mapa (desechable, decide D14)

**Archivos:** crear `scripts/prototipo_zoom_mapa.py` (NO se sube; borrar al terminar).

- [ ] **Paso 1:** script con 50 puntos falsos que se mueven en cada pasada, dentro de `@st.fragment(run_every=2)`,
  `st.pydeck_chart(..., on_select="rerun", key="mapa")`, capa con `id` fijo e `initial_view_state` constante.
- [ ] **Paso 2 (Álvaro):** `uv run streamlit run scripts/prototipo_zoom_mapa.py`; hacer zoom y paneo y esperar 3-4 refrescos.
  - Si el zoom se mantiene → plan A; la Tarea 6b no se hace.
  - Si se resetea → probar sin `key` y con `initial_view_state` creado una sola vez en `session_state`; si sigue, plan B (Tarea 6b).
- [ ] **Paso 3:** anotar el resultado en `docs/diseno_ui.md` (D14: "verificado: A" o "verificado: B") y borrar el script.

### Tarea 3: Cliente de la API

**Archivos:**
- Crear: `src/ccf/cliente_api.py`
- Test: `tests/unit/test_cliente_api.py`

**Interfaces — produce:**
- `class APINoDisponible(Exception)`: atributo `url: str` (conexión rechazada o timeout).
- `class ErrorAPI(Exception)`: atributos `codigo: int`, `detalle: str` (el `detail` del JSON de FastAPI).
- `class ClienteAPI(url_base: str | None = None, *, http: httpx.Client | None = None, timeout: float = 5.0)`:
  `url_base=None` → `api_url()`. Si se pasa `http`, se usa tal cual (los tests pasan un `TestClient`). Cabecera `User-Agent: ccf-ui`.
  - `salud() -> Salud` (el 503 también devuelve `Salud`, con `estado="error"`).
  - `trenes(segmento: Segmento | None = None, nucleo: str | None = None, retraso_min: int | None = None) -> list[TrenSalida]`
  - `tren(tren_id: str) -> TrenDetalle | None` (404 → `None`).
  - `incidencias(segmento: Segmento | None = None, nucleo: str | None = None, estado: str = "activas") -> list[IncidenciaSalida]`
  - `alertas(estado: str = "activas", severidad_min: Severidad | None = None, limit: int = 500, offset: int = 0) -> Pagina[AlertaSalida]`
  - `umbrales() -> dict[Segmento, UmbralesSalida]`
  - `guardar_umbrales(segmento: Segmento, aviso_min: int, grave_min: int, clave: str) -> UmbralesSalida` (cabecera `X-API-Key`).
  - Cualquier otro código ≥ 400 → `ErrorAPI`. Parámetros `None` no se envían.

- [ ] **Paso 1: tests que fallan.** Contra la API REAL: copiar el patrón de fixtures de `tests/unit/test_api.py`
  (`motor` con `StaticPool`, `app` con reloj fijo, `TestClient`) y crear `ClienteAPI(http=test_client)`.
```python
def test_alertas_de_los_seis_tipos_ida_y_vuelta(cliente_api, motor):
    # una Alerta por cada clase de get_args(get_args(Evidencia)[0]), guardada con upsert
    pagina = cliente_api.alertas(estado="todas")
    assert {a.tipo for a in pagina.items} == set(get_args(TipoAlerta))
    salto = next(a for a in pagina.items if a.tipo == "salto_posicion")
    assert salto.evidencia.distancia_km > 0   # recalculado, no leído del JSON

def test_trenes_con_filtros(cliente_api, motor): ...  # segmento/nucleo/retraso_min llegan como parámetros
def test_tren_inexistente_devuelve_none(cliente_api): assert cliente_api.tren("ld-0-2026-12-03") is None
def test_umbrales_por_segmento(cliente_api): assert set(cliente_api.umbrales()) == {"ld", "cercanias"}
def test_guardar_umbrales_con_clave(cliente_api, monkeypatch): ...  # CCF_API_KEY puesta → devuelve aviso/grave nuevos
@pytest.mark.parametrize("clave_servidor, clave, codigo", [(None, "x", 503), ("buena", "mala", 401)])
def test_guardar_umbrales_errores(...): ...  # with pytest.raises(ErrorAPI) as e: ...; e.value.codigo == codigo
def test_api_caida_lanza_api_no_disponible():
    # httpx.MockTransport cuyo handler lanza httpx.ConnectError → APINoDisponible con .url
def test_salud_503_devuelve_estado_error():  # MockTransport que responde 503 con Salud(estado="error")
```
- [ ] **Paso 2:** `uv run pytest tests/unit/test_cliente_api.py -v` → FALLA (no existe el módulo).
- [ ] **Paso 3:** implementar. Para las alertas (D22): `_validar_alerta(datos: dict) -> AlertaSalida` busca la clase de
  evidencia por `datos["evidencia"]["tipo"]` (mapa construido una vez desde la unión `Evidencia`) y quita de la evidencia
  las claves de `Clase.model_computed_fields` antes de `AlertaSalida.model_validate`.
- [ ] **Paso 4:** tests en verde + ruff.
- [ ] **Paso 5:** commit `Fase 5: cliente tipado de la API`.

### Tarea 4: Lógica pura del panel (mapa y selección)

**Archivos:**
- Crear: `src/ccf/ui/mapa_logica.py`, `src/ccf/ui/estado.py` (ninguno importa streamlit)
- Test: `tests/unit/test_ui_logica.py`

**Interfaces — produce:**
- `mapa_logica`: `Vista = NamedTuple("Vista", [("lat", float), ("lon", float), ("zoom", float)])`;
  `VISTA_ESPANA = Vista(40.0, -3.7, 5.0)`; `COLOR_VERDE`, `COLOR_AMBAR`, `COLOR_ROJO`, `COLOR_GRIS` (RGBA, valores libres);
  `color_retraso(retraso_min: int | None, obsoleto: bool, umbral: UmbralesSalida) -> tuple[int, int, int, int]`;
  `encuadre(trenes: Sequence[TrenSalida]) -> Vista`; `nombre_nucleo(codigo: str) -> str`;
  `nucleos_con_trenes(trenes: Sequence[TrenSalida]) -> list[tuple[str, str]]` (código, nombre; sin repetir; por nombre);
  `filas_trenes(trenes, umbral) -> list[dict]` (claves `id, codigo, lat, lon, color, texto`);
  `filas_incidencias(incidencias: Sequence[IncidenciaSalida]) -> list[dict]` (claves `lat, lon, texto`; solo estaciones con lat/lon).
- `estado`: constantes `PESTANA_LD = "LD/MD"`, `PESTANA_CERCANIAS = "Cercanías"`, claves `CLAVE_PESTANA = "pestana"`,
  `CLAVE_NUCLEO = "nucleo"`, `CLAVE_TREN = "tren_id"`, `CLAVE_ALERTA = "alerta_id"`, `CLAVE_API = "clave_api"`;
  `inicializar(estado: MutableMapping[str, Any]) -> None`; `pestana_de(tren_id: str) -> str`;
  `seleccionar_tren(estado, tren_id: str, nucleo: str | None = None) -> None`; `quitar_tren(estado) -> None`.

- [ ] **Paso 1: tests que fallan**
```python
U = UmbralesSalida(segmento="ld", aviso_min=30, grave_min=60)
@pytest.mark.parametrize("retraso, obsoleto, color", [
    (None, False, COLOR_GRIS), (90, True, COLOR_GRIS), (-3, False, COLOR_VERDE), (29, False, COLOR_VERDE),
    (30, False, COLOR_AMBAR), (59, False, COLOR_AMBAR), (60, False, COLOR_ROJO)])
def test_color_retraso(retraso, obsoleto, color): assert color_retraso(retraso, obsoleto, U) == color

def test_encuadre_vacio_es_espana(): assert encuadre([]) == VISTA_ESPANA
def test_encuadre_centra_y_acerca(): # dos trenes en Madrid (40.40,-3.70) y (40.50,-3.60)
    v = encuadre([...]); assert 40.40 <= v.lat <= 40.50 and -3.70 <= v.lon <= -3.60 and v.zoom > VISTA_ESPANA.zoom
def test_nombre_nucleo(): assert nombre_nucleo("10") == "Madrid"; assert nombre_nucleo("45") == "Núcleo 45"
def test_nucleos_con_trenes_sin_repetir_ni_vacios():  # trenes con núcleo "10", "10", "50", None
    assert nucleos_con_trenes(trenes) == [("50", "Barcelona"), ("10", "Madrid")]
def test_pestana_por_prefijo(): assert pestana_de("ld-1-2026-12-03") == PESTANA_LD; assert pestana_de("cercanias-c1-2026-12-03") == PESTANA_CERCANIAS
def test_seleccionar_tren_fija_pestana_nucleo_y_tren():
    e = {}; inicializar(e); seleccionar_tren(e, "cercanias-x-2026-12-03", nucleo="10")
    assert (e[CLAVE_PESTANA], e[CLAVE_NUCLEO], e[CLAVE_TREN]) == (PESTANA_CERCANIAS, "10", "cercanias-x-2026-12-03")
def test_seleccionar_tren_ld_no_toca_el_nucleo(): ...
```
- [ ] **Paso 2:** ejecutar → FALLA.
- [ ] **Paso 3:** implementar. Encuadre: centro de la caja de los trenes; zoom a partir del lado mayor de la caja, limitado a 5-13;
  un solo tren → zoom 12.
- [ ] **Paso 4:** tests en verde + ruff. **Paso 5:** commit `Fase 5: lógica del mapa y de la selección`.

### Tarea 5: Esqueleto de la app — conexión, salud y barra lateral

**Archivos:**
- Crear: `src/ccf/ui/app.py`, `src/ccf/ui/conexion.py`, `src/ccf/ui/vistas/__init__.py`, `ui/vistas/salud.py`, `ui/vistas/barra_lateral.py`
- Test: `tests/unit/falsos_ui.py` (cliente falso), `tests/unit/test_ui_app.py`

**Interfaces:**
- Consume: `ClienteAPI` y sus errores (Tarea 3); `estado` (Tarea 4); `ui_refresco_s()` (Tarea 1).
- Produce: `conexion.obtener_cliente() -> ClienteAPI` (usa `st.session_state["_cliente_api"]` si existe —inyección de los
  tests—; si no, uno compartido con `st.cache_resource`). `salud.mostrar_salud(cliente) -> bool` (False si la API no responde).
  `barra_lateral.Filtros` (dataclass: `retraso_min: int | None`, `mostrar_info: bool`) y
  `barra_lateral.mostrar_barra_lateral(cliente) -> Filtros`. `tests/unit/falsos_ui.py`: `ClienteFalso` con la misma
  interfaz que `ClienteAPI`, datos en atributos (`trenes_por_segmento`, `alertas_lista`, `umbrales_dict`, `caida: bool`…)
  y registro de llamadas (`llamadas: list[tuple]`).

- [ ] **Paso 1: tests que fallan** (`AppTest.from_file("src/ccf/ui/app.py")`, `pytest.importorskip("streamlit")`;
  `at.session_state["_cliente_api"] = ClienteFalso(...)` antes de `at.run()`):
```python
def test_arranca_sin_errores(): at.run(); assert not at.exception
def test_salud_ok_muestra_antiguedad(): ...  # algún texto contiene "hace 8 s"
def test_api_caida_avisa_y_la_barra_sigue(): # caida=True → at.error no vacío; at.sidebar.number_input existe
def test_umbrales_sin_clave_boton_deshabilitado(): ...
def test_umbrales_401_muestra_clave_incorrecta(): # guardar lanza ErrorAPI(401,…) → mensaje con "clave"
def test_umbrales_grave_menor_que_aviso_no_llama_a_la_api(): ...  # ninguna llamada "guardar_umbrales"
def test_umbrales_ok_llama_con_la_clave(): ...  # llamadas contiene ("guardar_umbrales","ld",30,60,"secreta")
```
- [ ] **Paso 2:** ejecutar → FALLA.
- [ ] **Paso 3:** implementar según §5.9-5.10 del diseño. Barra lateral fuera de fragmentos (D5); salud dentro de un
  `@st.fragment(run_every=ui_refresco_s())`. Ningún mensaje de error muestra la clave.
- [ ] **Paso 4:** verde + ruff. Probar a mano `uv run ccf-ui` contra `uv run ccf-api`. **Paso 5:** commit `Fase 5: esqueleto del panel, salud y umbrales`.

### Tarea 6: Pestaña LD/MD — mapa, tablas e incidencias

**Archivos:**
- Crear: `ui/vistas/pestana.py`, `ui/vistas/mapa.py`, `ui/vistas/tablas.py`; modificar `ui/app.py` (pestañas)
- Test: `tests/unit/test_ui_app.py`, `tests/unit/test_ui_logica.py`

**Interfaces — produce:**
- `pestana.mostrar_pestana(cliente: ClienteAPI, segmento: Segmento, filtros: Filtros) -> None` (un fragmento con refresco).
- `mapa.mostrar_mapa(trenes, incidencias, umbral: UmbralesSalida, vista: Vista, tren_id: str | None) -> None`: capas con
  `id` fijo `"trenes"`, `"seleccionado"`, `"incidencias"`; `on_select=al_elegir_en_mapa`, `selection_mode="single-object"`.
- `mapa.al_elegir_en_mapa(estado: MutableMapping, evento: dict) -> None`: si `evento["selection"]["objects"]["trenes"]`
  trae un objeto, `seleccionar_tren(estado, obj["id"])` (función pura, se prueba sin Streamlit).
- `tablas.tabla_retrasos(trenes) -> None` (fila seleccionada → `seleccionar_tren`), `tablas.tabla_incidencias(incidencias) -> None`.

- [ ] **Paso 1: tests que fallan**
```python
def test_pestanas_perezosas_solo_piden_el_segmento_visible(): # tras run(): llamadas a trenes solo con segmento="ld"
def test_filtro_retraso_llega_a_la_api(): # number_input=20 → llamada trenes(..., retraso_min=20); 0 → retraso_min None
def test_red_vacia_sin_errores(): # sin trenes ni incidencias → no exception, mensaje "No hay trenes"
def test_al_elegir_en_mapa_selecciona_el_tren():  # en test_ui_logica: evento falso con objects.trenes[0].id
def test_al_elegir_en_mapa_sin_objeto_no_cambia_nada(): ...
```
- [ ] **Paso 2:** FALLA. **Paso 3:** implementar §5.4-5.5 y §5.7 (LD: `VISTA_ESPANA`; pestañas con
  `key=CLAVE_PESTANA, on_change="rerun"` y contenido solo si `.open`). **Paso 4:** verde + ruff + prueba a mano.
- [ ] **Paso 5:** commit `Fase 5: pestaña LD/MD con mapa y tablas`.

### Tarea 6b (solo si la Tarea 2 dio plan B): interruptor "Mapa en directo"
- Toggle `"Mapa en directo"` (encendido por defecto) en la pestaña; apagado, el mapa se dibuja fuera del fragmento y no se refresca.
- Test: con el toggle apagado y dos `at.run()`, el resto se refresca (nuevas llamadas a `alertas`) y el mapa no cambia de datos.
- Commit `Fase 5: interruptor de mapa en directo`.

### Tarea 7: Pestaña Cercanías — selector de núcleo

**Archivos:** modificar `ui/vistas/pestana.py`; test `tests/unit/test_ui_app.py`.

**Interfaces — consume:** `nucleos_con_trenes`, `encuadre`, `CLAVE_NUCLEO` (Tarea 4); `mostrar_pestana` (Tarea 6).

- [ ] **Paso 1: tests que fallan**
```python
def test_selector_con_los_nucleos_que_tienen_trenes(): # opciones == ["Todos", "Barcelona", "Madrid"]
def test_elegir_nucleo_filtra_incidencias_y_trenes(): # llamadas con nucleo="10"
def test_nucleo_sin_trenes_vuelve_a_todos():  # session_state nucleo="50" pero ya no hay trenes de "50" → no exception, "Todos"
```
- [ ] **Paso 2:** FALLA. **Paso 3:** implementar D10/D11 (el selector usa `CLAVE_NUCLEO`; si el valor guardado no está entre
  las opciones, se pone a `None` ANTES de crear el widget). **Paso 4:** verde + ruff. **Paso 5:** commit `Fase 5: Cercanías por núcleo`.

### Tarea 8: Panel lateral del tren

**Archivos:** crear `ui/vistas/panel_tren.py`; modificar `ui/vistas/pestana.py` (columna lateral); test `tests/unit/test_ui_app.py`.

**Interfaces — produce:** `panel_tren.mostrar_panel_tren(cliente: ClienteAPI, alertas: Sequence[AlertaSalida]) -> None`
(lee `CLAVE_TREN`; sin tren → texto de ayuda "Haz clic en un tren del mapa").

- [ ] **Paso 1: tests que fallan**
```python
def test_panel_muestra_el_detalle(): # session_state tren_id puesto → textos con origen→destino, retraso, fuentes ("radar")
def test_panel_lista_las_alertas_del_tren(): ...  # solo las alertas cuyo trenes contiene el id
def test_tren_que_ya_no_circula(): # cliente.tren devuelve None → texto "ya no está en circulación" y botón que quita la selección
def test_panel_aparece_aunque_el_filtro_oculte_el_tren(): ...
```
- [ ] **Paso 2:** FALLA. **Paso 3:** implementar §5.6 (D15). **Paso 4:** verde + ruff. **Paso 5:** commit `Fase 5: panel lateral del tren`.

### Tarea 9: Zona de alertas con detalle y salto al tren

**Archivos:** crear `ui/vistas/alertas.py`; modificar `ui/app.py`; tests `tests/unit/test_ui_app.py`, `tests/unit/test_ui_logica.py`.

**Interfaces — produce:**
- `alertas.mostrar_alertas(cliente: ClienteAPI, mostrar_info: bool) -> None` (fragmento con refresco; `GET /alertas` una vez).
- `alertas.filtrar_alertas(alertas: Sequence[AlertaSalida], mostrar_info: bool) -> list[AlertaSalida]` (pura).
- `alertas.ir_al_tren(estado: MutableMapping, tren_id: str) -> None`: callback del botón (`on_click`): `seleccionar_tren`.
  Va en un callback porque la clave de las pestañas no se puede cambiar después de crear el widget en la misma pasada;
  tras el callback, Streamlit vuelve a ejecutar la app entera.

- [ ] **Paso 1: tests que fallan**
```python
def test_filtrar_alertas_oculta_info(): ...  # info fuera con mostrar_info=False; dentro con True
def test_aviso_si_hay_mas_de_500(): # Pagina(total=600, limit=500, …) → at.warning no vacío
def test_detalle_de_alerta_con_evidencia(): # session_state alerta_id puesto → textos con "34" y "30" de una EvidenciaRetraso
def test_boton_ver_en_el_mapa_salta_a_cercanias():
    # alerta segmento=None con trenes ["ld-1-…", "cercanias-c-…"]; elegir el de Cercanías en el desplegable y pulsar
    # → session_state pestana == "Cercanías" y tren_id == "cercanias-c-…"
def test_alerta_sin_trenes_no_tiene_boton(): ...
```
- [ ] **Paso 2:** FALLA. **Paso 3:** implementar §5.8 (D17-D19). La fila seleccionada (`st.dataframe(on_select=…)`) se
  copia a `CLAVE_ALERTA`. **Paso 4:** verde + ruff. **Paso 5:** commit `Fase 5: zona de alertas con salto al tren`.

### Tarea 10: Documentación y prueba con datos reales

**Archivos:** modificar `README.md` (cómo arrancar los tres procesos), `ESTADO.md`, `docs/plan_fases.md` (fase 5 ✅ si se cumple).

- [ ] **Paso 1:** `uv run --extra ui pytest -q` y `uv run ruff check .` → todo verde; anotar el número de tests.
- [ ] **Paso 2 (Álvaro):** con `uv run ccf-sondeo`, `uv run ccf-api` y `uv run ccf-ui`, comprobar durante unos minutos el
  criterio de §7 del diseño: refresco solo, zoom y selección se mantienen, clic en tren, salto desde alerta, PUT 200/401.
- [ ] **Paso 3:** apuntar en `ESTADO.md` lo que haya salido (y fallos a "No repetir"); commit `Fase 5: UI v1 cerrada` + push.
- [ ] **Paso 4:** protocolo de cierre de fase (plan_fases): mensaje de arranque de la fase 6.

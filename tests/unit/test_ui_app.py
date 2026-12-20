"""Tests de la app Streamlit (esqueleto: salud y barra lateral) con `streamlit.testing.v1.AppTest`.

`AppTest` ejecuta el script de la app en memoria, sin navegador ni servidor, y deja leer y manejar
los widgets. El cliente de la API se sustituye por `ClienteFalso` metiéndolo en `session_state`.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("streamlit")  # sin el extra `ui` estos tests se saltan

# pytest pone tests/unit en sys.path (no hay __init__.py), así que el módulo se importa por su nombre.
from falsos_ui import ClienteFalso, alerta_falsa, detalle_falso, incidencia_falsa, tren_falso  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from ccf.api.esquemas import ObservacionSalida, Salud  # noqa: E402
from ccf.cliente_api import ErrorAPI, RespuestaInesperada  # noqa: E402
from ccf.detection.modelos import EvidenciaRetraso  # noqa: E402
from ccf.ui.estado import (  # noqa: E402
    CLAVE_ALERTA,
    CLAVE_NUCLEO,
    CLAVE_PESTANA,
    CLAVE_TREN,
    PESTANA_CERCANIAS,
    PESTANA_LD,
)
from ccf.ui.mapa_logica import VISTA_ESPANA  # noqa: E402
from ccf.ui.vistas.panel_tren import antiguedad_texto, hora_local  # noqa: E402
from ccf.ui.vistas.pestana import vista_del_mapa  # noqa: E402

# Ruta absoluta: los tests funcionan desde cualquier directorio de trabajo.
RUTA_APP = str(Path(__file__).resolve().parents[2] / "src/ccf/ui/app.py")


def _app(cliente: ClienteFalso) -> AppTest:
    at = AppTest.from_file(RUTA_APP, default_timeout=10)
    at.session_state["_cliente_api"] = cliente  # inyección: conexion.obtener_cliente() la respeta
    return at


def _textos(at: AppTest) -> str:
    """Todo el texto visible (markdown, avisos, errores), para buscar frases."""
    elementos = [*at.markdown, *at.error, *at.warning, *at.sidebar.markdown, *at.sidebar.error, *at.sidebar.warning]
    return "\n".join(str(e.value) for e in elementos)


def test_arranca_sin_errores():
    at = _app(ClienteFalso()).run()
    assert not at.exception


def test_salud_ok_muestra_antiguedad():
    at = _app(ClienteFalso()).run()
    assert "hace 8 s" in _textos(at)


def test_salud_sin_datos_y_datos_antiguos():
    at = _app(ClienteFalso(salud_respuesta=Salud(estado="sin_datos"))).run()
    assert "aún no ha escrito" in _textos(at)
    at = _app(ClienteFalso(salud_respuesta=Salud(estado="datos_antiguos", antiguedad_s=900.0))).run()
    assert "antiguos" in _textos(at)


def test_api_caida_avisa_y_la_barra_sigue():
    at = _app(ClienteFalso(caida=True)).run()
    assert not at.exception
    assert at.error  # aviso de API caída con la URL
    assert "api-falsa" in str(at.error[0].value)
    assert len(at.sidebar.number_input) >= 1  # el filtro de retraso sigue ahí


def test_umbrales_solo_lectura_sin_clave():
    """Fase 11: la barra lateral enseña los umbrales vigentes y ya no pide la clave de la API."""
    at = _app(ClienteFalso()).run()
    assert not at.exception
    assert not at.sidebar.text_input  # ni campo de clave
    assert not at.sidebar.button  # ni botón de guardar
    textos = "\n".join(str(e.value) for e in [*at.sidebar.markdown, *at.sidebar.caption])
    assert "aviso 30 · grave 60 min" in textos and "por defecto" in textos


def test_umbrales_con_la_api_caida_avisan_sin_romper():
    at = _app(ClienteFalso(caida=True)).run()
    assert not at.exception
    assert any("umbrales" in str(w.value) for w in at.sidebar.warning)


# --- Pestañas LD/MD y Cercanías (mapa y tablas) ---------------------------------------------------------


def _llamadas(cliente: ClienteFalso, metodo: str) -> list[tuple]:
    return [llamada for llamada in cliente.llamadas if llamada[0] == metodo]


def test_pestanas_perezosas_solo_piden_el_segmento_visible():
    cliente = ClienteFalso()
    at = _app(cliente).run()
    assert not at.exception
    assert _llamadas(cliente, "trenes")  # la pestaña LD/MD pide sus trenes...
    assert {llamada[1] for llamada in _llamadas(cliente, "trenes")} == {"ld"}  # ...y solo los de LD
    assert {llamada[1] for llamada in _llamadas(cliente, "incidencias")} == {"ld"}


def test_pestana_cercanias_pide_solo_cercanias():
    cliente = ClienteFalso()
    at = _app(cliente)
    at.session_state[CLAVE_PESTANA] = PESTANA_CERCANIAS  # lo mismo que haría un salto desde una alerta
    at.run()
    assert not at.exception
    assert {llamada[1] for llamada in _llamadas(cliente, "trenes")} == {"cercanias"}


def test_filtro_retraso_llega_a_la_api():
    cliente = ClienteFalso()
    at = _app(cliente).run()
    assert _llamadas(cliente, "trenes")[-1] == ("trenes", "ld", None, None)  # 0 = sin filtro = None
    at.sidebar.number_input[0].set_value(20).run()
    assert _llamadas(cliente, "trenes")[-1] == ("trenes", "ld", None, 20)
    at.sidebar.number_input[0].set_value(0).run()
    assert _llamadas(cliente, "trenes")[-1] == ("trenes", "ld", None, None)


def test_red_vacia_sin_errores():
    at = _app(ClienteFalso()).run()
    assert not at.exception
    assert any("No hay trenes" in str(e.value) for e in at.info)


def test_con_datos_hay_tablas_y_sin_errores():
    cliente = ClienteFalso(
        trenes_por_segmento={"ld": [tren_falso("1", retraso=5), tren_falso("2", retraso=40)], "cercanias": []},
        incidencias_lista=[incidencia_falsa()],
    )
    at = _app(cliente).run()
    assert not at.exception
    assert not at.info  # con trenes no sale el aviso de red vacía
    assert len(at.dataframe) == 2  # tabla de retrasos y tabla de incidencias
    retrasos = at.dataframe[0].value
    assert list(retrasos["Retraso (min)"]) == [40, 5]  # ordenada por retraso, de más a menos


def test_pestana_con_api_caida_no_se_rompe():
    cliente = ClienteFalso(caida=True)
    at = _app(cliente).run()
    assert not at.exception
    assert len(at.error) >= 2  # el indicador de salud y la pestaña avisan por separado
    assert any("trenes" in str(e.value).lower() for e in at.error)


def test_pestana_con_error_de_la_api_no_se_rompe():
    class ClienteConError(ClienteFalso):
        def trenes(self, segmento=None, nucleo=None, retraso_min=None):
            raise ErrorAPI(500, "fallo interno")

    at = _app(ClienteConError()).run()
    assert not at.exception
    assert any("500" in str(e.value) for e in at.error)


# --- Cercanías: selector de núcleo ------------------------------------------------------------------------


class ClienteConFiltroDeNucleo(ClienteFalso):
    """Como la API real: `trenes(nucleo=...)` devuelve solo los trenes de ese núcleo."""

    def trenes(self, segmento=None, nucleo=None, retraso_min=None):
        trenes = super().trenes(segmento, nucleo, retraso_min)
        return [t for t in trenes if nucleo is None or t.nucleo == nucleo]


def _cliente_cercanias() -> ClienteConFiltroDeNucleo:
    """Dos núcleos con trenes (valores como los devuelve la API: ya traducidos) y una incidencia de cada uno."""
    return ClienteConFiltroDeNucleo(
        trenes_por_segmento={
            "ld": [],
            "cercanias": [
                tren_falso("1", "cercanias", lat=40.4, lon=-3.7, nucleo="Madrid"),
                tren_falso("2", "cercanias", lat=41.4, lon=2.17, nucleo="Barcelona"),
                tren_falso("3", "cercanias", lat=41.5, lon=2.2, nucleo="Barcelona"),
            ],
        },
        incidencias_lista=[
            incidencia_falsa("i-mad", "cercanias", nucleo="madrid", titulo="Avería en Madrid"),
            incidencia_falsa("i-bcn", "cercanias", nucleo="barcelona", titulo="Corte en Barcelona"),
        ],
    )


def _app_cercanias(cliente: ClienteFalso, **estado) -> AppTest:
    at = _app(cliente)
    at.session_state[CLAVE_PESTANA] = PESTANA_CERCANIAS
    for clave, valor in estado.items():
        at.session_state[clave] = valor
    return at


def test_selector_con_los_nucleos_que_tienen_trenes():
    at = _app_cercanias(_cliente_cercanias()).run()
    assert not at.exception
    assert at.selectbox[0].options == ["Todos", "Barcelona", "Madrid"]
    assert at.selectbox[0].value is None  # "Todos" <-> None


def test_ld_no_tiene_selector_de_nucleo():
    at = _app(_cliente_cercanias()).run()
    assert not at.selectbox


def test_elegir_nucleo_filtra_incidencias_y_trenes():
    cliente = _cliente_cercanias()
    at = _app_cercanias(cliente).run()
    assert len(at.dataframe[0].value) == 3  # "Todos": los tres trenes
    at.selectbox[0].select("Madrid").run()
    assert not at.exception
    assert _llamadas(cliente, "trenes")[-1] == ("trenes", "cercanias", "Madrid", None)  # el valor crudo de la API
    assert list(at.dataframe[0].value["Código"]) == ["1"]  # solo el tren de Madrid
    assert "Avería en Madrid" in str(at.dataframe[1].value) and "Corte en Barcelona" not in str(at.dataframe[1].value)
    assert at.selectbox[0].options == ["Todos", "Barcelona", "Madrid"]  # el selector no pierde núcleos al elegir
    at.selectbox[0].select(None).run()  # volver a "Todos"
    assert len(at.dataframe[0].value) == 3


def test_nucleo_sin_trenes_vuelve_a_todos():
    cliente = _cliente_cercanias()
    at = _app_cercanias(cliente, **{CLAVE_NUCLEO: "50"}).run()  # núcleo guardado que ya no tiene trenes
    assert not at.exception  # sin el reinicio previo, Streamlit lanzaría una excepción
    assert at.session_state[CLAVE_NUCLEO] is None
    assert at.selectbox[0].value is None
    assert len(at.dataframe[0].value) == 3


# --- Panel lateral del tren -------------------------------------------------------------------------------

ID_TREN = "ld-1-2026-12-03"


def _textos_panel(at: AppTest) -> str:
    """Texto visible del panel: markdown, cifras (`st.metric`), avisos y pies (`st.caption`), que `_textos` no incluye."""
    elementos = [*at.markdown, *at.metric, *at.caption, *at.error, *at.warning, *at.info]
    return "\n".join(str(e.value) for e in elementos)


def _cliente_con_detalle(**extra) -> ClienteFalso:
    """Un tren de LD con retraso, su detalle y una alerta suya más otra de un tren distinto."""
    ahora = datetime.now(UTC)
    detalle = detalle_falso(
        "1", retraso=12, retraso_proyectado_min=20, velocidad_kmh=180, proxima_estacion_nombre="Córdoba",
        proxima_llegada=datetime(2026, 12, 3, 12, 0, tzinfo=UTC),  # 13:00 en Madrid (invierno: UTC+1)
        ts_posicion=ahora - timedelta(seconds=30), posicion_estimada=True,
        observaciones=[
            ObservacionSalida(fuente="radar", retraso_min=12, posicion_estimada=True, ts_fuente=ahora, ts_ingesta=ahora),
            ObservacionSalida(fuente="trenalia", retraso_min=None, ts_fuente=ahora, ts_ingesta=ahora),
        ],
    )
    return ClienteFalso(
        trenes_por_segmento={"ld": [tren_falso("1", retraso=12)], "cercanias": []},
        detalles={ID_TREN: detalle},
        alertas_lista=[
            alerta_falsa("a-mia", trenes=(ID_TREN,), titulo="Retraso de este tren"),
            alerta_falsa("a-otra", trenes=("ld-9-2026-12-03",), titulo="Retraso de otro tren"),
        ],
        **extra,
    )


def test_sin_tren_seleccionado_el_panel_da_la_ayuda():
    at = _app(_cliente_con_detalle()).run()
    assert not at.exception
    assert "Haz clic en un tren del mapa" in _textos_panel(at)


def test_panel_muestra_el_detalle():
    cliente = _cliente_con_detalle()
    at = _app(cliente)
    at.session_state[CLAVE_TREN] = ID_TREN
    at.run()
    assert not at.exception
    texto = _textos_panel(at)
    assert "Madrid → Sevilla" in texto
    assert "Córdoba" in texto and "13:00" in texto  # próxima estación y su hora, en hora de Madrid
    cifras = {m.label: m.value for m in at.metric}  # retraso actual y proyectado: número solo, unidad en la etiqueta
    assert cifras["Retraso (min)"] == "12" and cifras["Proyectado (min)"] == "20"
    assert "180 km/h" in texto
    assert "hace 30 s" in texto or "hace 31 s" in texto  # antigüedad del dato
    assert "estimada" in texto
    assert "radar" in texto and "trenalia" in texto  # lo que dice cada fuente
    assert "None" not in texto  # los datos que faltan salen como "—"
    assert ("tren", ID_TREN) in cliente.llamadas


def test_panel_lista_las_alertas_del_tren():
    at = _app(_cliente_con_detalle())
    at.session_state[CLAVE_TREN] = ID_TREN
    at.run()
    texto = _textos_panel(at)
    assert "Retraso de este tren" in texto
    assert "Retraso de otro tren" not in texto  # solo las alertas cuyo `trenes` contiene el id


def test_tren_que_ya_no_circula():
    at = _app(_cliente_con_detalle())
    at.session_state[CLAVE_TREN] = "ld-77-2026-12-03"  # el cliente falso devuelve None (404)
    at.run()
    assert not at.exception
    assert "ya no está en circulación" in _textos_panel(at)
    [boton] = [b for b in at.button if b.label == "Quitar selección"]
    boton.click().run()
    assert at.session_state[CLAVE_TREN] is None
    assert "Haz clic en un tren del mapa" in _textos_panel(at)


def test_quitar_seleccion_desde_el_detalle():
    at = _app(_cliente_con_detalle())
    at.session_state[CLAVE_TREN] = ID_TREN
    at.run()
    [b for b in at.button if b.label == "Quitar selección"][0].click().run()
    assert at.session_state[CLAVE_TREN] is None


def test_panel_aparece_aunque_el_filtro_oculte_el_tren():
    cliente = _cliente_con_detalle()  # el tren va con 12 min de retraso
    at = _app(cliente)
    at.session_state[CLAVE_TREN] = ID_TREN
    at.run()
    at.sidebar.number_input[0].set_value(50).run()  # filtro "retraso >= 50": el tren ya no está en la lista
    assert not at.exception
    assert "Madrid → Sevilla" in _textos_panel(at)


def test_tren_del_otro_segmento_no_sale_en_el_panel():
    cliente = _cliente_con_detalle()
    cliente.detalles["cercanias-5-2026-12-03"] = detalle_falso("5", "cercanias", nucleo="Madrid")
    at = _app(cliente)  # pestaña LD abierta, tren de Cercanías seleccionado
    at.session_state[CLAVE_TREN] = "cercanias-5-2026-12-03"
    at.run()
    assert not at.exception
    # Antes (fase 7) el panel de LD lo enseñaba; desde la fase 11 cada pestaña solo enseña trenes de su red.
    assert "Haz clic en un tren del mapa" in _textos_panel(at)


def test_si_fallan_las_alertas_el_panel_sigue_con_una_nota():
    at = _app(_cliente_con_detalle(error_alertas=ErrorAPI(500, "fallo")))
    at.session_state[CLAVE_TREN] = ID_TREN
    at.run()
    assert not at.exception
    texto = _textos_panel(at)
    assert "Madrid → Sevilla" in texto  # el detalle no se pierde
    assert "alertas" in texto.lower() and "no se pudieron" in texto.lower()


def test_panel_con_la_api_caida_no_se_rompe():
    class ClienteSinDetalle(ClienteFalso):
        def tren(self, tren_id):
            raise ErrorAPI(500, "fallo")

    cliente = ClienteSinDetalle(trenes_por_segmento={"ld": [tren_falso("1")], "cercanias": []})
    at = _app(cliente)
    at.session_state[CLAVE_TREN] = ID_TREN
    at.run()
    assert not at.exception
    assert any("500" in str(e.value) for e in at.error)


def test_formato_de_horas_y_antiguedad():
    ahora = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    assert hora_local(datetime(2026, 12, 3, 12, 5, tzinfo=UTC)) == "13:05"  # invierno: UTC+1
    assert hora_local(datetime(2026, 7, 3, 12, 5, tzinfo=UTC)) == "14:05"  # verano: UTC+2
    assert hora_local(None) == "—"
    assert antiguedad_texto(ahora - timedelta(seconds=45), ahora) == "hace 45 s"
    assert antiguedad_texto(ahora - timedelta(minutes=7, seconds=10), ahora) == "hace 7 min"
    assert antiguedad_texto(ahora + timedelta(seconds=3), ahora) == "hace 0 s"  # reloj adelantado: no negativo


# --- Zona de alertas (tarea 9) -------------------------------------------------------------------

LD_1 = "ld-1-2026-12-03"
CERC_C = "cercanias-c-2026-12-03"


def _textos_alertas(at: AppTest) -> str:
    return "\n".join(str(e.value) for e in [*at.markdown, *at.caption, *at.warning, *at.error, *at.subheader])


def test_alertas_pide_la_api_una_vez_con_todas_las_severidades():
    cliente = ClienteFalso(alertas_lista=[alerta_falsa("a1"), alerta_falsa("a2", severidad="info")])
    at = _app(cliente).run()
    assert not at.exception
    # Una petición de la pestaña (panel del tren) y UNA de la zona de alertas, con limit 500 y sin filtro de severidad.
    assert _llamadas(cliente, "alertas") == [("alertas", "activas", None, 500, 0)] * 2
    assert len(at.dataframe) >= 1
    tabla = next(d for d in at.dataframe if "Título" in d.value.columns)
    assert list(tabla.value["Título"]) == ["Retraso de 35 min"]  # la de info queda fuera por defecto
    assert list(tabla.value["Red"]) == ["LD/MD"]  # etiqueta legible, no el valor interno "ld"


def test_aviso_si_hay_mas_de_500():
    cliente = ClienteFalso(alertas_lista=[alerta_falsa("a1")], alertas_total=600)
    at = _app(cliente).run()
    assert at.warning
    assert "600" in "\n".join(str(w.value) for w in at.warning)


def test_alertas_con_la_api_caida_o_con_error_no_rompen():
    for cliente in (ClienteFalso(caida=True), ClienteFalso(error_alertas=ErrorAPI(500, "x"))):
        at = _app(cliente).run()
        assert not at.exception


def test_detalle_de_alerta_con_evidencia():
    ts = datetime(2026, 12, 3, tzinfo=UTC)
    evidencia = EvidenciaRetraso(tren_id=LD_1, retraso_min=34, ts=ts, aviso_min=30, grave_min=60)
    cliente = ClienteFalso(alertas_lista=[alerta_falsa("a1", evidencia=evidencia, severidad="grave")])
    at = _app(cliente)
    at.session_state[CLAVE_ALERTA] = "a1"
    at.run()
    assert not at.exception
    texto = _textos_alertas(at)
    assert "34" in texto and "30" in texto
    assert "None" not in texto


def test_alerta_elegida_que_ya_no_esta_activa_no_rompe():
    at = _app(ClienteFalso(alertas_lista=[alerta_falsa("a1")]))
    at.session_state[CLAVE_ALERTA] = "ya-cerrada"
    at.run()
    assert not at.exception
    assert "ya no está activa" in _textos_alertas(at)


def _alerta_mixta() -> ClienteFalso:
    alerta = alerta_falsa("a1", trenes=(LD_1, CERC_C), segmento=None, nucleo="Madrid", titulo="Fallo de fuente")
    # Trenes de Cercanías de dos núcleos: el selector debe quedar en el de la alerta (Ruling 2, de punta a punta).
    cercanias = [
        tren_falso("c", "cercanias", lat=40.4, lon=-3.7, nucleo="Madrid"),
        tren_falso("d", "cercanias", lat=41.4, lon=2.17, nucleo="Barcelona"),
    ]
    return ClienteConFiltroDeNucleo(alertas_lista=[alerta], trenes_por_segmento={"ld": [], "cercanias": cercanias})


def test_boton_ver_en_el_mapa_salta_a_cercanias():
    at = _app(_alerta_mixta())
    at.session_state[CLAVE_ALERTA] = "a1"
    at.run()
    assert at.session_state[CLAVE_PESTANA] == PESTANA_LD
    at.selectbox(key="tren_de_la_alerta-a1").select(CERC_C)
    at.button(key="ver_en_el_mapa").click().run()
    assert not at.exception
    assert at.session_state[CLAVE_PESTANA] == PESTANA_CERCANIAS
    assert at.session_state[CLAVE_TREN] == CERC_C
    assert at.session_state[CLAVE_NUCLEO] == "Madrid"
    assert at.selectbox(key="_selector_nucleo").value == "Madrid"  # y el selector lo recoge al abrir Cercanías
    assert "_salto_pendiente" not in at.session_state  # el aviso se consume: no hay bucle de re-ejecuciones


def test_alerta_con_un_solo_tren_solo_tiene_boton():
    at = _app(ClienteFalso(alertas_lista=[alerta_falsa("a1", trenes=(LD_1,))]))
    at.session_state[CLAVE_ALERTA] = "a1"
    at.run()
    assert not [s for s in at.selectbox if s.key and s.key.startswith("tren_de_la_alerta")]
    at.button(key="ver_en_el_mapa").click().run()
    assert at.session_state[CLAVE_TREN] == LD_1
    assert at.session_state[CLAVE_PESTANA] == PESTANA_LD


def test_alerta_sin_trenes_no_tiene_boton():
    at = _app(ClienteFalso(alertas_lista=[alerta_falsa("a1", trenes=())]))
    at.session_state[CLAVE_ALERTA] = "a1"
    at.run()
    assert not at.exception
    assert not [b for b in at.button if b.key == "ver_en_el_mapa"]


# --- Correcciones de la revisión final ----------------------------------------------------------------------


def _vista_inicial(at: AppTest) -> dict:
    """`initialViewState` que recibe el frontend del mapa (lo que compara en profundidad entre refrescos)."""
    return json.loads(at.get("deck_gl_json_chart")[0].proto.json)["initialViewState"]


def test_zoom_estable_en_cercanias_con_nucleo_aunque_los_trenes_se_muevan():
    """C1: con núcleo, el encuadre se calcula UNA vez por clave de mapa; si no, cada refresco cambiaría la vista."""
    cliente = _cliente_cercanias()
    at = _app_cercanias(cliente).run()
    at.selectbox[0].select("Barcelona").run()
    antes = _vista_inicial(at)
    # Un tren se mueve (lo bastante para que `encuadre` daría otro centro y otro zoom) y llega el refresco.
    cliente.trenes_por_segmento["cercanias"][1] = tren_falso("2", "cercanias", lat=41.9, lon=2.9, nucleo="Barcelona")
    at.run()
    assert not at.exception
    assert _vista_inicial(at) == antes


def test_cambiar_de_nucleo_cambia_la_vista_y_la_clave_del_mapa():
    at = _app_cercanias(_cliente_cercanias()).run()
    at.selectbox[0].select("Barcelona").run()
    barcelona = _vista_inicial(at)
    at.selectbox[0].select("Madrid").run()
    assert _vista_inicial(at) != barcelona  # otro núcleo: la cámara salta a su encuadre
    assert abs(_vista_inicial(at)["latitude"] - 40.4) < 0.01


def test_vista_se_recalcula_si_primero_no_habia_trenes_del_nucleo():
    """Si la vista guardada era España porque (con el filtro de retraso) no había trenes, al haberlos se encuadra."""
    estado: dict = {}
    madrid = [tren_falso("1", "cercanias", lat=40.4, lon=-3.7, nucleo="Madrid")]
    assert vista_del_mapa(estado, "mapa-cercanias-Madrid", [], "Madrid") == VISTA_ESPANA
    assert vista_del_mapa(estado, "mapa-cercanias-Madrid", madrid, "Madrid").zoom == 12.0
    # Ya encuadrada: otro movimiento de los trenes no la cambia mientras la clave sea la misma.
    movidos = [tren_falso("1", "cercanias", lat=41.0, lon=-3.0, nucleo="Madrid")]
    assert vista_del_mapa(estado, "mapa-cercanias-Madrid", movidos, "Madrid") == vista_del_mapa(
        estado, "mapa-cercanias-Madrid", madrid, "Madrid"
    )
    assert vista_del_mapa(estado, "mapa-cercanias-todos", movidos, None) == VISTA_ESPANA


def test_el_nucleo_sobrevive_a_ir_a_ld_y_volver():
    """I1: el widget del selector se borra al cerrarse la pestaña; el núcleo debe sobrevivir en CLAVE_NUCLEO."""
    at = _app_cercanias(_cliente_cercanias()).run()
    at.selectbox[0].select("Madrid").run()
    assert at.session_state[CLAVE_NUCLEO] == "Madrid"
    at.session_state[CLAVE_PESTANA] = PESTANA_LD
    at.run()
    assert at.session_state[CLAVE_NUCLEO] == "Madrid"
    at.session_state[CLAVE_PESTANA] = PESTANA_CERCANIAS
    at.run()
    assert not at.exception
    assert at.selectbox[0].value == "Madrid"
    assert list(at.dataframe[0].value["Código"]) == ["1"]


def test_la_app_no_lanza_si_las_alertas_son_inesperadas():
    class ClienteAlertasRaras(ClienteFalso):
        def alertas(self, *args, **kwargs):
            raise RespuestaInesperada(200, "respuesta inesperada")

    at = _app(ClienteAlertasRaras()).run()
    assert not at.exception


def test_la_app_no_lanza_si_los_trenes_son_inesperados():
    class ClienteTrenesRaros(ClienteFalso):
        def trenes(self, *args, **kwargs):
            raise RespuestaInesperada(200, "respuesta inesperada")

    at = _app(ClienteTrenesRaros()).run()
    assert not at.exception
    assert any("error" in str(e.value) for e in at.error)


def test_recuperacion_tras_una_caida_de_la_api():
    """M7: tras una caída y la vuelta de la API, el siguiente refresco muestra los datos sin errores."""
    cliente = _cliente_cercanias()
    cliente.caida = True
    at = _app_cercanias(cliente).run()
    assert not at.exception and at.error
    cliente.caida = False
    at.run()
    assert not at.exception
    assert not at.error
    assert len(at.dataframe[0].value) == 3


def test_tablas_retraso_entero_sin_none_destino_y_hora_de_madrid():
    """M3, M4 y M5: retraso entero con hueco, destino que falta como '—' y hora de incidencia en Madrid."""
    cliente = ClienteFalso(
        trenes_por_segmento={
            "ld": [
                tren_falso("1", retraso=12, destino_nombre=None),
                tren_falso("2", retraso=None),
            ],
            "cercanias": [],
        },
        incidencias_lista=[incidencia_falsa("i1", "ld")],  # inicio None -> `primera_vez_vista` 12:00 UTC = 13:00 Madrid
    )
    at = _app(cliente).run()
    assert not at.exception
    trenes = at.dataframe[0].value
    assert trenes["Origen → destino"][0] == "Madrid → —"
    assert trenes["Retraso (min)"][0] == 12 and pd.isna(trenes["Retraso (min)"][1])
    assert str(trenes["Retraso (min)"].dtype) == "Int64"
    assert at.dataframe[1].value["Desde"][0] == "03/12 13:00"


def test_tren_de_ld_no_sale_en_el_panel_de_cercanias():
    """Fallo visto en la fase 11: al pasar de LD/MD a Cercanías, el panel seguía enseñando el tren de LD."""
    cliente = _cliente_con_detalle()
    at = _app_cercanias(cliente, **{CLAVE_TREN: ID_TREN})
    at.run()
    assert not at.exception
    texto = _textos_panel(at)
    assert "Haz clic en un tren del mapa" in texto and "Madrid → Sevilla" not in texto
    assert at.session_state[CLAVE_TREN] == ID_TREN  # la selección se conserva: al volver a LD/MD reaparece
    assert ("tren", ID_TREN) not in cliente.llamadas  # ni se pide su detalle


def test_alertas_graves_primero_y_con_etiquetas():
    cliente = ClienteFalso(
        alertas_lista=[
            alerta_falsa("a1", titulo="Aviso reciente"),
            alerta_falsa("a2", severidad="grave", titulo="Grave", segmento=None),
            alerta_falsa("a3", titulo="Aviso antiguo", segmento="cercanias"),
        ]
    )
    at = _app(cliente).run()
    assert not at.exception
    tabla = next(d for d in at.dataframe if "Título" in d.value.columns).value
    assert list(tabla["Título"]) == ["Grave", "Aviso reciente", "Aviso antiguo"]  # dentro de cada severidad, el de la API
    assert list(tabla["Severidad"]) == ["🔴 Grave", "🟠 Aviso", "🟠 Aviso"]
    assert list(tabla["Red"]) == ["Ambas", "LD/MD", "Cercanías"]
    assert set(tabla["Tipo"]) == {"Retraso"}

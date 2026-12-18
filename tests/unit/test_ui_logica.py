"""Tests de la lógica pura del panel (ccf/ui/mapa_logica.py y ccf/ui/estado.py).

Ninguno de los dos módulos importa Streamlit, así que se prueban con datos fabricados y un `dict`
normal haciendo de `st.session_state` (que se comporta como un diccionario).
"""

from datetime import UTC, date, datetime

import pytest

from ccf.api.esquemas import EstacionAfectadaSalida, IncidenciaSalida, TrenSalida, UmbralesSalida
from ccf.ui.estado import (
    CLAVE_ALERTA,
    CLAVE_NUCLEO,
    CLAVE_PESTANA,
    CLAVE_TREN,
    PESTANA_CERCANIAS,
    PESTANA_LD,
    inicializar,
    pestana_de,
    quitar_tren,
    seleccionar_tren,
)
from ccf.ui.mapa_logica import (
    COLOR_AMBAR,
    COLOR_GRIS,
    COLOR_ROJO,
    COLOR_VERDE,
    VISTA_ESPANA,
    clave_nucleo,
    color_retraso,
    encuadre,
    filas_incidencias,
    filas_trenes,
    filtrar_incidencias_por_nucleo,
    nombre_nucleo,
    nucleos_con_trenes,
    resumir,
)

T0 = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
U = UmbralesSalida(segmento="ld", aviso_min=30, grave_min=60)


def _tren(codigo="1", lat=40.4, lon=-3.7, retraso=0, obsoleto=False, nucleo=None, linea=None, producto="AVE"):
    """Un TrenSalida mínimo: solo varían los campos que usa la lógica del mapa."""
    return TrenSalida(
        id=f"ld-{codigo}-2026-12-03", codigo_tren=codigo, segmento="ld", fecha_salida=date(2026, 12, 3),
        producto=producto, linea=linea, nucleo=nucleo, origen_codigo="10000", lat=lat, lon=lon,
        posicion_estimada=False, posicion_horario=False, retraso_min=retraso, material=[], obsoleto=obsoleto,
        dato_incompleto=False, ts_posicion=T0, ts_fuente=T0, ts_ingesta=T0, fuente="radar",
    )


def _incidencia(estaciones):
    return IncidenciaSalida(
        id="i1", fuente_original="ADIF", titulo="Corte", texto="t", nivel="afecta", segmento="ld", lineas=[],
        estaciones=estaciones, trenes=[], primera_vez_vista=T0, activa=True, ts_fuente=T0, ts_ingesta=T0,
    )


@pytest.mark.parametrize(
    "retraso, obsoleto, color",
    [
        (None, False, COLOR_GRIS), (90, True, COLOR_GRIS), (-3, False, COLOR_VERDE), (29, False, COLOR_VERDE),
        (30, False, COLOR_AMBAR), (59, False, COLOR_AMBAR), (60, False, COLOR_ROJO),
    ],
)
def test_color_retraso(retraso, obsoleto, color):
    assert color_retraso(retraso, obsoleto, U) == color


def test_encuadre_vacio_es_espana():
    assert encuadre([]) == VISTA_ESPANA


def test_encuadre_centra_y_acerca():
    v = encuadre([_tren("1", 40.40, -3.70), _tren("2", 40.50, -3.60)])
    assert 40.40 <= v.lat <= 40.50 and -3.70 <= v.lon <= -3.60
    assert v.zoom > VISTA_ESPANA.zoom


def test_encuadre_un_solo_tren_zoom_12():
    assert encuadre([_tren()]).zoom == 12


def test_encuadre_zoom_limitado_entre_5_y_13():
    lejos = encuadre([_tren("1", 36.0, -6.0), _tren("2", 43.5, 3.0)])
    assert lejos.zoom == 5
    cerca = encuadre([_tren("1", 40.4000, -3.7000), _tren("2", 40.4001, -3.7001)])
    assert cerca.zoom == 13


def test_nombre_nucleo():
    assert nombre_nucleo("10") == "Madrid"
    assert nombre_nucleo("45") == "Núcleo 45"
    assert nombre_nucleo("Madrid") == "Madrid"


def test_nucleos_con_trenes_desempata_por_valor():
    trenes = [_tren("1", nucleo="b"), _tren("2", nucleo="a")]
    # Dos valores distintos con la misma etiqueta (ya es un nombre): el orden no depende del azar del conjunto.
    assert nucleos_con_trenes(trenes) == [("a", "a"), ("b", "b")]


def test_valor_legible_de_un_dict_sin_las_claves_esperadas():
    pytest.importorskip("streamlit")  # extra `ui`: la CI solo instala `rag`
    from ccf.ui.vistas.alertas import _valor_legible

    assert _valor_legible({"tren_id": "ld-1", "retraso_min": 40}) == "ld-1 (40 min)"
    assert _valor_legible({"x": 1, "y": None}) == "x: 1, y: —"  # no lanza KeyError


def test_nucleos_con_trenes_sin_repetir_ni_vacios():
    trenes = [_tren(str(i), nucleo=n) for i, n in enumerate(["Madrid", "Madrid", "Barcelona", "45", None])]
    assert nucleos_con_trenes(trenes) == [("Barcelona", "Barcelona"), ("Madrid", "Madrid"), ("45", "Núcleo 45")]


@pytest.mark.parametrize(
    "texto, clave",
    [("Madrid", "madrid"), ("San Sebastián", "sansebastian"), ("Murcia/Alicante", "murcia"),
     ("madrid", "madrid"), ("A Coruña", "acoruna")],
)
def test_clave_nucleo(texto, clave):
    assert clave_nucleo(texto) == clave


def test_filtrar_incidencias_por_nucleo():
    def inc(id_, nucleo):
        i = _incidencia([])
        return i.model_copy(update={"id": id_, "nucleo": nucleo})

    todas = [inc("a", "madrid"), inc("b", "sansebastian"), inc("c", None), inc("d", "barcelona")]
    assert [i.id for i in filtrar_incidencias_por_nucleo(todas, "Madrid")] == ["a"]
    assert [i.id for i in filtrar_incidencias_por_nucleo(todas, "San Sebastián")] == ["b"]
    assert [i.id for i in filtrar_incidencias_por_nucleo(todas, None)] == ["a", "b", "c", "d"]


def test_filas_trenes_claves_color_y_texto():
    filas = filas_trenes([_tren("77", retraso=45, linea="C1")], U)
    assert len(filas) == 1
    f = filas[0]
    assert set(f) == {"id", "codigo", "lat", "lon", "color", "texto"}
    assert (f["id"], f["codigo"], f["color"]) == ("ld-77-2026-12-03", "77", COLOR_AMBAR)
    assert "77" in f["texto"] and "C1" in f["texto"] and "45" in f["texto"]


def test_filas_trenes_sin_linea_usa_producto_y_sin_retraso_lo_dice():
    f = filas_trenes([_tren("5", retraso=None, producto="Alvia")], U)[0]
    assert "Alvia" in f["texto"] and f["color"] == COLOR_GRIS


def test_filas_incidencias_solo_estaciones_con_coordenadas():
    inc = _incidencia([
        EstacionAfectadaSalida(nombre="Atocha", lat=40.4, lon=-3.69),
        EstacionAfectadaSalida(nombre="Desconocida"),
    ])
    filas = filas_incidencias([inc])
    assert len(filas) == 1
    assert set(filas[0]) == {"lat", "lon", "texto"} and "Atocha" in filas[0]["texto"]


def test_pestana_por_prefijo():
    assert pestana_de("ld-1-2026-12-03") == PESTANA_LD
    assert pestana_de("cercanias-c1-2026-12-03") == PESTANA_CERCANIAS


def test_inicializar_valores_y_no_pisa_lo_existente():
    e = {}
    inicializar(e)
    assert e == {CLAVE_PESTANA: PESTANA_LD, CLAVE_NUCLEO: None, CLAVE_TREN: None, CLAVE_ALERTA: None}
    e[CLAVE_TREN] = "ld-9-2026-12-03"
    inicializar(e)
    assert e[CLAVE_TREN] == "ld-9-2026-12-03"


def test_seleccionar_tren_fija_pestana_nucleo_y_tren():
    e = {}
    inicializar(e)
    seleccionar_tren(e, "cercanias-x-2026-12-03", nucleo="10")
    assert (e[CLAVE_PESTANA], e[CLAVE_NUCLEO], e[CLAVE_TREN]) == (PESTANA_CERCANIAS, "10", "cercanias-x-2026-12-03")


def test_seleccionar_tren_ld_no_toca_el_nucleo():
    e = {}
    inicializar(e)
    e[CLAVE_NUCLEO] = "50"
    seleccionar_tren(e, "ld-1-2026-12-03", nucleo="10")
    assert (e[CLAVE_PESTANA], e[CLAVE_NUCLEO], e[CLAVE_TREN]) == (PESTANA_LD, "50", "ld-1-2026-12-03")


def test_seleccionar_tren_cercanias_sin_nucleo_lo_conserva():
    e = {}
    inicializar(e)
    e[CLAVE_NUCLEO] = "50"
    seleccionar_tren(e, "cercanias-x-2026-12-03")
    assert e[CLAVE_NUCLEO] == "50"


def test_quitar_tren():
    e = {}
    inicializar(e)
    seleccionar_tren(e, "ld-1-2026-12-03")
    quitar_tren(e)
    assert e[CLAVE_TREN] is None


# --- Controladores de selección del mapa y de la tabla (módulos de vistas: necesitan el extra `ui`) ---------


def _evento_mapa(*objetos):
    """Evento falso de `st.pydeck_chart`: `selection.objects` agrupa los objetos elegidos por id de capa."""
    return {"selection": {"indices": {}, "objects": {"trenes": list(objetos)} if objetos else {}}}


def test_al_elegir_en_mapa_selecciona_el_tren():
    pytest.importorskip("streamlit")
    from ccf.ui.vistas import mapa
    estado = {}
    inicializar(estado)
    mapa.al_elegir_en_mapa(estado, _evento_mapa({"id": "cercanias-77-2026-12-03", "codigo": "77"}))
    assert estado[CLAVE_TREN] == "cercanias-77-2026-12-03"
    assert estado[CLAVE_PESTANA] == PESTANA_CERCANIAS  # seleccionar_tren lleva a la pestaña del tren


def test_al_elegir_en_mapa_sin_objeto_no_cambia_nada():
    pytest.importorskip("streamlit")
    from ccf.ui.vistas import mapa
    estado = {}
    inicializar(estado)
    estado[CLAVE_TREN] = "ld-1-2026-12-03"
    mapa.al_elegir_en_mapa(estado, _evento_mapa())  # clic en el vacío: no hay objetos
    mapa.al_elegir_en_mapa(estado, {})  # evento vacío o sin la clave `selection`
    mapa.al_elegir_en_mapa(estado, {"selection": {"objects": {"incidencias": [{"texto": "x"}]}}})
    assert estado[CLAVE_TREN] == "ld-1-2026-12-03"


def test_al_elegir_fila_de_la_tabla_selecciona_ese_tren():
    pytest.importorskip("streamlit")
    from ccf.ui.vistas import tablas
    estado = {}
    inicializar(estado)
    ids = ["ld-1-2026-12-03", "ld-2-2026-12-03"]  # en el orden en que se muestran las filas
    tablas.al_elegir_fila(estado, {"selection": {"rows": [1], "columns": []}}, ids)
    assert estado[CLAVE_TREN] == "ld-2-2026-12-03"
    tablas.al_elegir_fila(estado, {"selection": {"rows": [], "columns": []}}, ids)  # sin fila: no cambia
    tablas.al_elegir_fila(estado, {"selection": {"rows": [9], "columns": []}}, ids)  # fila de un refresco anterior
    assert estado[CLAVE_TREN] == "ld-2-2026-12-03"


def test_construir_deck_capas_con_id_fijo_y_solo_trenes_seleccionables():
    pytest.importorskip("streamlit")
    from ccf.ui.vistas import mapa
    trenes = [_tren("1"), _tren("2")]
    deck = mapa.construir_deck(trenes, [_incidencia([EstacionAfectadaSalida(nombre="A", lat=40.0, lon=-3.0)])], U,
                               VISTA_ESPANA, tren_id=trenes[1].id)
    capas = {c.id: c for c in deck.layers}
    assert set(capas) == {"incidencias", "trenes", "seleccionado"}
    assert capas["trenes"].pickable
    assert not capas["seleccionado"].pickable  # el anillo no se puede elegir: solo dibuja
    assert [f["id"] for f in capas["seleccionado"].data] == [trenes[1].id]
    assert deck.initial_view_state.latitude == VISTA_ESPANA.lat
    assert deck.initial_view_state.zoom == VISTA_ESPANA.zoom


def test_construir_deck_sin_seleccion_o_con_tren_ausente_no_dibuja_anillo():
    pytest.importorskip("streamlit")
    from ccf.ui.vistas import mapa
    for tren_id in (None, "ld-999-2026-12-03"):
        deck = mapa.construir_deck([_tren("1")], [], U, VISTA_ESPANA, tren_id=tren_id)
        assert [c.id for c in deck.layers] == ["incidencias", "trenes", "seleccionado"]
        assert deck.layers[2].data == []


# --- Zona de alertas (tarea 9) -------------------------------------------------------------------


def test_filtrar_alertas_oculta_info():
    pytest.importorskip("streamlit")
    from falsos_ui import alerta_falsa

    from ccf.ui.vistas.alertas import filtrar_alertas
    alertas = [alerta_falsa(f"a{i}", severidad=sev) for i, sev in enumerate(["info", "aviso", "grave"], start=1)]
    assert [a.id for a in filtrar_alertas(alertas, mostrar_info=False)] == ["a2", "a3"]
    assert [a.id for a in filtrar_alertas(alertas, mostrar_info=True)] == ["a1", "a2", "a3"]


def test_ir_al_tren_selecciona_el_tren_y_pide_el_salto():
    pytest.importorskip("streamlit")
    from ccf.ui.vistas.alertas import CLAVE_SALTO_PENDIENTE, ir_al_tren
    estado: dict = {}
    inicializar(estado)
    ir_al_tren(estado, "cercanias-7-2026-12-03", "Madrid")
    assert estado[CLAVE_PESTANA] == PESTANA_CERCANIAS
    assert estado[CLAVE_TREN] == "cercanias-7-2026-12-03"
    assert estado[CLAVE_NUCLEO] == "Madrid"
    assert estado[CLAVE_SALTO_PENDIENTE] is True
    ir_al_tren(estado, "ld-1-2026-12-03")  # LD: el núcleo no se toca
    assert estado[CLAVE_PESTANA] == PESTANA_LD
    assert estado[CLAVE_NUCLEO] == "Madrid"


def test_al_elegir_alerta_copia_el_id_de_la_fila():
    pytest.importorskip("streamlit")
    from ccf.ui.vistas.alertas import al_elegir_alerta
    estado: dict = {}
    inicializar(estado)
    ids = ["a1", "a2"]
    al_elegir_alerta(estado, {"selection": {"rows": [1], "columns": []}}, ids)
    assert estado[CLAVE_ALERTA] == "a2"
    al_elegir_alerta(estado, {"selection": {"rows": [], "columns": []}}, ids)  # sin fila: no cambia
    al_elegir_alerta(estado, {"selection": {"rows": [7], "columns": []}}, ids)  # fila de un refresco anterior
    al_elegir_alerta(estado, None, ids)
    assert estado[CLAVE_ALERTA] == "a2"


def test_lineas_de_evidencia_legibles():
    pytest.importorskip("streamlit")
    from falsos_ui import AHORA, alerta_falsa

    from ccf.detection.modelos import EvidenciaSaltoPosicion
    from ccf.ui.vistas.alertas import lineas_de_evidencia
    salto = EvidenciaSaltoPosicion(
        tren_id="ld-1-2026-12-03", fuente="radar", ts_desde=AHORA, lat_desde=40.0, lon_desde=-3.0,
        ts_hasta=AHORA.replace(minute=30), lat_hasta=41.0, lon_hasta=-3.0,
    )
    texto = "\n".join(lineas_de_evidencia(alerta_falsa(evidencia=salto).evidencia))
    assert "Distancia (km)" in texto and "Velocidad aparente (km/h)" in texto
    assert "None" not in texto
    retraso = "\n".join(lineas_de_evidencia(alerta_falsa().evidencia))
    assert "Retraso (min)**: 35" in retraso and "Aviso (min)**: 30" in retraso
    assert "Referencia" in retraso and "—" in retraso  # lo que falta sale como "—"


def test_resumir_cuenta_por_color_y_puntualidad_sin_los_grises():
    umbral = UmbralesSalida(segmento="ld", aviso_min=15, grave_min=30)
    trenes = [_tren(retraso=-2), _tren(retraso=5), _tren(retraso=15), _tren(retraso=40), _tren(retraso=None),
              _tren(retraso=3, obsoleto=True)]
    resumen = resumir(trenes, umbral)
    assert resumen == (6, 2, 1, 1, 2)  # total, en hora, aviso, grave, sin dato
    assert resumen.puntualidad == 0.5  # 2 en hora de 4 con dato
    assert resumir([], umbral).puntualidad is None

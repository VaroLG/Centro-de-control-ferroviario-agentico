"""Tests de processing/vigencia.py: cancelaciones e incidencias que dejan de salir en su feed."""

from datetime import UTC, date, datetime, timedelta

from ccf.processing.modelos import Cancelacion, Incidencia, Tren
from ccf.processing.validacion import Descartado, Resultado
from ccf.processing.vigencia import plan_cancelaciones, plan_incidencias

T0 = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
DIA = date(2026, 12, 2)


def cancel(
    trip_id: str = "0019412026-12-01",
    segmento: str = "ld",
    visto: datetime = T0,
    **cambios,
) -> Cancelacion:
    datos = {
        "trip_id": trip_id,
        "segmento": segmento,
        "fecha_salida": DIA,
        "codigo_tren": trip_id[:5] if segmento == "ld" else None,
        "primera_vez_vista": visto,
        "ts_fuente": visto,
        "vigente": True,
    }
    datos.update(cambios)
    return Cancelacion(**datos)


def tren(codigo: str, segmento: str = "ld", trip_id: str | None = None) -> Tren:
    return Tren(
        codigo_tren=codigo,
        segmento=segmento,
        fecha_salida=DIA,
        trip_id=trip_id,
        producto="AVE",
        origen_codigo="60000",
        lat=40.4,
        lon=-3.7,
        posicion_estimada=False,
        obsoleto=False,
        ts_posicion=T0,
        ts_fuente=T0,
        ts_ingesta=T0,
        fuente="radar",
    )


def por_id(*objetos):
    return {o.id: o for o in objetos}


def ok(*validos) -> Resultado:
    return Resultado(validos=list(validos))


# -------------------------------------------------------------------------------------
# Cancelaciones
# -------------------------------------------------------------------------------------


def test_cancelacion_nueva_se_guarda_vigente():
    (c,) = plan_cancelaciones({}, {"ld": ok(cancel())})
    assert c.vigente is True


def test_la_que_falta_del_feed_deja_de_estar_vigente():
    guardada = cancel()
    (c,) = plan_cancelaciones(por_id(guardada), {"ld": ok()})
    assert (c.id, c.vigente) == (guardada.id, False)


def test_sin_feed_del_segmento_no_se_toca():
    """Medido: falta el feed LD en 1 de cada 40 rondas. No es motivo para dar nada por terminado."""
    assert plan_cancelaciones(por_id(cancel()), {"cercanias": ok()}) == []


def test_con_descartes_no_se_marcan_ausencias():
    feed_roto = Resultado(
        validos=[], descartados=[Descartado(None, "tripId con formato inesperado")]
    )
    assert plan_cancelaciones(por_id(cancel()), {"ld": feed_roto}) == []


def test_conserva_la_primera_vez_vista_mas_antigua():
    antes = cancel(visto=T0 - timedelta(minutes=30))
    (c,) = plan_cancelaciones(por_id(antes), {"ld": ok(cancel(visto=T0))})
    assert c.primera_vez_vista == antes.primera_vez_vista


def test_vuelve_a_salir_y_se_reactiva():
    guardada = cancel(vigente=False, visto=T0 - timedelta(hours=1))
    (c,) = plan_cancelaciones(por_id(guardada), {"ld": ok(cancel())})
    assert c.vigente is True and c.primera_vez_vista == guardada.primera_vez_vista


def test_enlaza_con_su_tren_ld_por_codigo():
    (c,) = plan_cancelaciones({}, {"ld": ok(cancel())}, trenes=[tren("00194")])
    assert c.tren_id == "ld-00194-2026-12-02"


def test_enlaza_cercanias_por_trip_id_y_rellena_codigo():
    nueva = cancel(trip_id="3035X35713C5", segmento="cercanias")
    (c,) = plan_cancelaciones(
        {},
        {"cercanias": ok(nueva)},
        trenes=[tren("23713", "cercanias", "3035X35713C5")],
    )
    assert (c.tren_id, c.codigo_tren) == ("cercanias-23713-2026-12-02", "23713")


def test_dos_candidatos_no_se_enlaza():
    trenes = [
        tren("00194"),
        tren("00194").model_copy(update={"fecha_salida": date(2026, 12, 1)}),
    ]
    (c,) = plan_cancelaciones({}, {"ld": ok(cancel())}, trenes=trenes)
    assert c.tren_id is None


def test_conserva_el_enlace_si_el_tren_ya_no_circula():
    guardada = cancel(tren_id="ld-00194-2026-12-02")
    (c,) = plan_cancelaciones(por_id(guardada), {"ld": ok(cancel())}, trenes=[])
    assert c.tren_id == "ld-00194-2026-12-02"


# -------------------------------------------------------------------------------------
# Incidencias
# -------------------------------------------------------------------------------------


def incidencia(id_: str = "AVISO_1", activa: bool = True) -> Incidencia:
    return Incidencia(
        id=id_,
        fuente_original="Renfe Cercanías",
        titulo="Obras",
        texto="...",
        nivel="aviso",
        segmento="cercanias",
        primera_vez_vista=T0,
        activa=activa,
        ts_fuente=T0,
        ts_ingesta=T0,
    )


def test_incidencia_que_falta_deja_de_estar_activa():
    (i,) = plan_incidencias(por_id(incidencia()), ok())
    assert i.activa is False


def test_incidencias_sin_feed_no_se_tocan():
    assert plan_incidencias(por_id(incidencia()), None) == []


def test_incidencias_con_descartes_no_marcan_ausencias():
    resultado = Resultado(
        validos=[incidencia("AVISO_2")],
        descartados=[Descartado(None, "nivel desconocido")],
    )
    assert [i.id for i in plan_incidencias(por_id(incidencia()), resultado)] == [
        "AVISO_2"
    ]


def test_incidencia_presente_se_guarda_como_llega():
    (i,) = plan_incidencias(por_id(incidencia()), ok(incidencia()))
    assert i.activa is True

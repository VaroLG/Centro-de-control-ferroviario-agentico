"""Tests de detection/seguimiento.py: pérdida de seguimiento y fallo de fuente."""

from datetime import UTC, date, datetime, timedelta

from ccf.detection.modelos import EvidenciaFalloFuente, EvidenciaPerdidaSeguimiento
from ccf.detection.seguimiento import (
    MIN_SIMULTANEOS_FALLO,
    VENTANA_MAX,
    nuevas_desde_desapariciones,
    siguen_activas,
)
from ccf.processing.modelos import EventoRetraso, Tren

T0 = datetime(2026, 12, 2, 16, 0, tzinfo=UTC)


def desaparece(codigo: str = "71891", **cambios) -> EventoRetraso:
    """Un `desaparece` como los de la regla D: por defecto sin señal, en marcha y aislado (da alerta)."""
    datos = {
        "tren_id": f"cercanias-{codigo}-2026-12-02", "codigo_tren": codigo, "segmento": "cercanias",
        "producto": "Cercanías", "tipo": "desaparece", "ts": T0, "motivo": "sin_senal", "en_marcha": True,
        "velocidad_kmh": 70, "visto_por_ultima_vez": T0 - timedelta(minutes=5), "simultaneos": 1,
        "proxima_estacion_codigo": "18000",
    }
    datos.update(cambios)
    return EventoRetraso(**datos)


def tren(codigo: str = "71891", nucleo: str = "Madrid") -> Tren:
    return Tren(codigo_tren=codigo, segmento="cercanias", fecha_salida=date(2026, 12, 2), producto="Cercanías",
                nucleo=nucleo, origen_codigo="18000", lat=40.4, lon=-3.7, posicion_estimada=False, obsoleto=False,
                ts_posicion=T0, ts_fuente=T0, ts_ingesta=T0, fuente="radar")


def anteriores(*codigos: str) -> dict:
    return {t.id: t for t in (tren(c) for c in codigos)}


def test_aislado_en_marcha_abre_perdida_de_seguimiento():
    [a] = nuevas_desde_desapariciones([desaparece()], anteriores("71891"))
    assert isinstance(a.evidencia, EvidenciaPerdidaSeguimiento)
    assert (a.severidad, a.nucleo, a.estaciones) == ("aviso", "Madrid", ["18000"])


def test_parado_acompanado_o_en_destino_no_dan_alerta():
    eventos = [desaparece("1", en_marcha=False), desaparece("2", simultaneos=2),
               desaparece("3", motivo="llego_a_destino"), desaparece("4", en_marcha=None)]
    assert nuevas_desde_desapariciones(eventos, anteriores("1", "2", "3", "4")) == []


def test_muchos_del_mismo_nucleo_son_un_fallo_de_fuente():
    n = MIN_SIMULTANEOS_FALLO
    codigos = [str(70000 + i) for i in range(n)]
    [a] = nuevas_desde_desapariciones([desaparece(c, simultaneos=n) for c in codigos], anteriores(*codigos))
    ev = a.evidencia
    assert isinstance(ev, EvidenciaFalloFuente) and ev.motivo == "caida_nucleo"
    assert (a.severidad, a.clave, len(ev.trenes_caidos)) == ("aviso", "caida_nucleo-cercanias-Madrid", n)


def test_hueco_del_sondeo_es_info_y_no_perdida():
    # Llevaban 20 min sin verse: el sondeo estaba parado. Ni siquiera el aislado en marcha da pérdida.
    viejo = T0 - timedelta(minutes=20)
    eventos = [desaparece("1", visto_por_ultima_vez=viejo), desaparece("2", visto_por_ultima_vez=viejo,
                                                                      motivo="llego_a_destino")]
    [a] = nuevas_desde_desapariciones(eventos, anteriores("1", "2"))
    assert (a.evidencia.motivo, a.severidad, a.evidencia.minutos_sin_mirar) == ("hueco_sondeo", "info", 20.0)
    assert len(a.trenes) == 2


def test_perdida_sigue_hasta_que_el_tren_vuelve():
    [a] = nuevas_desde_desapariciones([desaparece()], anteriores("71891"))
    ahora = T0 + timedelta(minutes=10)
    [sigue] = siguen_activas([a], trenes=[], ahora=ahora)
    assert sigue.ultima_vez == ahora and sigue.id == a.id
    assert siguen_activas([a], trenes=[tren("71891")], ahora=ahora) == []  # ha vuelto: deja de detectarse


def test_perdida_deja_de_detectarse_pasada_la_ventana():
    [a] = nuevas_desde_desapariciones([desaparece()], anteriores("71891"))
    visto = a.evidencia.visto_por_ultima_vez
    assert siguen_activas([a], trenes=[], ahora=visto + VENTANA_MAX) == []


def test_fallo_de_fuente_sigue_hasta_que_vuelve_la_mayoria():
    n = MIN_SIMULTANEOS_FALLO
    codigos = [str(70000 + i) for i in range(n)]
    [a] = nuevas_desde_desapariciones([desaparece(c, simultaneos=n) for c in codigos], anteriores(*codigos))
    ahora = T0 + timedelta(minutes=1)
    pocos = [tren(c) for c in codigos[: n // 2]]  # menos de la mitad ha vuelto
    mayoria = [tren(c) for c in codigos[: n // 2 + 1]]
    assert len(siguen_activas([a], pocos, ahora)) == 1
    assert siguen_activas([a], mayoria, ahora) == []

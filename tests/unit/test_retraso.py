"""Tests de detection/retraso.py: la regla de retraso (los minutos mandan, el percentil matiza)."""

from datetime import UTC, date, datetime

import pytest

from ccf.detection.modelos import UMBRALES_POR_DEFECTO, EvidenciaRetraso, ReferenciaRetraso, UmbralesAlerta
from ccf.detection.referencia import Referencias
from ccf.detection.retraso import evaluar_retraso, severidad_retraso
from ccf.processing.modelos import Tren

AHORA = datetime(2026, 12, 2, 16, 51, tzinfo=UTC)
LD = UMBRALES_POR_DEFECTO["ld"]  # 30 / 60


def tren(**cambios) -> Tren:
    datos = {
        "codigo_tren": "04086", "segmento": "ld", "fecha_salida": date(2026, 12, 2), "producto": "AVE",
        "origen_codigo": "60000", "destino_codigo": "71801", "proxima_estacion_codigo": "04040",
        "lat": 40.4, "lon": -3.7, "posicion_estimada": False, "obsoleto": False, "retraso_min": 35,
        "ts_posicion": AHORA, "ts_fuente": AHORA, "ts_ingesta": AHORA, "fuente": "radar",
    }
    datos.update(cambios)
    return Tren(**datos)


def referencias(p95: float = 8.0, codigo: str = "04086") -> Referencias:
    """Referencia del tren en 04040: con p95 = 8, es inusual por encima de max(8 + 5, 10) = 13 min."""
    return Referencias([ReferenciaRetraso(nivel="tren", clave=codigo, estacion_codigo="04040",
                                          p95_min=p95, n=25, mes="2026-11")])


SIN_REFERENCIA = Referencias([])


# -------------------------------------------------------------------------------------
# Tabla de severidad
# -------------------------------------------------------------------------------------


@pytest.mark.parametrize(("retraso", "inusual", "esperada"), [
    (12, False, None),
    (12, True, "info"),  # por debajo de aviso, pero inusual para ese tren
    (30, False, "aviso"),  # el umbral cuenta (>=)
    (35, True, "grave"),  # aviso que sube un nivel
    (60, False, "grave"),
    (70, True, "grave"),  # grave no sube más
])
def test_severidad_retraso(retraso, inusual, esperada):
    assert severidad_retraso(retraso, LD, inusual) == esperada


# -------------------------------------------------------------------------------------
# Regla completa
# -------------------------------------------------------------------------------------


def test_aviso_por_minutos_sin_referencia():
    a = evaluar_retraso(tren(retraso_min=35), UMBRALES_POR_DEFECTO, SIN_REFERENCIA)
    assert a.severidad == "aviso"
    assert a.id == "retraso-ld-04086-2026-12-02-20261202T165100Z"
    assert a.trenes == ["ld-04086-2026-12-02"] and a.estaciones == ["04040"]
    ev = a.evidencia
    assert isinstance(ev, EvidenciaRetraso)
    assert (ev.aviso_min, ev.grave_min, ev.inusual, ev.referencia_nivel) == (30, 60, False, None)


def test_inusual_sube_un_nivel_y_lo_explica():
    a = evaluar_retraso(tren(retraso_min=35), UMBRALES_POR_DEFECTO, referencias(p95=8))
    assert a.severidad == "grave"
    assert a.evidencia.inusual and a.evidencia.referencia_p95_min == 8
    assert "inusual" in a.titulo


def test_inusual_por_debajo_de_aviso_es_info():
    assert evaluar_retraso(tren(retraso_min=14), UMBRALES_POR_DEFECTO, referencias(p95=8)).severidad == "info"


def test_tren_habitualmente_retrasado_no_es_inusual():
    # El AVE 09725 del notebook: p95 = 48. Con 45 min sigue siendo aviso por minutos, sin subir.
    a = evaluar_retraso(tren(retraso_min=45), UMBRALES_POR_DEFECTO, referencias(p95=48))
    assert a.severidad == "aviso" and not a.evidencia.inusual
    assert a.evidencia.referencia_nivel == "tren"  # la referencia queda anotada aunque no suba


def test_sin_nada_que_avisar_devuelve_none():
    assert evaluar_retraso(tren(retraso_min=12), UMBRALES_POR_DEFECTO, referencias(p95=8)) is None


@pytest.mark.parametrize("cambios", [{"retraso_min": None}, {"obsoleto": True, "retraso_min": 90}])
def test_sin_retraso_o_dato_obsoleto_no_se_evalua(cambios):
    assert evaluar_retraso(tren(**cambios), UMBRALES_POR_DEFECTO, referencias()) is None


def test_cercanias_usa_sus_umbrales_y_nunca_es_inusual():
    # El mismo código existe en Cercanías y en MD (falso cruce, notebook 03 §1e): no se usa la referencia.
    c = tren(segmento="cercanias", producto="Cercanías", nucleo="Madrid", retraso_min=16)
    a = evaluar_retraso(c, UMBRALES_POR_DEFECTO, referencias(p95=1))
    assert a.severidad == "aviso"  # 16 >= 15 (por defecto en Cercanías)
    assert not a.evidencia.inusual and a.evidencia.referencia_nivel is None
    assert a.nucleo == "Madrid"


def test_umbrales_configurados_pisan_los_de_por_defecto():
    configurados = {**UMBRALES_POR_DEFECTO, "ld": UmbralesAlerta(segmento="ld", aviso_min=20, grave_min=30)}
    a = evaluar_retraso(tren(retraso_min=31), configurados, SIN_REFERENCIA)
    assert a.severidad == "grave"
    assert (a.evidencia.aviso_min, a.evidencia.grave_min) == (20, 30)  # guarda el umbral con que saltó


def test_sin_proxima_estacion_no_hay_referencia():
    a = evaluar_retraso(tren(retraso_min=35, proxima_estacion_codigo=None), UMBRALES_POR_DEFECTO, referencias())
    assert a.severidad == "aviso" and a.estaciones == []


# -------------------------------------------------------------------------------------
# Histéresis (notebook 03 §4): con la alerta abierta, los umbrales bajan 2 min
# -------------------------------------------------------------------------------------


@pytest.mark.parametrize(("retraso", "abierta", "esperada"), [
    (28, False, None),  # sin alerta previa, 28 < 30: nada
    (28, True, "aviso"),  # con la alerta abierta, 28 >= 30 - 2: se mantiene
    (27, True, None),  # por debajo de 28: deja de detectarse (el cierre lo decide la gracia)
    (58, True, "grave"),  # el de grave también baja: 58 >= 60 - 2
])
def test_histeresis_con_alerta_abierta(retraso, abierta, esperada):
    a = evaluar_retraso(tren(retraso_min=retraso), UMBRALES_POR_DEFECTO, SIN_REFERENCIA, abierta=abierta)
    assert (a.severidad if a else None) == esperada
    if a:
        assert (a.evidencia.aviso_min, a.evidencia.grave_min) == (30, 60)  # guarda los configurados

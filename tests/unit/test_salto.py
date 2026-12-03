"""Tests de detection/salto.py: saltos de posición imposibles."""

from datetime import UTC, date, datetime, timedelta

from ccf.detection.salto import detectar_saltos
from ccf.processing.modelos import Tren

T0 = datetime(2026, 12, 2, 11, 44, tzinfo=UTC)


def posicion(segundos: float, lat: float, lon: float = -3.7) -> Tren:
    t = T0 + timedelta(seconds=segundos)
    return Tren(codigo_tren="04086", segmento="ld", fecha_salida=date(2026, 12, 2), producto="AVE",
                origen_codigo="60000", lat=lat, lon=lon, posicion_estimada=False, obsoleto=False,
                ts_posicion=t, ts_fuente=t, ts_ingesta=t, fuente="radar")


def test_salto_grande_e_imposible_da_alerta_info():
    # El 04086 del notebook 02 §7d: ~130 km en 17 s.
    [a] = detectar_saltos([(posicion(0, 40.4), posicion(17, 41.6))])
    assert (a.tipo, a.severidad, a.clave) == ("salto_posicion", "info", "ld-04086-2026-12-02")
    assert a.evidencia.velocidad_aparente_kmh > 420


def test_ruido_de_menos_de_20_km_no_da_alerta():
    # ~5,5 km en 20 s = ~1000 km/h aparentes, pero es ruido de horas (notebook 02 §7d)
    assert detectar_saltos([(posicion(0, 40.40), posicion(20, 40.45))]) == []


def test_movimiento_normal_no_da_alerta():
    # 25 km en 10 min = 150 km/h
    assert detectar_saltos([(posicion(0, 40.40), posicion(600, 40.625))]) == []


def test_posiciones_demasiado_seguidas_no_se_evaluan():
    assert detectar_saltos([(posicion(0, 40.4), posicion(5, 41.6))]) == []  # < 10 s


def test_la_alerta_se_mantiene_mientras_dura_la_memoria():
    from ccf.detection.salto import MEMORIA, saltos_que_siguen

    [a] = detectar_saltos([(posicion(0, 40.4), posicion(17, 41.6))])
    ultimo_salto = a.evidencia.ts_hasta
    [sigue] = saltos_que_siguen([a], ultimo_salto + MEMORIA - timedelta(seconds=1))
    assert sigue.id == a.id and sigue.ultima_vez > a.ultima_vez
    assert saltos_que_siguen([a], ultimo_salto + MEMORIA) == []  # pasada la memoria, deja de detectarse

"""Tests de detection/detector.py: todas las reglas juntas en una vuelta."""

from datetime import UTC, date, datetime, timedelta

from ccf.detection.ciclo import ciclo_de_vida
from ccf.detection.detector import detectar_alertas
from ccf.detection.modelos import UMBRALES_POR_DEFECTO
from ccf.detection.referencia import Referencias
from ccf.processing.modelos import EventoRetraso, Tren

T0 = datetime(2026, 12, 2, 16, 0, tzinfo=UTC)
TREN = Tren(codigo_tren="71891", segmento="cercanias", fecha_salida=date(2026, 12, 2), producto="Cercanías",
            nucleo="Madrid", origen_codigo="18000", lat=40.4, lon=-3.7, posicion_estimada=False, obsoleto=False,
            ts_posicion=T0, ts_fuente=T0, ts_ingesta=T0, fuente="radar")


def desaparece(ts: datetime = T0) -> EventoRetraso:
    return EventoRetraso(tren_id=TREN.id, codigo_tren="71891", segmento="cercanias", tipo="desaparece", ts=ts,
                         motivo="sin_senal", en_marcha=True, visto_por_ultima_vez=T0 - timedelta(minutes=5),
                         simultaneos=1)


def anteriores(_codigo: str) -> dict:
    return {TREN.id: TREN}


def test_perdida_que_se_repite_no_se_duplica():
    # Vuelta 1: el desaparece abre la alerta. Vuelta 2: llega OTRO desaparece del mismo tren (p. ej. volvió
    # un instante y cayó de nuevo) mientras la alerta sigue activa: una sola detectada, no dos.
    v1 = detectar_alertas([], UMBRALES_POR_DEFECTO, Referencias([]), {}, ahora=T0,
                          eventos=[desaparece()], anteriores=anteriores("71891"))
    activas = {(a.tipo, a.clave): a for a in ciclo_de_vida({}, v1, T0).a_guardar}
    ahora = T0 + timedelta(seconds=30)
    v2 = detectar_alertas([], UMBRALES_POR_DEFECTO, Referencias([]), activas, ahora=ahora,
                          eventos=[desaparece(ts=ahora)], anteriores=anteriores("71891"))
    assert len(v2) == 1
    assert ciclo_de_vida(activas, v2, ahora).nuevas == 0


def test_tren_que_vuelve_a_saltar_no_abre_otra_alerta():
    from ccf.detection.salto import detectar_saltos

    def pos(segundos: int, lat: float) -> Tren:
        t = T0 + timedelta(seconds=segundos)
        return TREN.model_copy(update={"lat": lat, "ts_posicion": t, "ts_fuente": t})

    [primera] = detectar_saltos([(pos(0, 40.4), pos(20, 41.6))])
    activas = {(primera.tipo, primera.clave): primera}
    # 5 min después salta otra vez: una sola detección (la nueva), y el ciclo actualiza la misma alerta.
    ahora = T0 + timedelta(minutes=5)
    v = detectar_alertas([], UMBRALES_POR_DEFECTO, Referencias([]), activas, ahora=ahora,
                         pares_radar=[(pos(280, 40.4), pos(300, 41.6))])
    assert len(v) == 1 and ciclo_de_vida(activas, v, ahora).nuevas == 0

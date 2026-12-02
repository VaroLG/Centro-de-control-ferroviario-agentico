"""Tests de la regla para dar un tren por desaparecido (regla D) y de su cruce con Renfe Data."""

from datetime import UTC, date, datetime, timedelta

import pytest
from pydantic import ValidationError

from ccf.ingestion.modelos_fuente import FeedTripUpdates
from ccf.processing.desaparicion import (
    clave_renfe,
    contar_simultaneos,
    esta_en_marcha,
    evento_desaparece,
    ha_desaparecido,
    llegaba_a_destino,
    viajes_en_servicio,
)
from ccf.processing.modelos import EventoRetraso, Tren

AHORA = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def tren(hace_min: float = 1, **cambios) -> Tren:
    """Tren visto por última vez hace `hace_min` minutos, con la próxima parada a mitad de trayecto."""
    visto = AHORA - timedelta(minutes=hace_min)
    datos = {
        "codigo_tren": "23713", "segmento": "cercanias", "fecha_salida": date(2026, 12, 2),
        "trip_id": "3035X35713C5", "producto": "Cercanías", "origen_codigo": "43005",
        "destino_codigo": "51113", "proxima_estacion_codigo": "43004", "lat": 37.36, "lon": -6.21,
        "posicion_estimada": True, "obsoleto": False, "ts_posicion": visto, "ts_fuente": visto,
        "ts_ingesta": visto, "visto_por_ultima_vez": visto, "fuente": "radar",
    }
    datos.update(cambios)
    return Tren(**datos)


# -------------------------------------------------------------------------------------
# Regla D
# -------------------------------------------------------------------------------------


def test_si_otra_fuente_lo_tiene_no_desaparece():
    # Aunque lleve 30 min sin salir en Radar: Renfe o Trenalia dicen que sigue circulando.
    assert ha_desaparecido(tren(30), ahora=AHORA, cubierto_ahora=True, renfe_disponible=True) is False


@pytest.mark.parametrize(("minutos", "esperado"), [(0.5, False), (4.9, False), (5, True), (12, True)])
def test_margen_de_5_minutos_sin_cobertura(minutos, esperado):
    assert ha_desaparecido(tren(minutos), ahora=AHORA, cubierto_ahora=False, renfe_disponible=True) is esperado


def test_llegando_a_destino_se_cierra_enseguida():
    t = tren(0.5, proxima_estacion_codigo="51113")  # próxima parada = destino
    assert llegaba_a_destino(t)
    assert ha_desaparecido(t, ahora=AHORA, cubierto_ahora=False, renfe_disponible=True) is True


def test_llegando_a_destino_sin_renfe_espera_los_5_minutos():
    # Sin un feed de Renfe que confirme que el viaje terminó, el cierre inmediato daba 13/49 falsos.
    t = tren(0.5, proxima_estacion_codigo="51113")
    assert ha_desaparecido(t, ahora=AHORA, cubierto_ahora=False, renfe_disponible=False) is False
    t_viejo = tren(5, proxima_estacion_codigo="51113")
    assert ha_desaparecido(t_viejo, ahora=AHORA, cubierto_ahora=False, renfe_disponible=False) is True


def test_llegando_a_destino_pero_renfe_lo_tiene_no_se_cierra():
    t = tren(0.5, proxima_estacion_codigo="51113")
    assert ha_desaparecido(t, ahora=AHORA, cubierto_ahora=True, renfe_disponible=True) is False


def test_destino_desconocido_no_cuenta_como_llegada():
    # Caso real: algunos Cercanías llegan sin destino. None == None no debe parecer "llegó".
    t = tren(0.5, destino_codigo=None, proxima_estacion_codigo=None)
    assert not llegaba_a_destino(t)


def test_sin_visto_por_ultima_vez_usa_ts_fuente():
    t = tren(6, visto_por_ultima_vez=None)
    assert ha_desaparecido(t, ahora=AHORA, cubierto_ahora=False, renfe_disponible=True) is True


# -------------------------------------------------------------------------------------
# Cruce con Renfe Data (fixtures reales)
# -------------------------------------------------------------------------------------


def test_viajes_ld_en_servicio_excluyen_cancelados(cargar_fixture):
    feed = FeedTripUpdates.model_validate(cargar_fixture("renfe_trip_updates_ld.json"))
    claves = viajes_en_servicio(feed, "ld")
    cancelados = {
        e.trip_update.trip.trip_id[:5]
        for e in feed.entity
        if e.trip_update.trip.schedule_relationship == "CANCELED"
    }
    assert claves and all(len(c) == 5 for c in claves if not c.startswith("SPECI"))
    # Un código puede tener un viaje cancelado y otro en servicio (p. ej. otro día): solo se exige
    # que haya cancelados que NO aparezcan como en servicio.
    assert cancelados - claves


def test_viajes_cercanias_por_trip_id(cargar_fixture):
    feed = FeedTripUpdates.model_validate(cargar_fixture("renfe_trip_updates_cercanias.json"))
    claves = viajes_en_servicio(feed, "cercanias")
    assert "1035X20448C4b" not in claves  # está CANCELED en el fixture
    assert any("X" in c for c in claves)


def test_clave_renfe_segun_segmento():
    assert clave_renfe(tren()) == "3035X35713C5"
    assert clave_renfe(tren(segmento="ld", trip_id=None, codigo_tren="00190")) == "00190"
    assert clave_renfe(tren(trip_id=None)) is None


# -------------------------------------------------------------------------------------
# Contexto para las alertas de pérdida de seguimiento
# -------------------------------------------------------------------------------------


def test_en_marcha_por_velocidad():
    assert esta_en_marcha(None, tren(velocidad_kmh=120)) is True
    assert esta_en_marcha(None, tren(velocidad_kmh=0)) is False


def test_en_marcha_por_desplazamiento():
    anterior = tren(1)
    movido = tren(0.5, lat=37.37)  # ~1,1 km más al norte
    quieto = tren(0.5, lat=37.3603)  # ~30 m: el baile normal de una posición
    assert esta_en_marcha(anterior, movido) is True
    assert esta_en_marcha(anterior, quieto) is False


def test_en_marcha_desconocido():
    assert esta_en_marcha(None, tren()) is None  # sin velocidad ni posición anterior
    assert esta_en_marcha(tren(1), tren(0.5, obsoleto=True, velocidad_kmh=90)) is None  # congelado


def test_simultaneos_por_segmento_y_nucleo():
    madrid = [tren(codigo_tren=str(20000 + i), nucleo="Madrid") for i in range(3)]
    sevilla = tren(codigo_tren="23713", nucleo="Sevilla")
    cuenta = contar_simultaneos([*madrid, sevilla])
    assert cuenta[madrid[0].id] == 3 and cuenta[sevilla.id] == 1


def test_evento_desaparece_sin_senal_con_contexto():
    t = tren(6, en_marcha=True, velocidad_kmh=80)
    evento = evento_desaparece(t, ahora=AHORA, simultaneos=1)
    assert evento.tipo == "desaparece" and evento.motivo == "sin_senal"
    assert evento.en_marcha is True and evento.velocidad_kmh == 80 and evento.simultaneos == 1
    assert evento.visto_por_ultima_vez == AHORA - timedelta(minutes=6)


def test_evento_desaparece_llegando_a_destino():
    evento = evento_desaparece(tren(0.5, proxima_estacion_codigo="51113"), ahora=AHORA, simultaneos=4)
    assert evento.motivo == "llego_a_destino"


def test_motivo_obligatorio_solo_en_desaparece():
    base = {"tren_id": "x", "codigo_tren": "1", "segmento": "ld", "ts": AHORA}
    with pytest.raises(ValidationError):
        EventoRetraso(**base, tipo="desaparece")  # falta motivo
    with pytest.raises(ValidationError):
        EventoRetraso(**base, tipo="aparece", motivo="sin_senal")  # motivo fuera de lugar

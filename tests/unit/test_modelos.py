"""Tests de los modelos de dominio (esquema común): convenciones y reglas entre campos.

Se prueban sobre todo los VALIDADORES, que son la parte con lógica: si alguien cambia una regla
(p. ej. el relleno a 5 dígitos), estos tests lo detectan.
"""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from ccf.ingestion.modelos_fuente import CatalogoEstacionesRadar, FlotaRadar
from ccf.processing.modelos import (
    Cancelacion,
    Estacion,
    EstacionAfectada,
    EventoRetraso,
    Tren,
)

MADRID_INVIERNO = timezone(timedelta(hours=1))
AHORA = datetime(2026, 12, 2, 9, 40, tzinfo=UTC)


def tren_minimo(**cambios) -> dict:
    """Datos mínimos válidos de un Tren. Cada test cambia solo lo que quiere probar."""
    datos = {
        "codigo_tren": "13946", "segmento": "ld", "fecha_salida": date(2026, 12, 2),
        "producto": "AVE", "origen_codigo": "60000", "destino_codigo": "71801",
        "lat": 40.4, "lon": -3.7, "posicion_estimada": False, "obsoleto": False,
        "ts_posicion": AHORA, "ts_fuente": AHORA, "ts_ingesta": AHORA, "fuente": "radar",
    }
    datos.update(cambios)
    return datos


# -------------------------------------------------------------------------------------
# Códigos de estación
# -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [(4040, "04040"), ("4040", "04040"), ("05000", "05000"), (" 71801 ", "71801")],
)
def test_codigo_estacion_se_normaliza_a_5_digitos(entrada, esperado):
    assert Tren(**tren_minimo(origen_codigo=entrada)).origen_codigo == esperado


@pytest.mark.parametrize("entrada", ["ABC", "123456", "", True])
def test_codigo_estacion_invalido_falla(entrada):
    with pytest.raises(ValidationError):
        Tren(**tren_minimo(origen_codigo=entrada))


def test_estaciones_reales_quedan_con_5_digitos(cargar_fixture):
    """Con datos reales: el catálogo de Radar (códigos numéricos) produce códigos de 5 dígitos."""
    catalogo = CatalogoEstacionesRadar.model_validate(cargar_fixture("radar_estaciones.json"))
    for e in catalogo.stations:
        # Mapeo mínimo hecho a mano; la función de normalización real llegará en el siguiente paso.
        estacion = Estacion(
            codigo=e.code, nombre=e.name, lat=e.latitude, lon=e.longitude,
            es_cercanias=e.is_commuter, accesibilidad=e.accessible,
        )
        assert len(estacion.codigo) == 5 and estacion.codigo.isdigit()


# -------------------------------------------------------------------------------------
# Horas en UTC
# -------------------------------------------------------------------------------------


def test_hora_con_zona_se_convierte_a_utc():
    llegada = datetime(2026, 12, 2, 10, 7, tzinfo=MADRID_INVIERNO)  # 10:07 en Madrid
    tren = Tren(**tren_minimo(proxima_llegada=llegada))
    assert tren.proxima_llegada == datetime(2026, 12, 2, 9, 7, tzinfo=UTC)  # mismo instante
    assert tren.proxima_llegada.utcoffset() == timedelta(0)


def test_hora_sin_zona_falla():
    # ¿10:00 de Madrid o de UTC? Ambiguo: mejor un error que un desfase de una hora.
    with pytest.raises(ValidationError):
        Tren(**tren_minimo(ts_posicion=datetime(2026, 12, 2, 10, 0)))


def test_hora_real_de_radar_pasa_a_utc(cargar_fixture):
    flota = FlotaRadar.model_validate(cargar_fixture("radar_flota_ld.json"))
    t = next(t for t in flota.trains if t.next_station_arrival)
    tren = Tren(**tren_minimo(proxima_llegada=t.next_station_arrival))
    assert tren.proxima_llegada.tzinfo == UTC
    assert tren.proxima_llegada == t.next_station_arrival  # mismo instante, otra zona


# -------------------------------------------------------------------------------------
# Tren
# -------------------------------------------------------------------------------------


@pytest.mark.parametrize(("entrada", "esperado"), [("RENFE", "Renfe"), ("renfe ", "Renfe"), ("Ouigo", "Ouigo"), ("Nuevo", "Nuevo")])
def test_operador_normalizado(entrada, esperado):
    assert Tren(**tren_minimo(operador=entrada)).operador == esperado


def test_id_calculado_y_presente_en_dump():
    tren = Tren(**tren_minimo())
    assert tren.id == "ld-13946-2026-12-02"
    assert tren.model_dump()["id"] == "ld-13946-2026-12-02"  # así se guardará en la tabla


def test_id_no_se_puede_pasar_a_mano():
    # Al ser calculado, pasarlo es un campo desconocido -> error (extra="forbid").
    with pytest.raises(ValidationError):
        Tren(**tren_minimo(id="otro-id"))


def test_id_sigue_a_sus_partes():
    tren = Tren(**tren_minimo())
    tren.fecha_salida = date(2026, 12, 3)
    assert tren.id == "ld-13946-2026-12-03"


def test_nombre_de_origen_opcional():
    assert Tren(**tren_minimo()).origen_nombre is None


def test_campo_con_errata_falla():
    with pytest.raises(ValidationError):
        Tren(**tren_minimo(retraso_mins=5))


def test_asignacion_tambien_se_valida():
    tren = Tren(**tren_minimo())
    with pytest.raises(ValidationError):
        tren.lat = 200  # fuera de rango


@pytest.mark.parametrize("segmento", ["cercania", "LD", "md"])
def test_segmento_fuera_de_lista_falla(segmento):
    with pytest.raises(ValidationError):
        Tren(**tren_minimo(segmento=segmento))


# -------------------------------------------------------------------------------------
# EventoRetraso
# -------------------------------------------------------------------------------------


def evento(**cambios) -> dict:
    datos = {"tren_id": "ld-13946-2026-12-02", "codigo_tren": "13946", "segmento": "ld",
             "tipo": "cambio_retraso", "ts": AHORA, "retraso_anterior_min": 5, "retraso_min": 12}
    datos.update(cambios)
    return datos


def test_cambio_de_retraso_valido():
    assert EventoRetraso(**evento()).retraso_min == 12


@pytest.mark.parametrize("cambios", [{"retraso_min": None}, {"retraso_anterior_min": None}, {"retraso_min": 5}])
def test_cambio_de_retraso_incoherente_falla(cambios):
    with pytest.raises(ValidationError):
        EventoRetraso(**evento(**cambios))


def test_aparece_no_necesita_retraso_anterior():
    assert EventoRetraso(**evento(tipo="aparece", retraso_anterior_min=None)).tipo == "aparece"


# -------------------------------------------------------------------------------------
# Cancelacion
# -------------------------------------------------------------------------------------


def cancelacion(**cambios) -> dict:
    datos = {"trip_id": "0019412026-12-02", "segmento": "ld", "fecha_salida": date(2026, 12, 2),
             "codigo_tren": "00194", "primera_vez_vista": AHORA, "ts_fuente": AHORA, "vigente": True}
    datos.update(cambios)
    return datos


def test_cancelacion_ld_id_lleva_la_fecha_del_feed():
    # La fecha del trip_id LD es interna de Renfe (no la del tren): el id usa fecha_salida.
    assert Cancelacion(**cancelacion(trip_id="0019412026-12-01")).id == "0019412026-12-01-2026-12-02"


def test_cancelacion_cercanias_id_lleva_fecha():
    c = Cancelacion(**cancelacion(trip_id="1035X20448C4b", segmento="cercanias", codigo_tren=None))
    assert c.id == "1035X20448C4b-2026-12-02"  # el mismo viaje otro día tendría otro id


def test_cancelacion_ld_sin_codigo_falla():
    with pytest.raises(ValidationError):
        Cancelacion(**cancelacion(codigo_tren=None))


# -------------------------------------------------------------------------------------
# EstacionAfectada (Incidencia)
# -------------------------------------------------------------------------------------


def test_estacion_afectada_sin_codigo_y_con_codigo():
    assert EstacionAfectada(nombre="MADRID-CHAMARTIN", lat=40.47, lon=-3.68).codigo is None
    assert EstacionAfectada(nombre="Chamartín", codigo=17000).codigo == "17000"

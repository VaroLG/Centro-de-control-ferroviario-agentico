"""Tests de los modelos de fuente con respuestas REALES recortadas (tests/fixtures/).

Qué protegen: que los modelos sigan leyendo lo que de verdad mandan las APIs, incluidos los casos
raros. Si un cambio en un modelo rompe la lectura de, p. ej., Cercanías sin nombre de origen,
el test falla antes de que el problema llegue a la UI.
"""

import re

import pytest
from pydantic import BaseModel, ValidationError

from ccf.ingestion.modelos_fuente import (
    AvisosServicioTrenalia,
    CatalogoEstacionesRadar,
    FeedTripUpdates,
    FlotaRadar,
    IncidenciasTrenalia,
    ParadasTrenRadar,
    TrenesTrenalia,
    TrenRadar,
)

# -------------------------------------------------------------------------------------
# 1. Cada fixture valida entera con su modelo
# -------------------------------------------------------------------------------------
# `parametrize` ejecuta el mismo test una vez por cada pareja (archivo, modelo):
# en el informe de pytest aparecen como 9 tests distintos.
CASOS = [
    ("radar_flota_ld.json", FlotaRadar),
    ("radar_flota_cercanias.json", FlotaRadar),
    ("radar_estaciones.json", CatalogoEstacionesRadar),
    ("radar_paradas_tren.json", ParadasTrenRadar),
    ("trenalia_trenes.json", TrenesTrenalia),
    ("trenalia_incidencias.json", IncidenciasTrenalia),
    ("trenalia_avisos_servicio.json", AvisosServicioTrenalia),
    ("renfe_trip_updates_ld.json", FeedTripUpdates),
    ("renfe_trip_updates_cercanias.json", FeedTripUpdates),
]


@pytest.mark.parametrize(("archivo", "modelo"), CASOS)
def test_fixture_real_valida(cargar_fixture, archivo: str, modelo: type[BaseModel]):
    # model_validate recibe el dict del JSON; si algo no encaja, lanza ValidationError y el test falla.
    resultado = modelo.model_validate(cargar_fixture(archivo))
    assert resultado is not None


# -------------------------------------------------------------------------------------
# 2. RadarDeTrenes: casos raros
# -------------------------------------------------------------------------------------


def test_radar_cercanias_sin_nombre_origen_es_none(cargar_fixture):
    flota = FlotaRadar.model_validate(cargar_fixture("radar_flota_cercanias.json"))
    sin_origen = [t for t in flota.trains if t.origin_name is None]
    assert sin_origen, "el fixture debe incluir un tren sin originName"
    # El código sí llega siempre: con él se rellenará el nombre desde el catálogo de estaciones.
    assert all(t.origin_code for t in sin_origen)


def test_radar_ld_detecta_tren_obsoleto(cargar_fixture):
    flota = FlotaRadar.model_validate(cargar_fixture("radar_flota_ld.json"))
    obsoletos = [t for t in flota.trains if t.stale]
    assert obsoletos and obsoletos[0].stale_since is not None
    # Los que no traen el campo quedan como "no obsoletos" (valor por defecto False).
    assert any(not t.stale for t in flota.trains)


def test_radar_horas_con_zona_y_nanosegundos(cargar_fixture):
    flota = FlotaRadar.model_validate(cargar_fixture("radar_flota_ld.json"))
    # "2026-12-02T09:40:08.934326405Z": 9 decimales; Python solo guarda 6 (microsegundos).
    assert flota.updated_at.tzinfo is not None
    tren = next(t for t in flota.trains if t.next_station_arrival)
    # Llega en hora de Madrid: el desfase es +1 h en invierno. Aquí NO se convierte (lo hace el dominio).
    assert tren.next_station_arrival.utcoffset().total_seconds() == 3600


def test_radar_codigo_estacion_llega_como_numero(cargar_fixture):
    catalogo = CatalogoEstacionesRadar.model_validate(cargar_fixture("radar_estaciones.json"))
    assert all(isinstance(e.code, int) for e in catalogo.stations)
    assert any(e.code < 10000 for e in catalogo.stations)  # p. ej. 4040 -> "04040" en dominio


def test_radar_paradas_en_milisegundos(cargar_fixture):
    paradas = ParadasTrenRadar.model_validate(cargar_fixture("radar_paradas_tren.json"))
    primera = paradas.detail.stops[0]
    # Un epoch en ms de 2026 tiene 13 cifras; en segundos tendría 10.
    assert len(str(primera.departure_time)) == 13


def test_tren_radar_sin_train_code_falla():
    # El código de tren es la clave de unión entre fuentes: sin él el tren no sirve.
    with pytest.raises(ValidationError):
        TrenRadar.model_validate({"id": "ld-1", "type": "long_distance", "latitude": 40.0})


def test_campos_desconocidos_se_ignoran():
    datos = {
        "id": "ld-1", "trainCode": "00190", "type": "long_distance", "latitude": 40.0,
        "longitude": -3.7, "timestamp": "2026-12-02T09:00:00Z", "originCode": "60000",
        "destinationCode": "71801", "productName": "AVE",
        "campoQueRadarAnadeMananaSinAvisar": 123,
    }
    tren = TrenRadar.model_validate(datos)
    assert not hasattr(tren, "campoQueRadarAnadeMananaSinAvisar")
    assert tren.train_code == "00190"  # los ceros a la izquierda se conservan (es texto)


# -------------------------------------------------------------------------------------
# 3. Trenalia: casos raros
# -------------------------------------------------------------------------------------


def test_trenalia_retraso_nulo_y_operador_sin_normalizar(cargar_fixture):
    trenes = TrenesTrenalia.model_validate(cargar_fixture("trenalia_trenes.json")).trains
    assert any(t.delay is None for t in trenes)
    # La capa de fuente NO normaliza: "RENFE" llega tal cual (el dominio lo pasará a "Renfe").
    assert {"Renfe", "RENFE", "Ouigo"} <= {t.company for t in trenes}


def test_trenalia_aviso_con_estaciones_y_trenes(cargar_fixture):
    avisos = AvisosServicioTrenalia.model_validate(cargar_fixture("trenalia_avisos_servicio.json")).alerts
    con_estaciones = next(a for a in avisos if a.stations)
    assert con_estaciones.stations[0].name  # nombre, no código
    con_trenes = next(a for a in avisos if a.trains)
    assert con_trenes.trains[0].matched  # código de tren reconocido por Trenalia


def test_trenalia_periodo_lee_campo_from(cargar_fixture):
    avisos = AvisosServicioTrenalia.model_validate(cargar_fixture("trenalia_avisos_servicio.json")).alerts
    assert any(a.period and a.period.desde for a in avisos)


# -------------------------------------------------------------------------------------
# 4. Renfe Data: cancelaciones
# -------------------------------------------------------------------------------------


def _cancelados(feed: FeedTripUpdates) -> list[str]:
    return [
        e.trip_update.trip.trip_id
        for e in feed.entity
        if e.trip_update and e.trip_update.trip.schedule_relationship == "CANCELED"
    ]


def test_renfe_ld_cancelaciones(cargar_fixture):
    feed = FeedTripUpdates.model_validate(cargar_fixture("renfe_trip_updates_ld.json"))
    cancelados = _cancelados(feed)
    assert len(cancelados) == 15  # todas las de la captura del 2026-12-02 10:57
    # Formato LD: 5 cifras de código + 1 cifra + fecha AAAA-MM-DD
    assert all(len(t) == 16 and re.fullmatch(r"\d{6}\d{4}-\d{2}-\d{2}", t) for t in cancelados)
    assert isinstance(feed.header.timestamp, int)  # llegaba como texto "1796205461"


def test_renfe_cercanias_cancelaciones_sin_fecha(cargar_fixture):
    feed = FeedTripUpdates.model_validate(cargar_fixture("renfe_trip_updates_cercanias.json"))
    cancelados = _cancelados(feed)
    assert len(cancelados) == 4
    # Cercanías: tripId sin fecha. Se busca el patrón AAAA-MM-DD (no "2026" a secas: el tren
    # 1035X20262C4a contiene "2026" por casualidad y daría un falso positivo).
    assert not any(re.search(r"\d{4}-\d{2}-\d{2}", t) for t in cancelados)


def test_renfe_trip_especial_no_rompe(cargar_fixture):
    feed = FeedTripUpdates.model_validate(cargar_fixture("renfe_trip_updates_ld.json"))
    anadidos = [e for e in feed.entity if e.trip_update.trip.schedule_relationship == "ADDED"]
    assert anadidos[0].trip_update.trip.trip_id.startswith("SPECIAL_")

"""Tests de la validación tren a tren y de la normalización fuente -> dominio, con fixtures reales."""

import copy
import logging
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from ccf.ingestion.modelos_fuente import (
    CatalogoEstacionesRadar,
    FeedTripUpdates,
    FlotaRadar,
    ParadasTrenRadar,
)
from ccf.processing.normalizacion import (
    cancelaciones_desde_feed,
    dia_en_madrid,
    estacion_desde_radar,
    fecha_salida_desde_paradas,
    observacion_desde_radar,
    tren_desde_radar,
)
from ccf.processing.validacion import normalizar_cada, validar_respuesta

AHORA = datetime(2026, 12, 2, 9, 40, 30, tzinfo=UTC)
HOY = date(2026, 12, 2)

# =====================================================================================
# Validación tren a tren
# =====================================================================================


def test_respuesta_buena_no_descarta_nada(cargar_fixture):
    datos = cargar_fixture("radar_flota_cercanias.json")
    flota, descartados = validar_respuesta(datos, FlotaRadar, "trains")
    assert descartados == []
    assert len(flota.trains) == len(datos["trains"])


def test_un_tren_roto_no_tumba_la_instantanea(cargar_fixture, caplog):
    datos = copy.deepcopy(cargar_fixture("radar_flota_cercanias.json"))  # copia: no tocar el original
    roto = datos["trains"][0]
    roto["latitude"] = "no-es-un-numero"

    # caplog: fixture de pytest que captura los mensajes de log durante el test.
    with caplog.at_level(logging.WARNING):
        flota, descartados = validar_respuesta(datos, FlotaRadar, "trains")

    assert len(flota.trains) == len(datos["trains"]) - 1  # el resto entra
    assert len(descartados) == 1
    assert descartados[0].codigo_tren == roto["trainCode"]  # sabemos qué tren se perdió
    assert "latitude" in descartados[0].motivo
    assert caplog.records[0].evento == "elemento_descartado"  # campo estructurado del aviso


def test_tren_roto_sin_codigo_se_descarta_igual(cargar_fixture):
    datos = copy.deepcopy(cargar_fixture("radar_flota_ld.json"))
    del datos["trains"][0]["trainCode"]
    _, descartados = validar_respuesta(datos, FlotaRadar, "trains")
    assert descartados[0].codigo_tren is None


def test_sobre_roto_rechaza_la_respuesta(cargar_fixture):
    # Sin updatedAt no sabemos de cuándo es la flota: esa respuesta no se puede usar.
    datos = copy.deepcopy(cargar_fixture("radar_flota_ld.json"))
    del datos["updatedAt"]
    with pytest.raises(ValidationError):
        validar_respuesta(datos, FlotaRadar, "trains")


# =====================================================================================
# RadarDeTrenes -> Tren / ObservacionFuente / Estacion
# =====================================================================================


def _trenes(cargar_fixture, archivo, nombres=None):
    flota = FlotaRadar.model_validate(cargar_fixture(archivo))
    resultado = normalizar_cada(
        flota.trains,
        lambda t: tren_desde_radar(
            t, fecha_salida=HOY, ts_fuente=flota.updated_at, ts_ingesta=AHORA, nombres_estaciones=nombres
        ),
        codigo=lambda t: t.train_code,
        origen="test",
    )
    return flota, resultado


@pytest.mark.parametrize("archivo", ["radar_flota_ld.json", "radar_flota_cercanias.json"])
def test_toda_la_flota_real_se_normaliza(cargar_fixture, archivo):
    flota, resultado = _trenes(cargar_fixture, archivo)
    assert resultado.descartados == []
    assert len(resultado.validos) == len(flota.trains)


def test_tren_ld_campos_principales(cargar_fixture):
    _, resultado = _trenes(cargar_fixture, "radar_flota_ld.json")
    tren = resultado.validos[0]
    assert tren.segmento == "ld"
    assert tren.id == f"ld-{tren.codigo_tren}-2026-12-02"
    assert tren.posicion_estimada is False
    assert tren.fuente == "radar"
    assert tren.proxima_llegada is None or tren.proxima_llegada.tzinfo == UTC
    assert any(t.obsoleto for t in resultado.validos)  # el tren 'stale' del fixture


def test_tren_cercanias_unifica_ultima_estacion_y_nucleo(cargar_fixture):
    flota, resultado = _trenes(cargar_fixture, "radar_flota_cercanias.json")
    original, tren = flota.trains[0], resultado.validos[0]
    assert tren.ultima_estacion_codigo == original.current_station_code  # en LD sería previous
    assert tren.posicion_estimada is True
    assert tren.trip_id == original.trip_id  # para unir con cancelaciones de Renfe
    assert {t.nucleo for t in resultado.validos} >= {"Sevilla"}  # clusterCode "30"


def test_nombre_que_falta_se_rellena_con_el_catalogo(cargar_fixture):
    # En el fixture, el tren 23811 llega sin originName (código de origen 51101).
    sin_catalogo = _trenes(cargar_fixture, "radar_flota_cercanias.json")[1].validos
    assert next(t for t in sin_catalogo if t.codigo_tren == "23811").origen_nombre is None

    con_catalogo = _trenes(cargar_fixture, "radar_flota_cercanias.json", {"51101": "Estación de prueba"})[1].validos
    assert next(t for t in con_catalogo if t.codigo_tren == "23811").origen_nombre == "Estación de prueba"


def test_destino_vacio_queda_desconocido(cargar_fixture):
    # Caso real: el tren 91559 (C2) llega con destinationCode "" y sin destinationName.
    flota, resultado = _trenes(cargar_fixture, "radar_flota_cercanias.json")
    assert next(t for t in flota.trains if t.train_code == "91559").destination_code == ""
    tren = next(t for t in resultado.validos if t.codigo_tren == "91559")  # entra, no se descarta
    assert tren.destino_codigo is None and tren.destino_nombre is None
    assert tren.lat is not None  # su posición sigue siendo útil


def test_tipo_de_tren_desconocido_se_descarta(cargar_fixture):
    datos = copy.deepcopy(cargar_fixture("radar_flota_ld.json"))
    datos["trains"][0]["type"] = "hyperloop"
    flota = FlotaRadar.model_validate(datos)  # la LECTURA acepta el tipo nuevo (es str)...
    resultado = normalizar_cada(
        flota.trains,
        lambda t: tren_desde_radar(t, fecha_salida=HOY, ts_fuente=flota.updated_at, ts_ingesta=AHORA),
        codigo=lambda t: t.train_code,
        origen="test",
    )
    assert len(resultado.descartados) == 1  # ...pero la TRADUCCIÓN no sabe a qué segmento va
    assert "hyperloop" in resultado.descartados[0].motivo


def test_observacion_de_radar(cargar_fixture):
    flota = FlotaRadar.model_validate(cargar_fixture("radar_flota_ld.json"))
    t = flota.trains[0]
    obs = observacion_desde_radar(t, tren_id="ld-x-2026-12-02", ts_fuente=flota.updated_at, ts_ingesta=AHORA)
    assert obs.fuente == "radar" and obs.retraso_min == t.delay_minutes
    assert obs.ts_fuente == flota.updated_at


def test_estaciones_del_catalogo_real(cargar_fixture):
    catalogo = CatalogoEstacionesRadar.model_validate(cargar_fixture("radar_estaciones.json"))
    estaciones = [estacion_desde_radar(e) for e in catalogo.stations]
    assert all(len(e.codigo) == 5 for e in estaciones)


# =====================================================================================
# Fecha de salida y día en Madrid
# =====================================================================================


def test_fecha_salida_desde_paradas_reales(cargar_fixture):
    # Tren 17021: sale de 35400 a las 05:10 UTC (06:10 en Madrid) del 2 de diciembre.
    paradas = ParadasTrenRadar.model_validate(cargar_fixture("radar_paradas_tren.json"))
    assert fecha_salida_desde_paradas(paradas) == HOY


def test_dia_en_madrid_cruza_la_medianoche():
    # 23:30 UTC del día 1 son las 00:30 del día 2 en Madrid: el tren es "del día 2".
    assert dia_en_madrid(datetime(2026, 12, 1, 23, 30, tzinfo=UTC)) == HOY


# =====================================================================================
# Renfe Data -> Cancelacion
# =====================================================================================


def test_cancelaciones_ld_reales(cargar_fixture):
    feed = FeedTripUpdates.model_validate(cargar_fixture("renfe_trip_updates_ld.json"))
    resultado = cancelaciones_desde_feed(feed, segmento="ld", ts_ingesta=AHORA)
    assert resultado.descartados == []
    assert len(resultado.validos) == 15
    c = resultado.validos[0]
    assert len(c.codigo_tren) == 5 and c.id == c.trip_id
    # El feed conserva cancelaciones del día anterior: hay fechas del 1 y del 2.
    assert {c.fecha_salida for c in resultado.validos} == {date(2026, 12, 1), HOY}


def test_cancelaciones_cercanias_reales(cargar_fixture):
    feed = FeedTripUpdates.model_validate(cargar_fixture("renfe_trip_updates_cercanias.json"))
    resultado = cancelaciones_desde_feed(feed, segmento="cercanias", ts_ingesta=AHORA)
    assert len(resultado.validos) == 4
    c = resultado.validos[0]
    assert c.codigo_tren is None  # se rellenará al cruzar con Radar por trip_id
    assert c.fecha_salida == HOY  # día del feed (09:57 UTC) en Madrid
    assert c.id == f"{c.trip_id}-2026-12-02"


def test_trip_id_ld_con_formato_raro_se_descarta(cargar_fixture):
    datos = copy.deepcopy(cargar_fixture("renfe_trip_updates_ld.json"))
    cancelada = next(e for e in datos["entity"] if e["tripUpdate"]["trip"].get("scheduleRelationship") == "CANCELED")
    cancelada["tripUpdate"]["trip"]["tripId"] = "FORMATO_NUEVO_123"
    feed = FeedTripUpdates.model_validate(datos)
    resultado = cancelaciones_desde_feed(feed, segmento="ld", ts_ingesta=AHORA)
    assert len(resultado.validos) == 14 and len(resultado.descartados) == 1

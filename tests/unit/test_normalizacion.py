"""Tests de la validación tren a tren y de la normalización fuente -> dominio, con fixtures reales."""

import copy
import logging
from datetime import UTC, date, datetime, timedelta

import pytest
from pydantic import ValidationError

from ccf.ingestion.modelos_fuente import (
    AvisosServicioTrenalia,
    CatalogoEstacionesRadar,
    FeedTripUpdates,
    FlotaRadar,
    IncidenciasTrenalia,
    ParadasTrenRadar,
    TrenesTrenalia,
)
from ccf.processing.modelos import Estacion, EventoRetraso, copiar_validado
from ccf.processing.normalizacion import (
    UMBRAL_CONGELADO,
    cancelaciones_desde_feed,
    codigo_por_coordenadas,
    congelado_por_posicion,
    dia_en_madrid,
    distancia_m,
    estacion_desde_radar,
    fecha_salida_desde_paradas,
    incidencias_desde_trenalia,
    observacion_desde_radar,
    observacion_desde_trenalia,
    parece_congelado,
    quietud_desde_eventos,
    recorrido_desde_paradas,
    seguir_congelado,
    seguir_quietud,
    sin_vaiven,
    tren_desde_radar,
    tren_desde_trenalia,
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


def test_recorrido_desde_paradas_reales(cargar_fixture):
    # Las 15 paradas del 17021 en orden (1 = origen), con las horas PREVISTAS pasadas de milisegundos a UTC.
    paradas = ParadasTrenRadar.model_validate(cargar_fixture("radar_paradas_tren.json"))
    recorrido = recorrido_desde_paradas(paradas, tren_id="ld-17021-2026-12-02")

    assert [p.orden for p in recorrido] == list(range(1, 16))
    assert {p.tren_id for p in recorrido} == {"ld-17021-2026-12-02"}
    origen, destino = recorrido[0], recorrido[-1]
    assert (origen.estacion_codigo, origen.estacion_nombre, origen.tipo_parada) == ("35400", "Cáceres", "COMMERCIAL_STOP")
    assert origen.salida_prevista == datetime(2026, 12, 2, 5, 10, tzinfo=UTC)
    assert destino.llegada_prevista == datetime(2026, 12, 2, 10, 34, tzinfo=UTC)


def test_paradas_sin_llegada_en_origen_ni_salida_en_destino(cargar_fixture):
    # 00605 Madrid -> Pamplona (2026-12-10): Radar ya no da la llegada del origen ni la salida del destino.
    # Antes eran obligatorias y se rechazaba /stops entero: ningún LD tenía fecha de /stops ni recorrido.
    paradas = ParadasTrenRadar.model_validate(cargar_fixture("radar_paradas_tren_2026-12-10.json"))
    assert fecha_salida_desde_paradas(paradas) == date(2026, 12, 10)

    recorrido = recorrido_desde_paradas(paradas, tren_id="ld-00605-2026-12-10")
    origen, destino = recorrido[0], recorrido[-1]
    assert origen.llegada_prevista is None
    assert origen.salida_prevista == datetime(2026, 12, 10, 9, 32, tzinfo=UTC)
    assert destino.llegada_prevista == datetime(2026, 12, 10, 12, 59, tzinfo=UTC)
    assert destino.salida_prevista is None
    assert recorrido[1].estacion_codigo == "04007"  # Radar lo da con 4 cifras


def test_recorrido_con_horas_incoherentes_se_guarda_sin_horas(cargar_fixture, caplog):
    # 15702 (2026-12-10): Radar dio el origen el día 10 y el resto de paradas el 11, fuera de orden. Con esas horas
    # el agente veía "ya pasó por Sils" a una hora de mañana y se contradecía (155 s razonando). Estaciones y orden
    # siguen valiendo ("ya ha pasado" no usa la hora); las horas no.
    datos = cargar_fixture("radar_paradas_tren_2026-12-10.json")
    un_dia = 24 * 3600 * 1000
    for parada in datos["detail"]["stops"][1:]:
        for campo in ("arrivalTime", "departureTime"):
            if campo in parada:
                parada[campo] += un_dia
    recorrido = recorrido_desde_paradas(ParadasTrenRadar.model_validate(datos), tren_id="ld-00605-2026-12-10")
    assert [p.estacion_codigo for p in recorrido][:2] == ["60000", "04007"] and len(recorrido) == 6
    assert all(p.llegada_prevista is None and p.salida_prevista is None for p in recorrido)
    assert any(getattr(r, "evento", None) == "recorrido_horas_incoherentes" for r in caplog.records)


def test_fecha_salida_de_la_primera_parada_con_salida(cargar_fixture):
    datos = cargar_fixture("radar_paradas_tren_2026-12-10.json")
    del datos["detail"]["stops"][0]["departureTime"]  # origen sin ninguna hora, como en el 00606
    paradas = ParadasTrenRadar.model_validate(datos)
    assert fecha_salida_desde_paradas(paradas) == date(2026, 12, 10)  # la de Guadalajara (10:03 UTC)


def test_sin_ninguna_salida_prevista_no_hay_fecha(cargar_fixture):
    # 00606: ninguna parada trae hora prevista. ValueError -> el bucle lo cuenta como fallo de /stops.
    paradas = ParadasTrenRadar.model_validate(cargar_fixture("radar_paradas_origen_sin_horas.json"))
    with pytest.raises(ValueError, match="salida"):
        fecha_salida_desde_paradas(paradas)
    recorrido = recorrido_desde_paradas(paradas, tren_id="ld-00606-2026-12-10")
    assert [p.estacion_codigo for p in recorrido] == ["80100", "81202", "60000"]
    assert all(p.llegada_prevista is None and p.salida_prevista is None for p in recorrido)


def test_congelado_misma_posicion_20_min_con_retraso_al_ritmo_del_reloj():
    # Notebook 07: Radar da Cercanías "congelados" (coordenadas fijas y retraso que sube con el reloj).
    q = seguir_quietud(None, 41.77, 2.67, 2, AHORA)
    q = seguir_quietud(q, 41.77, 2.67, 12, AHORA + timedelta(minutes=10))  # misma posición: no reinicia
    assert q.desde == AHORA and q.retraso_desde == 2
    assert not congelado_por_posicion(q, 21, AHORA + timedelta(minutes=19))  # aún no son 20 min
    assert congelado_por_posicion(q, 22, AHORA + timedelta(minutes=20))  # +20 en 20 min
    assert not congelado_por_posicion(q, 12, AHORA + timedelta(minutes=20))  # +10 en 20: quieto, no congelado
    assert not congelado_por_posicion(q, None, AHORA + timedelta(minutes=30))  # sin retraso no se sabe

    movido = seguir_quietud(q, 41.78, 2.67, 30, AHORA + timedelta(minutes=25))  # se movió: vuelve a contar
    assert movido.desde == AHORA + timedelta(minutes=25) and movido.retraso_desde == 30


def test_congelado_se_mantiene_mientras_no_se_mueva():
    """Fase 11 (15255, 18-dic): 6 h en la misma posición, pero su retraso dejó de subir a las 14:42 y la regla, que se
    recalculaba en cada vuelta, lo dio por bueno con 295 min. Marcado una vez, sigue marcado hasta que se mueva."""
    q = seguir_congelado(seguir_quietud(None, 41.77, 2.67, 2, AHORA), 22, AHORA + timedelta(minutes=20))
    assert q.congelado
    q = seguir_congelado(seguir_quietud(q, 41.77, 2.67, 22, AHORA + timedelta(hours=3)), 22, AHORA + timedelta(hours=3))
    assert q.congelado  # el retraso ya no sube, pero no se ha movido
    movido = seguir_congelado(seguir_quietud(q, 41.78, 2.67, 22, AHORA + timedelta(hours=4)), 22, AHORA + timedelta(hours=4))
    assert not movido.congelado  # se movió: la marca se va con la quietud


def _ev15255(tipo: str, minuto: int, retraso: int | None, lat: float = 41.772274, **campos) -> EventoRetraso:
    if tipo == "cambio_retraso":
        campos.setdefault("retraso_anterior_min", 0)  # el modelo lo exige; aquí no importa su valor
    return EventoRetraso(tren_id="cercanias-15255-2026-12-02", codigo_tren="15255", segmento="cercanias", tipo=tipo,
                         ts=AHORA + timedelta(minutes=minuto), retraso_min=retraso, lat=lat, lon=2.6740794, **campos)


def test_quietud_desde_eventos_recupera_la_marca_al_reiniciar():
    # El 15255 real: quieto desde que apareció, retraso de 0 a 294 y luego parado. Al reiniciar, sigue congelado.
    eventos = [_ev15255("aparece", 0, 0), _ev15255("cambio_retraso", 17, 2), _ev15255("cambio_retraso", 309, 294)]
    q = quietud_desde_eventos(eventos)
    assert (q.desde, q.retraso_desde, q.congelado) == (AHORA, 0, True)


def test_quietud_desde_eventos_cuenta_desde_la_ultima_vez_que_se_movio():
    eventos = [_ev15255("aparece", 0, 0, lat=41.70), _ev15255("cambio_retraso", 10, 3), _ev15255("cambio_retraso", 15, 5)]
    q = quietud_desde_eventos(eventos)
    assert (q.desde, q.retraso_desde, q.congelado) == (AHORA + timedelta(minutes=10), 3, False)


def test_quietud_desde_eventos_empieza_de_nuevo_tras_desaparecer():
    eventos = [_ev15255("aparece", 0, 0), _ev15255("cambio_retraso", 60, 60),
               _ev15255("desaparece", 70, None, retraso_anterior_min=60, motivo="sin_senal"), _ev15255("aparece", 90, 61)]
    q = quietud_desde_eventos(eventos)
    assert (q.desde, q.congelado) == (AHORA + timedelta(minutes=90), False)
    assert quietud_desde_eventos([]) is None


def test_vaiven_a_la_estacion_anterior_se_ignora_hasta_5_min(cargar_fixture):
    """Renfe devuelve a veces un Cercanías a la estación anterior ~40 s, con otro retraso (medir_vaiven.py: el 17 % de
    los Cercanías del 2026-12-11; el 75329 pasó de Príncipe Pío a Aravaca y volvió). Esa vuelta se ignora; si dura 5 min, vale."""
    ANTES, AHORA_EN, DESPUES = "10001", "10000", "18005"  # los del 75329
    base = _trenes(cargar_fixture, "radar_flota_cercanias.json")[1].validos[0]

    def visto(ultima, proxima, retraso, segundos):
        ts = AHORA + timedelta(seconds=segundos)
        return copiar_validado(base, {"ultima_estacion_codigo": ultima, "proxima_estacion_codigo": proxima,
                                      "retraso_min": retraso, "ts_ingesta": ts}), ts

    avance, _ = sin_vaiven(None, *visto(ANTES, AHORA_EN, 41, 0))
    avance, _ = sin_vaiven(avance, *visto(AHORA_EN, DESPUES, 41, 20))
    avance, tren = sin_vaiven(avance, *visto(ANTES, AHORA_EN, 44, 40))  # vuelve atrás: se queda donde estaba, con 41
    assert (tren.ultima_estacion_codigo, tren.proxima_estacion_codigo, tren.retraso_min) == (AHORA_EN, DESPUES, 41)
    assert tren.ts_ingesta == AHORA + timedelta(seconds=40) and avance.atras_desde is not None  # el dato sigue vivo
    avance, tren = sin_vaiven(avance, *visto(AHORA_EN, DESPUES, 42, 60))  # regresa: vale el nuevo
    assert tren.retraso_min == 42 and avance.atras_desde is None

    avance, _ = sin_vaiven(avance, *visto(ANTES, AHORA_EN, 44, 80))
    avance, tren = sin_vaiven(avance, *visto(ANTES, AHORA_EN, 45, 80 + 5 * 60))  # 5 min atrás: la fuente corrigió de verdad
    assert (tren.ultima_estacion_codigo, tren.retraso_min) == (ANTES, 45)
    avance, tren = sin_vaiven(avance, *visto(AHORA_EN, DESPUES, 46, 400))  # y desde ahí sigue avanzando con normalidad
    assert tren.ultima_estacion_codigo == AHORA_EN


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
    assert len(c.codigo_tren) == 5 and c.id == f"{c.trip_id}-2026-12-02"
    # La fecha del tripId (casi todas "2026-12-01") NO es la del tren: todas van al día del feed.
    assert {c.fecha_salida for c in resultado.validos} == {HOY}
    assert any(c.trip_id.endswith("2026-12-01") for c in resultado.validos)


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


# =====================================================================================
# Trenalia -> Tren / ObservacionFuente
# =====================================================================================


def _trenes_trenalia(cargar_fixture):
    respuesta = TrenesTrenalia.model_validate(cargar_fixture("trenalia_trenes.json"))
    resultado = normalizar_cada(
        respuesta.trains,
        lambda t: tren_desde_trenalia(t, fecha_salida=HOY, ts_fuente=respuesta.generated_at, ts_ingesta=AHORA),
        codigo=lambda t: t.id,
        origen="test",
    )
    return respuesta, resultado


def test_todos_los_trenes_reales_de_trenalia_se_normalizan(cargar_fixture):
    respuesta, resultado = _trenes_trenalia(cargar_fixture)
    assert resultado.descartados == []
    assert len(resultado.validos) == len(respuesta.trains)


def test_trenalia_operador_categoria_y_codigos(cargar_fixture):
    _, resultado = _trenes_trenalia(cargar_fixture)
    assert "RENFE" not in {t.operador for t in resultado.validos}  # normalizado a "Renfe"
    ouigo = next(t for t in resultado.validos if t.operador == "Ouigo")
    assert ouigo.categoria == "AV" and ouigo.segmento == "ld"
    assert all(len(t.origen_codigo) == 5 for t in resultado.validos)  # llegaban como número
    assert all(t.fuente == "trenalia" for t in resultado.validos)


def test_trenalia_marca_posicion_de_horario(cargar_fixture):
    respuesta, resultado = _trenes_trenalia(cargar_fixture)
    for original, tren in zip(respuesta.trains, resultado.validos, strict=True):
        assert tren.posicion_horario is (not original.live)
    assert any(t.posicion_horario for t in resultado.validos)  # el fixture tiene alguno


def test_observacion_de_trenalia_con_retraso_nulo(cargar_fixture):
    respuesta = TrenesTrenalia.model_validate(cargar_fixture("trenalia_trenes.json"))
    t = next(t for t in respuesta.trains if t.delay is None)
    obs = observacion_desde_trenalia(t, tren_id="ld-x-2026-12-02", ts_fuente=respuesta.generated_at, ts_ingesta=AHORA)
    assert obs.fuente == "trenalia" and obs.retraso_min is None


# =====================================================================================
# Trenalia -> Incidencia
# =====================================================================================


def _catalogo(cargar_fixture):
    catalogo = CatalogoEstacionesRadar.model_validate(cargar_fixture("radar_estaciones.json"))
    return [estacion_desde_radar(e) for e in catalogo.stations]


def _incidencias(cargar_fixture, estaciones):
    incidencias = IncidenciasTrenalia.model_validate(cargar_fixture("trenalia_incidencias.json"))
    avisos = AvisosServicioTrenalia.model_validate(cargar_fixture("trenalia_avisos_servicio.json"))
    return incidencias_desde_trenalia(incidencias, avisos, estaciones=estaciones, ts_ingesta=AHORA)


def test_incidencias_reales_se_normalizan(cargar_fixture):
    resultado = _incidencias(cargar_fixture, _catalogo(cargar_fixture))
    assert resultado.descartados == []
    assert len(resultado.validos) == 12
    assert all(i.segmento == "cercanias" for i in resultado.validos)  # Renfe Cercanías / Rodalies


def test_incidencia_programada_no_esta_activa(cargar_fixture):
    # AVISO_529806: obras en la C4a del 5 al 8 de diciembre (capturado el día 2) -> programada.
    por_id = {i.id: i for i in _incidencias(cargar_fixture, []).validos}
    obra = por_id["AVISO_529806"]
    assert obra.activa is False and obra.es_obra is True
    assert obra.lineas == ["C4", "C4A", "C4B"]  # del aviso, más completo que el campo line
    assert por_id["AVISO_483553"].activa is True


def test_incidencia_sin_aviso_usa_solo_incidents(cargar_fixture):
    # Hay 2 incidencias en el fixture sin aviso emparejado: entran sin severidad ni núcleo.
    resultado = _incidencias(cargar_fixture, [])
    sin_aviso = [i for i in resultado.validos if i.severidad is None]
    assert len(sin_aviso) == 2


def test_estaciones_afectadas_y_codigo_por_coordenadas(cargar_fixture):
    incidencia = next(i for i in _incidencias(cargar_fixture, []).validos if i.estaciones)
    assert incidencia.estaciones[0].nombre and incidencia.estaciones[0].codigo is None  # sin catálogo

    estacion = Estacion(codigo="17000", nombre="Prueba", lat=40.0, lon=-3.0, es_cercanias=True)
    assert codigo_por_coordenadas(40.0, -3.0, [estacion]) == "17000"  # mismo punto
    assert codigo_por_coordenadas(40.005, -3.0, [estacion]) is None  # ~550 m: ya es otra estación


def test_distancia_conocida():
    # 1 grado de latitud son unos 111 km.
    assert 110_000 < distancia_m(40.0, -3.0, 41.0, -3.0) < 112_000


# =====================================================================================
# Detector de congelados (segunda señal de 'obsoleto')
# =====================================================================================


def test_parece_congelado_reglas():
    llegada = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    tarde = llegada + UMBRAL_CONGELADO + timedelta(minutes=1)
    pronto = llegada + UMBRAL_CONGELADO - timedelta(minutes=1)
    assert parece_congelado("05155", "05155", llegada, tarde)  # misma estación y llegada muy pasada
    assert not parece_congelado("05155", "05155", llegada, pronto)  # aún dentro del margen
    assert not parece_congelado("05154", "05155", llegada, tarde)  # entre dos estaciones: se mueve
    assert not parece_congelado(None, None, llegada, tarde)  # sin datos no se acusa
    assert not parece_congelado("05155", "05155", None, tarde)


def test_tren_de_radar_congelado_sin_marca_stale_queda_obsoleto(cargar_fixture):
    # Caso real (71830 Oviedo -> Ferrol): Radar no siempre lo marca y Renfe renueva su hora, pero
    # lleva una hora "llegando" a la misma estación.
    flota = FlotaRadar.model_validate(cargar_fixture("radar_flota_ld.json"))
    t = next(t for t in flota.trains if not t.stale and t.next_station_arrival)
    congelado = t.model_copy(update={"previous_station_code": t.next_station_code})
    ts = t.next_station_arrival + UMBRAL_CONGELADO + timedelta(minutes=5)
    tren = tren_desde_radar(congelado, fecha_salida=HOY, ts_fuente=ts, ts_ingesta=ts)
    assert tren.obsoleto is True
    normal = tren_desde_radar(t, fecha_salida=HOY, ts_fuente=flota.updated_at, ts_ingesta=AHORA)
    assert normal.obsoleto is False

"""Test de extremo a extremo del bucle: red simulada con los fixtures reales + base SQLite en memoria.

Los fixtures se capturaron a horas distintas; para que todas las fuentes cuenten como "disponibles"
(< 120 s) se les pone la hora de la vuelta. Así se prueba el camino completo: pedir -> normalizar ->
consolidar -> planes -> una transacción.
"""

import copy
import json
import socket
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, func, select

from ccf.ingestion.bucle import (
    Memoria,
    SondeoEnMarcha,
    limpiar_si_toca,
    recuperar_memoria,
    reservar_sondeo,
    una_vuelta,
)
from ccf.ingestion.cliente import ClienteHTTP
from ccf.ingestion.modelos_fuente import FlotaRadar
from ccf.processing.modelos import EventoRetraso
from ccf.processing.normalizacion import dia_en_madrid
from ccf.storage import tablas
from ccf.storage.repositorio import leer_trenes, upsert

FIXTURES = Path(__file__).parents[1] / "fixtures"


def fixture(nombre: str) -> dict:
    return json.loads((FIXTURES / nombre).read_text(encoding="utf-8"))


FLOTA_LD = fixture("radar_flota_ld.json")
AHORA = FlotaRadar.model_validate(FLOTA_LD).updated_at + timedelta(
    seconds=5
)  # la de Radar: sin congelados falsos


def con_hora(datos: dict, hora) -> dict:
    """Copia del fixture con su timestamp de fuente puesto a `hora`."""
    d = copy.deepcopy(datos)
    if "header" in d:
        d["header"]["timestamp"] = str(int(hora.timestamp()))
    elif "generatedAt" in d:
        d["generatedAt"] = hora.isoformat()
    return d


FLOTA = "/api/v1/fleet?type=all"  # una petición para las dos flotas: Radar limita /fleet a 10/min (2026-12-11)


class Red:
    """Sustituye a Internet: responde según la ruta. `caidas` = rutas que devuelven 503.

    Las flotas se guardan por separado (claves `?type=ld` y `?type=commuter`, como los fixtures) para que cada test
    pueda cambiar una; `FLOTA` responde con las dos juntas, como `/fleet?type=all` de Radar.
    """

    def __init__(self, hora=AHORA):
        h = hora - timedelta(seconds=5)
        self.respuestas = {
            "/api/v1/stations": fixture("radar_estaciones.json"),
            "/api/v1/fleet?type=ld": FLOTA_LD,
            "/api/v1/fleet?type=commuter": fixture("radar_flota_cercanias.json"),
            "/api/v1/trains?limit=500": con_hora(fixture("trenalia_trenes.json"), h),
            "/api/v1/incidents": con_hora(fixture("trenalia_incidencias.json"), h),
            "/api/v1/service-alerts": con_hora(
                fixture("trenalia_avisos_servicio.json"), h
            ),
            "/trip_updates_LD.json": con_hora(fixture("renfe_trip_updates_ld.json"), h),
            "/trip_updates.json": con_hora(
                fixture("renfe_trip_updates_cercanias.json"), h
            ),
        }
        self.caidas: set[str] = set()
        self.pedidas: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        ruta = request.url.raw_path.decode()
        self.pedidas.append(ruta)
        if ruta in self.caidas:
            return httpx.Response(503)
        if ruta.endswith(
            "/stops"
        ):  # paradas de cualquier tren LD: el fixture (fecha 2026-12-02)
            return httpx.Response(200, json=fixture("radar_paradas_tren.json"))
        if ruta == FLOTA:
            ld, cercanias = self.respuestas["/api/v1/fleet?type=ld"], self.respuestas["/api/v1/fleet?type=commuter"]
            trenes = ld["trains"] + cercanias["trains"]
            # Una sola instantánea: su hora es la más reciente de las dos (un test puede adelantar solo una).
            hora = max(ld["updatedAt"], cercanias["updatedAt"], key=datetime.fromisoformat)
            return httpx.Response(200, json={**ld, "trains": trenes, "count": len(trenes), "updatedAt": hora})
        return httpx.Response(200, json=self.respuestas[ruta])


@pytest.fixture
def motor(motor_memoria):
    tablas.metadata.create_all(motor_memoria)
    return motor_memoria


def contar(motor, tabla, *condiciones) -> int:
    with motor.connect() as con:
        return con.execute(
            select(func.count()).select_from(tabla).where(*condiciones)
        ).scalar_one()


def cliente(red: Red) -> ClienteHTTP:
    return ClienteHTTP(
        "ccf-test", transport=httpx.MockTransport(red), dormir=lambda _: None
    )


def test_primera_vuelta_llena_todas_las_tablas(motor):
    red = Red()
    r = una_vuelta(motor, cliente(red), Memoria(), AHORA, reloj=0.0)

    assert r.no_disponibles == [] and r.sin_fecha == 0
    assert r.trenes > 0 and r.eventos == r.trenes  # todos nuevos: un 'aparece' por tren
    assert contar(motor, tablas.trenes) == r.trenes
    assert (
        contar(
            motor, tablas.eventos_retraso, tablas.eventos_retraso.c.tipo == "aparece"
        )
        == r.trenes
    )
    assert contar(motor, tablas.observaciones_fuente) >= r.trenes
    assert contar(motor, tablas.estaciones) == len(
        fixture("radar_estaciones.json")["stations"]
    )
    assert (
        contar(motor, tablas.cancelaciones, tablas.cancelaciones.c.vigente.is_(True))
        == 15 + 4
    )
    assert contar(motor, tablas.incidencias) > 0
    assert contar(motor, tablas.estado_fuentes) == 7  # un endpoint por fila
    # Una consulta de paradas por cada tren LD de Radar (para su fecha_salida).
    assert sum(p.endswith("/stops") for p in red.pedidas) == len(FLOTA_LD["trains"])


def test_cada_endpoint_a_su_ritmo(motor):
    red, memoria = Red(), Memoria()
    c = cliente(red)
    una_vuelta(motor, c, memoria, AHORA, reloj=0.0)
    red.pedidas.clear()
    r = una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=10), reloj=10.0)
    assert set(r.pedidos) == {"radar_flota", "trenalia_trenes"}  # Renfe 30 s, incidencias 60 s
    assert not any(p.endswith("/stops") for p in red.pedidas)  # fechas en caché
    assert r.eventos == 0  # mismos datos: ni aparece ni cambio


def test_no_supera_el_limite_de_radar_para_fleet(motor):
    """Radar limita /fleet a 10 peticiones por minuto e IP (docs revisadas el 2026-12-07). Pedir las dos flotas cada
    10 s eran 12/min: un 429 cada 30 s a la de Cercanías desde el 2026-12-10. Con `type=all`, 6/min."""
    red, memoria = Red(), Memoria()
    c = cliente(red)
    for i in range(7):  # 0, 10, ..., 60 s: un minuto entero
        una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=10 * i), reloj=10.0 * i)
    assert sum(p.startswith("/api/v1/fleet") for p in red.pedidas) <= 10


def test_estaciones_fallidas_se_reintentan_al_minuto(motor):
    """Auditoría 2026-12-09, punto 2: un fallo de /stations al arrancar no puede dejar el catálogo vacío 24 h.

    Un endpoint que falla se vuelve a pedir al cabo de min(su ritmo, 60 s), no a su ritmo normal.
    """
    red, memoria = Red(), Memoria()
    c = cliente(red)
    red.caidas = {"/api/v1/stations"}
    una_vuelta(motor, c, memoria, AHORA, reloj=0.0)
    red.caidas = set()

    r = una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=10), reloj=10.0)
    assert "radar_estaciones" not in r.pedidos  # antes del minuto no se insiste
    r = una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=60), reloj=60.0)
    assert "radar_estaciones" in r.pedidos
    assert memoria.estaciones and contar(motor, tablas.estaciones) == len(memoria.estaciones)


def test_radar_caido_no_hace_desaparecer_trenes(motor):
    red, memoria = Red(), Memoria()
    c = cliente(red)
    primera = una_vuelta(motor, c, memoria, AHORA, reloj=0.0)
    red.caidas = {FLOTA}
    r = una_vuelta(
        motor, c, memoria, AHORA + timedelta(minutes=10), reloj=600.0
    )  # > 5 min sin Radar
    assert "radar_flota" in r.no_disponibles
    assert r.borrados == 0
    assert contar(motor, tablas.trenes) == primera.trenes


def test_paradas_caidas_el_tren_espera(motor):
    red = Red()
    red.caidas = {f"/api/v1/trains/{t['id']}/stops" for t in FLOTA_LD["trains"]}

    def sin_paradas(request):  # las /stops caen; el resto como siempre
        ruta = request.url.raw_path.decode()
        return httpx.Response(503) if ruta in red.caidas else red(request)

    c = ClienteHTTP(
        "ccf-test", transport=httpx.MockTransport(sin_paradas), dormir=lambda _: None
    )
    r = una_vuelta(motor, c, Memoria(), AHORA, reloj=0.0)
    assert r.sin_fecha == len(FLOTA_LD["trains"])
    with motor.connect() as con:
        segmentos = set(con.execute(select(tablas.trenes.c.segmento)).scalars())
    assert "cercanias" in segmentos  # los Cercanías no necesitan /stops


def test_paradas_caidas_tres_vueltas_fecha_por_defecto(motor):
    """Auditoría 2026-12-09, punto 1: con /stops caído para siempre, el tren LD no puede esperar sin fin.

    Tras 3 vueltas fallidas se usa el día en Madrid (como Cercanías): el tren aparece. Para el recorrido, /stops se
    intenta 3 vueltas más y luego se deja (2026-12-11): no puede frenar todas las vueltas.
    """
    red = Red()
    caidas = {f"/api/v1/trains/{t['id']}/stops" for t in FLOTA_LD["trains"]}
    paradas_pedidas: list[str] = []

    def sin_paradas(request):  # las /stops caen (y se cuentan); el resto como siempre
        ruta = request.url.raw_path.decode()
        if ruta in caidas:
            paradas_pedidas.append(ruta)
            return httpx.Response(503)
        return red(request)

    c = ClienteHTTP("ccf-test", transport=httpx.MockTransport(sin_paradas), dormir=lambda _: None)
    memoria = Memoria()
    vueltas = [una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=10 * i), reloj=10.0 * i) for i in range(3)]

    assert [v.sin_fecha for v in vueltas] == [len(FLOTA_LD["trains"])] * 2 + [0]  # esperan 2, a la 3.ª aparecen
    with motor.connect() as con:
        fechas_ld = set(
            con.execute(select(tablas.trenes.c.fecha_salida).where(tablas.trenes.c.segmento == "ld")).scalars()
        )
    assert fechas_ld == {dia_en_madrid(AHORA)}

    paradas_pedidas.clear()
    for i in range(3, 7):
        una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=10 * i), reloj=10.0 * i)
    # 3 intentos por el recorrido (x2: el cliente reintenta una vez cada 503) y luego nada.
    assert len(paradas_pedidas) == 3 * 2 * len(FLOTA_LD["trains"])

    caidas.clear()  # aunque /stops vuelva, ya no se insiste: el tren se queda sin recorrido
    paradas_pedidas.clear()
    una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=70), reloj=70.0)
    assert paradas_pedidas == []


def test_recorrido_que_falto_se_pide_aunque_ya_haya_fecha(motor):
    """En vivo (2026-12-11): 32 de 115 LD sin recorrido. /stops solo se pedía para la fecha; si fallaba (los 429) y
    luego se sabía la fecha (por defecto, o de la base tras reiniciar), no se volvía a pedir y el tren se quedaba sin
    paradas para siempre (el 00605: "no tengo su hora de llegada a Pamplona")."""
    red = Red()
    caidas = {f"/api/v1/trains/{t['id']}/stops" for t in FLOTA_LD["trains"]}

    def paradas_a_veces(request):
        return httpx.Response(503) if request.url.raw_path.decode() in caidas else red(request)

    c = ClienteHTTP("ccf-test", transport=httpx.MockTransport(paradas_a_veces), dormir=lambda _: None)
    memoria = Memoria()
    for i in range(3):  # fecha por defecto
        una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=10 * i), reloj=10.0 * i)
    caidas.clear()  # /stops vuelve
    una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=30), reloj=30.0)

    p = tablas.paradas_recorrido.c
    with motor.connect() as con:
        con_recorrido = set(con.execute(select(p.tren_id).distinct()).scalars())
    assert len(con_recorrido) == len(FLOTA_LD["trains"])


def test_al_reiniciar_pide_el_recorrido_de_los_que_no_lo_tienen(motor):
    una_vuelta(motor, cliente(Red()), Memoria(), AHORA, reloj=0.0)
    sin_recorrido = FLOTA_LD["trains"][0]
    p = tablas.paradas_recorrido.c
    with motor.begin() as con:  # como si su /stops hubiera fallado antes de reiniciar
        con.execute(delete(tablas.paradas_recorrido).where(p.tren_id.like(f"ld-{sin_recorrido['trainCode']}-%")))
    red = Red()
    una_vuelta(motor, cliente(red), recuperar_memoria(motor), AHORA + timedelta(seconds=10), reloj=0.0)
    assert [r for r in red.pedidas if r.endswith("/stops")] == [f"/api/v1/trains/{sin_recorrido['id']}/stops"]


def test_cercanias_quieto_20_min_con_retraso_subiendo_queda_obsoleto(motor):
    """Notebook 07: un Cercanías con las mismas coordenadas ≥ 20 min y el retraso subiendo al ritmo del reloj es un
    dato congelado de Radar: obsoleto (sin alertas). Uno quieto sin que suba el retraso (esperando) no.

    Y sigue obsoleto aunque Trenalia lo dé "en vivo" en otro sitio: las dos fuentes beben de Renfe, y el respaldo de
    Trenalia (con el mismo retraso inflado) reabría la alerta grave del 15255 una y otra vez (2026-12-10)."""
    flota = fixture("radar_flota_cercanias.json")
    congelado, quieto = flota["trains"][0]["trainCode"], flota["trains"][1]["trainCode"]
    memoria = Memoria()
    una_vuelta(motor, cliente(Red()), memoria, AHORA, reloj=0.0)

    luego = AHORA + timedelta(minutes=21)
    flota["updatedAt"] = luego.isoformat()  # la flota de esa vuelta, al día
    flota["trains"][0]["delayMinutes"] += 21  # misma posición, +21 min de retraso en 21 min
    red = Red(hora=luego)
    red.respuestas["/api/v1/fleet?type=commuter"] = flota
    r = flota["trains"][0]  # su gemelo en Trenalia: mismo código, origen y destino; en vivo, a ~33 km
    gemelo = {**red.respuestas["/api/v1/trains?limit=500"]["trains"][0], "id": r["trainCode"], "live": True,
              "origin": {"code": int(r["originCode"]), "name": r["originName"]},
              "dest": {"code": int(r["destinationCode"]), "name": r["destinationName"]},
              "lat": r["latitude"] + 0.3, "lon": r["longitude"], "delay": r["delayMinutes"]}
    red.respuestas["/api/v1/trains?limit=500"]["trains"].append(gemelo)
    una_vuelta(motor, cliente(red), memoria, luego, reloj=21 * 60.0)

    t = tablas.trenes.c
    with motor.connect() as con:
        obsoleto = dict(con.execute(select(t.codigo_tren, t.obsoleto).where(t.segmento == "cercanias")).all())
    assert obsoleto[congelado] is True
    assert obsoleto[quieto] is False


def test_cercanias_que_vuelve_a_la_estacion_anterior_no_deja_evento(motor):
    """Vaivén de Renfe (medir_vaiven.py, 2026-12-11): un Cercanías que vuelve a la estación anterior unos segundos, con
    otro retraso, dejaba dos cambio_retraso falsos (ida y vuelta) y "¿dónde está?" respondía una estación atrás."""
    flota = fixture("radar_flota_cercanias.json")
    r = flota["trains"][2]
    memoria = Memoria()
    for i, (actual, proxima, retraso) in enumerate([("51112", "51200", 0), ("51200", "51201", 0), ("51112", "51200", 3)]):
        hora = AHORA + timedelta(seconds=20 * i)
        flota["updatedAt"] = hora.isoformat()
        r |= {"currentStationCode": actual, "nextStationCode": proxima, "delayMinutes": retraso}
        red = Red(hora=hora)
        red.respuestas["/api/v1/fleet?type=commuter"] = copy.deepcopy(flota)
        una_vuelta(motor, cliente(red), memoria, hora, reloj=20.0 * i)

    t, e = tablas.trenes.c, tablas.eventos_retraso.c
    with motor.connect() as con:
        fila = con.execute(select(t.ultima_estacion_codigo, t.retraso_min).where(t.codigo_tren == r["trainCode"])).one()
        cambios = con.execute(select(func.count()).where(e.codigo_tren == r["trainCode"], e.tipo == "cambio_retraso"))
        assert tuple(fila) == ("51200", 0) and cambios.scalar() == 0


def test_un_tren_en_las_dos_flotas_de_radar_se_guarda_una_vez(motor):
    """T6 (2026-12-11): un regional que Radar da en la flota LD y en la de Cercanías (mismo código y origen) se guarda
    una sola vez: el LD, con el núcleo y la línea de la ficha de Cercanías."""
    ld = FLOTA_LD["trains"][0]
    cercanias = fixture("radar_flota_cercanias.json")
    copia = {**cercanias["trains"][0], "id": "c-copia", "tripId": "copia", "trainCode": ld["trainCode"],
             "originCode": ld["originCode"], "originName": ld.get("originName")}
    cercanias["trains"].append(copia)
    red = Red()
    red.respuestas["/api/v1/fleet?type=commuter"] = cercanias
    una_vuelta(motor, cliente(red), Memoria(), AHORA, reloj=0.0)

    t = tablas.trenes.c
    with motor.connect() as con:
        filas = con.execute(select(t.segmento, t.nucleo, t.linea).where(t.codigo_tren == ld["trainCode"])).all()
    (fila,) = filas  # una sola vez
    assert fila.segmento == "ld" and fila.linea == copia["line"]  # la LD, con la línea de la ficha de Cercanías
    assert fila.nucleo is not None  # y su núcleo


def test_copia_guardada_antes_de_la_fusion_se_borra_y_el_ld_no_pierde_el_nucleo(motor):
    """T6 en vivo (2026-12-11): 1) la copia de Cercanías guardada mientras no había ficha LD se borra sin evento en
    cuanto llega la LD; 2) si en una vuelta falla la flota de Cercanías, la LD conserva su núcleo y su línea."""
    ld = FLOTA_LD["trains"][0]
    cercanias = fixture("radar_flota_cercanias.json")
    copia = {**cercanias["trains"][0], "id": "c-copia", "tripId": "copia", "trainCode": ld["trainCode"],
             "originCode": ld["originCode"], "originName": ld.get("originName")}
    cercanias["trains"].append(copia)
    red, memoria = Red(), Memoria()
    c = cliente(red)
    red.respuestas["/api/v1/fleet?type=commuter"] = cercanias
    red.respuestas["/api/v1/fleet?type=ld"] = {**FLOTA_LD, "trains": FLOTA_LD["trains"][1:]}  # aún sin la LD
    una_vuelta(motor, c, memoria, AHORA, reloj=0.0)

    red.respuestas["/api/v1/fleet?type=ld"] = FLOTA_LD
    una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=10), reloj=10.0)
    red.caidas = {FLOTA}  # el 429 de Radar
    una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=20), reloj=20.0)

    t, e = tablas.trenes.c, tablas.eventos_retraso.c
    with motor.connect() as con:
        filas = con.execute(select(t.segmento, t.nucleo, t.linea).where(t.codigo_tren == ld["trainCode"])).all()
        cierres = con.execute(select(e.tren_id).where(e.codigo_tren == ld["trainCode"], e.tipo == "desaparece")).all()
    assert [(f.segmento, f.linea) for f in filas] == [("ld", copia["line"])]  # la copia ya no está
    assert filas[0].nucleo is not None  # y la vuelta sin flota de Cercanías no lo ha borrado
    assert cierres == []  # borrada sin "desaparece"


def test_cercanias_parado_en_su_destino_se_cierra_como_llegado(motor):
    """T2 (2026-12-11): Radar dejaba Cercanías parados en su destino (última = próxima = destino) hasta 24 h, y el
    agente los contaba entre los que "llegan". En cuanto Radar lo da en su destino, se cierra: desaparece con motivo
    llego_a_destino, y Trenalia no lo mantiene vivo (como con los congelados)."""
    red, memoria = Red(), Memoria()
    c = cliente(red)
    una_vuelta(motor, c, memoria, AHORA, reloj=0.0)

    cercanias = fixture("radar_flota_cercanias.json")
    t0 = cercanias["trains"][0]
    t0["currentStationCode"] = t0["nextStationCode"] = t0["destinationCode"]
    t0["nextStationName"] = t0["destinationName"]
    red.respuestas["/api/v1/fleet?type=commuter"] = cercanias
    trenalia = copy.deepcopy(red.respuestas["/api/v1/trains?limit=500"])  # Trenalia lo daría vivo
    trenalia["trains"].append({**trenalia["trains"][0], "id": t0["trainCode"],
                               "origin": {"code": int(t0["originCode"]), "name": t0["originName"]},
                               "dest": {"code": int(t0["destinationCode"]), "name": t0["destinationName"]}})
    red.respuestas["/api/v1/trains?limit=500"] = trenalia
    una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=30), reloj=30.0)

    t, e = tablas.trenes.c, tablas.eventos_retraso.c
    with motor.connect() as con:
        assert con.execute(select(t.id).where(t.codigo_tren == t0["trainCode"])).all() == []
        motivos = con.execute(select(e.motivo).where(e.codigo_tren == t0["trainCode"], e.tipo == "desaparece")).all()
    assert motivos == [("llego_a_destino",)]


def test_guarda_el_recorrido_de_los_ld_de_radar(motor):
    """El /stops que ya se pide para la fecha trae el recorrido: se guarda una vez, sin duplicar en vueltas siguientes."""
    memoria, c = Memoria(), cliente(Red())
    una_vuelta(motor, c, memoria, AHORA, reloj=0.0)
    with motor.connect() as con:
        p = tablas.paradas_recorrido
        con_recorrido = set(con.execute(select(p.c.tren_id)).scalars())
        segmentos = set(con.execute(select(tablas.trenes.c.segmento).where(tablas.trenes.c.id.in_(con_recorrido))).scalars())
    assert con_recorrido and segmentos == {"ld"}  # Cercanías no tiene /stops
    assert contar(motor, tablas.paradas_recorrido) == 15 * len(con_recorrido)  # las 15 del fixture, cada tren

    una_vuelta(motor, c, memoria, AHORA + timedelta(seconds=10), reloj=10.0)
    assert contar(motor, tablas.paradas_recorrido) == 15 * len(con_recorrido)


def test_paradas_con_el_formato_de_2026_12_10_dan_fecha_y_recorrido(motor):
    """Radar quitó la llegada del origen y la salida del destino: /stops se rechazaba y los LD esperaban
    3 vueltas a la fecha por defecto, sin recorrido."""
    red = Red()
    nuevas = fixture("radar_paradas_tren_2026-12-10.json")

    def paradas_nuevas(request):
        ruta = request.url.raw_path.decode()
        return httpx.Response(200, json=nuevas) if ruta.endswith("/stops") else red(request)

    c = ClienteHTTP("ccf-test", transport=httpx.MockTransport(paradas_nuevas), dormir=lambda _: None)
    r = una_vuelta(motor, c, Memoria(), AHORA, reloj=0.0)

    assert r.sin_fecha == 0  # la fecha sale de /stops en la primera vuelta
    with motor.connect() as con:
        con_recorrido = set(con.execute(select(tablas.paradas_recorrido.c.tren_id)).scalars())
    assert con_recorrido
    assert contar(motor, tablas.paradas_recorrido) == 6 * len(con_recorrido)  # las 6 del 00605, cada tren


def test_parada_mala_tren_sin_recorrido(motor, caplog):
    """Una parada que el dominio rechaza descarta el recorrido entero (un hueco engañaría), no el tren."""
    red = Red()
    mala = fixture("radar_paradas_tren.json")
    mala["detail"]["stops"][3]["stationCode"] = "MIRABEL"  # no es un código de 5 dígitos

    def paradas_malas(request):
        ruta = request.url.raw_path.decode()
        return httpx.Response(200, json=mala) if ruta.endswith("/stops") else red(request)

    c = ClienteHTTP("ccf-test", transport=httpx.MockTransport(paradas_malas), dormir=lambda _: None)
    una_vuelta(motor, c, Memoria(), AHORA, reloj=0.0)

    assert contar(motor, tablas.trenes, tablas.trenes.c.segmento == "ld") > 0  # los trenes sí están
    assert contar(motor, tablas.paradas_recorrido) == 0
    assert any(getattr(r, "evento", None) == "recorrido_descartado" for r in caplog.records)


def test_no_puede_haber_dos_sondeos_a_la_vez():
    # 2026-12-10: un ccf-sondeo olvidado + el de ccf-todo pedían el doble a Radar (429) y se pisaban en la base.
    with socket.socket() as libre:  # un puerto libre cualquiera, para no chocar con un sondeo de verdad
        libre.bind(("127.0.0.1", 0))
        puerto = libre.getsockname()[1]
    primero = reservar_sondeo(puerto)
    with pytest.raises(SondeoEnMarcha):
        reservar_sondeo(puerto)
    primero.close()  # el sondeo termina (o muere): el puerto queda libre
    reservar_sondeo(puerto).close()


def test_al_reiniciar_recupera_las_fechas(motor):
    una_vuelta(motor, cliente(Red()), Memoria(), AHORA, reloj=0.0)
    memoria = recuperar_memoria(motor)
    red = Red()
    una_vuelta(motor, cliente(red), memoria, AHORA + timedelta(seconds=10), reloj=0.0)
    assert not any(p.endswith("/stops") for p in red.pedidas)


def test_al_reiniciar_recupera_congelados_y_reapariciones_dudosas(motor):
    """Fase 11: la quietud y las reapariciones dudosas viven en memoria; al reiniciar se recuperan del historial."""
    una_vuelta(motor, cliente(Red()), Memoria(), AHORA, reloj=0.0)
    with motor.connect() as con:
        cercanias = [t for t in leer_trenes(con).values() if t.segmento == "cercanias"][:2]
    quieto, vuelve = cercanias

    def evento(tren, tipo, hace_min, **campos):
        return EventoRetraso(tren_id=tren.id, codigo_tren=tren.codigo_tren, segmento="cercanias", tipo=tipo,
                             ts=AHORA - timedelta(minutes=hace_min), lat=tren.lat, lon=tren.lon, **campos)

    with motor.begin() as con:
        upsert(con, tablas.eventos_retraso, [
            # Quieto 2 h en su posición de ahora con el retraso subiendo al ritmo del reloj (como el 15255).
            evento(quieto, "aparece", 120, retraso_min=0),
            evento(quieto, "cambio_retraso", 10, retraso_anterior_min=0, retraso_min=110),
            # Desaparece con 5 min y vuelve con 200 (como el 28470).
            evento(vuelve, "desaparece", 100, retraso_anterior_min=5, motivo="sin_senal"),
            evento(vuelve, "aparece", 30, retraso_min=200),
        ])
    memoria = recuperar_memoria(motor)
    assert memoria.quietos[quieto.id].congelado
    assert memoria.reapariciones_dudosas == {vuelve.id}


def test_la_vuelta_abre_alertas_de_retraso_y_la_siguiente_las_actualiza(motor):
    red, memoria = Red(), Memoria()
    # El único tren del fixture por encima de un umbral era el 18773 en la flota de Cercanías (15 min), que es la copia
    # de un regional LD (10 min): desde la fusión de flotas (T6) cuenta como LD y no llega a 30. Uno LD con 45 min.
    flota = copy.deepcopy(FLOTA_LD)
    flota["trains"][3]["delayMinutes"] = 45
    red.respuestas["/api/v1/fleet?type=ld"] = flota
    r = una_vuelta(motor, cliente(red), memoria, AHORA, reloj=0.0)

    # Cuántos trenes superan los umbrales por defecto (LD 30, Cercanías 15), contado aparte en la base.
    t = tablas.trenes.c
    esperadas = contar(
        motor, tablas.trenes, t.obsoleto.is_(False),
        ((t.segmento == "ld") & (t.retraso_min >= 30)) | ((t.segmento == "cercanias") & (t.retraso_min >= 15)),
    )
    assert esperadas > 0  # el fixture real tiene trenes retrasados: si no, el test no probaría nada
    assert r.alertas_nuevas == r.alertas_activas == esperadas
    assert contar(motor, tablas.alertas, tablas.alertas.c.activa.is_(True)) == esperadas

    # Siguiente vuelta con los mismos datos: se actualizan las mismas, ninguna nueva ni cerrada.
    r2 = una_vuelta(motor, cliente(red), memoria, AHORA + timedelta(seconds=10), reloj=10.0)
    assert (r2.alertas_nuevas, r2.alertas_cerradas, r2.alertas_activas) == (0, 0, esperadas)
    assert contar(motor, tablas.alertas) == esperadas


def test_limpieza_al_arrancar_y_una_vez_al_dia_solo_si_se_pide(motor):
    una_vuelta(motor, cliente(Red()), Memoria(), AHORA, reloj=0.0)
    eventos = contar(motor, tablas.eventos_retraso)
    dentro_de_8_dias = AHORA + timedelta(days=8)
    memoria = Memoria()

    limpiar_si_toca(motor, memoria, 0, dentro_de_8_dias, reloj=0.0)  # 0 = sin limpieza
    assert contar(motor, tablas.eventos_retraso) == eventos > 0

    memoria.ultima_limpieza = 0.0
    limpiar_si_toca(motor, memoria, 7, dentro_de_8_dias, reloj=86_399.0)  # aún no ha pasado un día
    assert contar(motor, tablas.eventos_retraso) == eventos

    limpiar_si_toca(motor, memoria, 7, dentro_de_8_dias, reloj=86_400.0)
    assert contar(motor, tablas.eventos_retraso) == 0

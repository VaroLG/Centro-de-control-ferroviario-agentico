"""Tests de ingestion/: cliente HTTP y funciones por fuente, SIN red.

`httpx.MockTransport(funcion)` sustituye a Internet: cada petición llama a `funcion(request)` y lo que
devuelva es la respuesta. Así se prueban 304, 429, timeouts... con respuestas reales (tests/fixtures/)
y sin esperar: `dormir` y `reloj` también se sustituyen.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from ccf.ingestion import fuentes
from ccf.ingestion.cliente import ClienteHTTP
from ccf.processing.modelos import EstadoFuente

FIXTURES = Path(__file__).parents[1] / "fixtures"


def fixture(nombre: str) -> dict:
    return json.loads((FIXTURES / nombre).read_text(encoding="utf-8"))


class Reloj:
    """Reloj falso: el test decide cuándo avanza el tiempo. `dormir` lo adelanta sin esperar."""

    def __init__(self):
        self.t = 0.0
        self.esperas: list[float] = []

    def __call__(self) -> float:
        return self.t

    def dormir(self, s: float) -> None:
        self.esperas.append(s)
        self.t += s


def cliente_con(respuestas, reloj=None) -> tuple[ClienteHTTP, list[httpx.Request]]:
    """Cliente cuya "red" devuelve, en orden, las respuestas de la lista (o lanza si es una excepción)."""
    reloj = reloj or Reloj()
    peticiones: list[httpx.Request] = []
    cola = list(respuestas)

    def red(request: httpx.Request) -> httpx.Response:
        peticiones.append(request)
        siguiente = cola.pop(0)
        if isinstance(siguiente, Exception):
            raise siguiente
        return siguiente

    cliente = ClienteHTTP(
        "ccf-test", transport=httpx.MockTransport(red), dormir=reloj.dormir, reloj=reloj
    )
    return cliente, peticiones


FLOTA = fixture("radar_flota_ld.json")


def ok(cuerpo, **cabeceras) -> httpx.Response:
    return httpx.Response(200, json=cuerpo, headers=cabeceras)


# -------------------------------------------------------------------------------------
# Cliente: casos normales
# -------------------------------------------------------------------------------------


def test_respuesta_valida_con_cabeceras():
    cliente, peticiones = cliente_con(
        [ok(FLOTA, ETag='"v1"', **{"X-Radar-Version": "1.4.0"})]
    )
    r = fuentes.flota_radar(cliente, "ld")
    assert r.estado == "ok" and r.ok
    assert len(r.datos.trains) == len(FLOTA["trains"])
    assert (r.etag, r.version_api, r.endpoint) == ('"v1"', "1.4.0", "/fleet?type=ld")
    assert peticiones[0].headers["User-Agent"] == "ccf-test"


def test_304_devuelve_el_ultimo_dato_bueno():
    cliente, peticiones = cliente_con([ok(FLOTA, ETag='"v1"'), httpx.Response(304)])
    primera = fuentes.flota_radar(cliente, "ld")
    segunda = fuentes.flota_radar(cliente, "ld")
    assert peticiones[1].headers["If-None-Match"] == '"v1"'
    assert segunda.estado == "sin_cambios" and segunda.ok
    assert segunda.datos is primera.datos  # el mismo objeto: no se vuelve a validar


def test_paradas_no_se_guardan_para_304():
    """Auditoría 2026-12-09, punto 5: cada tren tiene su URL /stops y no se repite (el bucle guarda la fecha).

    Guardarla para un 304 que nunca llega haría crecer la caché con cada tren nuevo, sin límite.
    """
    paradas = fixture("radar_paradas_tren.json")
    cliente, peticiones = cliente_con([ok(paradas, ETag='"p1"'), ok(paradas, ETag='"p1"')])
    assert fuentes.paradas_radar(cliente, "ld-17021").ok
    fuentes.paradas_radar(cliente, "ld-17021")
    assert "If-None-Match" not in peticiones[1].headers  # no quedó nada guardado de la primera


def test_elemento_roto_se_descarta_y_el_resto_sirve():
    roto = {
        **FLOTA,
        "trains": [
            *FLOTA["trains"][:2],
            {"trainCode": "99999", "latitude": "no es un número"},
        ],
    }
    cliente, _ = cliente_con([ok(roto)])
    r = fuentes.flota_radar(cliente, "ld")
    assert r.ok and len(r.datos.trains) == 2
    assert [d.codigo_tren for d in r.descartados] == ["99999"]


def test_sobre_invalido_es_error():
    cliente, _ = cliente_con([ok({"trains": []})])  # le faltan count y updatedAt
    r = fuentes.flota_radar(cliente, "ld")
    assert r.estado == "error" and not r.ok and "rechazada" in r.error


def test_json_roto_es_error():
    cliente, _ = cliente_con([httpx.Response(200, text="<html>mantenimiento</html>")])
    assert fuentes.flota_radar(cliente, "ld").estado == "error"


def test_respuesta_invalida_no_se_guarda_para_el_304():
    """Si un 200 no valida, su ETag no se guarda: la siguiente petición no manda If-None-Match."""
    cliente, peticiones = cliente_con([ok({"trains": []}, ETag='"roto"'), ok(FLOTA)])
    fuentes.flota_radar(cliente, "ld")
    fuentes.flota_radar(cliente, "ld")
    assert "If-None-Match" not in peticiones[1].headers


# -------------------------------------------------------------------------------------
# Cliente: errores y reintentos
# -------------------------------------------------------------------------------------


def test_un_reintento_tras_timeout_y_funciona():
    reloj = Reloj()
    cliente, peticiones = cliente_con([httpx.ReadTimeout("lento"), ok(FLOTA)], reloj)
    assert fuentes.flota_radar(cliente, "ld").ok
    assert len(peticiones) == 2 and reloj.esperas == [1.0]


def test_dos_fallos_5xx_dan_error_sin_mas_reintentos():
    cliente, peticiones = cliente_con([httpx.Response(503), httpx.Response(502)])
    r = fuentes.flota_radar(cliente, "ld")
    assert (r.estado, r.http_status, r.error) == ("error", 502, "HTTP 502")
    assert len(peticiones) == 2


def test_404_no_se_reintenta():
    cliente, peticiones = cliente_con([httpx.Response(404)])
    assert fuentes.flota_radar(cliente, "ld").error == "HTTP 404"
    assert len(peticiones) == 1


def test_429_respeta_retry_after_para_todo_el_host():
    reloj = Reloj()
    cliente, peticiones = cliente_con(
        [httpx.Response(429, headers={"Retry-After": "30"}), ok(FLOTA)], reloj
    )
    assert "429" in fuentes.flota_radar(cliente, "ld").error
    # Mientras dura la espera, no se pide NADA a ese host (tampoco otro endpoint) y no se reintenta.
    assert "espera" in fuentes.flota_radar(cliente, "commuter").error
    assert len(peticiones) == 1 and reloj.esperas == []
    reloj.t += 31
    assert fuentes.flota_radar(cliente, "ld").ok


def test_429_de_un_host_no_bloquea_a_los_demas():
    cliente, _ = cliente_con(
        [
            httpx.Response(429, headers={"Retry-After": "30"}),
            ok(fixture("renfe_trip_updates_ld.json")),
        ]
    )
    fuentes.flota_radar(cliente, "ld")
    assert fuentes.trip_updates_renfe(cliente, "ld").ok


# -------------------------------------------------------------------------------------
# Fuentes: endpoints con sus fixtures reales
# -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("funcion", "fixture_json", "ruta"),
    [
        (
            lambda c: fuentes.flota_radar(c, "commuter"),
            "radar_flota_cercanias.json",
            "/api/v1/fleet",
        ),
        (fuentes.estaciones_radar, "radar_estaciones.json", "/api/v1/stations"),
        (
            lambda c: fuentes.paradas_radar(c, "ld-17021"),
            "radar_paradas_tren.json",
            "/api/v1/trains/ld-17021/stops",
        ),
        (fuentes.trenes_trenalia, "trenalia_trenes.json", "/api/v1/trains"),
        (
            fuentes.incidencias_trenalia,
            "trenalia_incidencias.json",
            "/api/v1/incidents",
        ),
        (
            fuentes.avisos_trenalia,
            "trenalia_avisos_servicio.json",
            "/api/v1/service-alerts",
        ),
        (
            lambda c: fuentes.trip_updates_renfe(c, "cercanias"),
            "renfe_trip_updates_cercanias.json",
            "/trip_updates.json",
        ),
    ],
)
def test_cada_endpoint_valida_su_fixture(funcion, fixture_json, ruta):
    cliente, peticiones = cliente_con([ok(fixture(fixture_json))])
    r = funcion(cliente)
    assert r.ok and r.descartados == []
    assert peticiones[0].url.path == ruta


# -------------------------------------------------------------------------------------
# Disponible y EstadoFuente
# -------------------------------------------------------------------------------------


def respuesta_flota():
    cliente, _ = cliente_con([ok(FLOTA, ETag='"v1"')])
    return fuentes.flota_radar(cliente, "ld")


def test_disponible_si_el_dato_es_reciente():
    r = respuesta_flota()
    hora = fuentes.hora_fuente(r.datos)
    assert fuentes.esta_disponible(r, ahora=hora + timedelta(seconds=30))
    assert not fuentes.esta_disponible(
        r, ahora=hora + timedelta(seconds=121)
    )  # responde, pero parada


def test_error_no_esta_disponible():
    cliente, _ = cliente_con([httpx.Response(404)])
    assert not fuentes.esta_disponible(
        fuentes.flota_radar(cliente, "ld"), ahora=datetime.now(UTC)
    )


def test_estado_fuente_de_una_respuesta_buena():
    r = respuesta_flota()
    ahora = fuentes.hora_fuente(r.datos) + timedelta(seconds=12)
    e = fuentes.estado_fuente(r, ahora)
    assert (e.fuente, e.endpoint, e.http_status, e.etag) == (
        "radar",
        "/fleet?type=ld",
        200,
        '"v1"',
    )
    assert (e.ultimo_ok, e.desfase_s, e.n_registros, e.n_descartados) == (
        ahora,
        12.0,
        len(FLOTA["trains"]),
        0,
    )


def test_estado_fuente_de_un_error_conserva_el_ultimo_ok():
    antes = EstadoFuente(
        fuente="radar",
        endpoint="/fleet?type=ld",
        ultimo_ok=datetime(2026, 12, 2, 12, tzinfo=UTC),
    )
    cliente, _ = cliente_con([httpx.Response(404)])
    ahora = datetime(2026, 12, 2, 12, 5, tzinfo=UTC)
    e = fuentes.estado_fuente(fuentes.flota_radar(cliente, "ld"), ahora, anterior=antes)
    assert (e.ultimo_ok, e.ultimo_error, e.error, e.http_status) == (
        antes.ultimo_ok,
        ahora,
        "HTTP 404",
        404,
    )

"""Tests de las métricas Prometheus de la API (ccf/api/metricas.py)."""

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy.pool import StaticPool

from ccf.api.app import crear_app
from ccf.storage import tablas
from ccf.storage.conexion import crear_motor


@pytest.fixture
def app():
    motor = crear_motor("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    tablas.metadata.create_all(motor)
    yield crear_app(motor)
    motor.dispose()


def muestras(cliente: TestClient, nombre: str) -> dict[tuple, float]:
    """Lee /metrics como lo haría Prometheus y devuelve {etiquetas ordenadas: valor} de una métrica."""
    texto = cliente.get("/metrics").text
    return {
        tuple(sorted(m.labels.items())): m.value
        for familia in text_string_to_metric_families(texto)
        for m in familia.samples
        if m.name == nombre
    }


def test_cuenta_peticiones_por_metodo_ruta_y_codigo(app):
    with TestClient(app) as c:
        c.get("/trenes")
        c.get("/trenes")
        c.get("/trenes/ld-0-2026-12-03")  # 404
        peticiones = muestras(c, "ccf_api_peticiones_total")
    assert peticiones[(("codigo", "200"), ("metodo", "GET"), ("ruta", "/trenes"))] == 2
    # La etiqueta es la PLANTILLA de la ruta, no el id del tren (si no, una serie por tren).
    assert peticiones[(("codigo", "404"), ("metodo", "GET"), ("ruta", "/trenes/{tren_id}"))] == 1


def test_las_urls_inexistentes_van_a_una_sola_serie(app):
    with TestClient(app) as c:
        c.get("/no-existe")
        c.get("/tampoco")
        peticiones = muestras(c, "ccf_api_peticiones_total")
    assert peticiones[(("codigo", "404"), ("metodo", "GET"), ("ruta", "sin_ruta"))] == 2


def test_mide_la_latencia_y_no_se_mide_a_si_misma(app):
    with TestClient(app) as c:
        c.get("/umbrales")
        c.get("/metrics")
        latencias = muestras(c, "ccf_api_latencia_segundos_count")
    assert latencias == {(("metodo", "GET"), ("ruta", "/umbrales")): 1}


def test_una_excepcion_no_capturada_cuenta_como_500(app):
    def romper():
        raise RuntimeError("fallo simulado")

    def ir_mal():
        raise HTTPException(status_code=503, detail="caída")

    app.add_api_route("/romper", romper)
    app.add_api_route("/caida", ir_mal)
    # raise_server_exceptions=False: el cliente recibe el 500 como un navegador, en vez de relanzar el error.
    with TestClient(app, raise_server_exceptions=False) as c:
        assert c.get("/romper").status_code == 500
        assert c.get("/caida").status_code == 503
        peticiones = muestras(c, "ccf_api_peticiones_total")
        en_curso = muestras(c, "ccf_api_peticiones_en_curso")
    assert peticiones[(("codigo", "500"), ("metodo", "GET"), ("ruta", "/romper"))] == 1
    assert peticiones[(("codigo", "503"), ("metodo", "GET"), ("ruta", "/caida"))] == 1
    assert en_curso == {(): 0}  # el `finally` lo descuenta también cuando hay excepción


def test_cada_app_tiene_sus_propias_metricas(app):
    """Con el registro global de prometheus_client, crear una segunda app fallaría (métrica duplicada)."""
    otra = crear_app(app.state.motor if hasattr(app.state, "motor") else None)
    assert otra.state.metricas.registro is not app.state.metricas.registro

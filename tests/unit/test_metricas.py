"""Tests de las métricas Prometheus de la API (ccf/api/metricas.py)."""

import json
import math
import re
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import get_args

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy.pool import StaticPool
from test_api import T0, alerta_retraso, guardar, tren

from ccf.api.app import crear_app
from ccf.api.dependencias import ahora
from ccf.processing.modelos import EstadoFuente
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


def test_la_consulta_al_agente_no_entra_en_la_latencia_de_la_api():
    """/consulta tarda 30-90 s (el LLM) y la API, milisegundos. En el mismo histograma (cubos hasta 10 s) el p95 de
    la API marcaba 10 s en cuanto se usaba el chat (panel, 2026-12-13). Su tiempo ya lo mide
    ccf_agente_latencia_segundos; en peticiones y errores sí cuenta."""
    with TestClient(crear_app(base_vacia(), agente=None)) as c:
        assert c.post("/consulta", json={"pregunta": "hola"}).status_code == 503  # sin agente: rápido y sin LLM
        c.get("/umbrales")
        latencias = muestras(c, "ccf_api_latencia_segundos_count")
        peticiones = muestras(c, "ccf_api_peticiones_total")
    assert latencias == {(("metodo", "GET"), ("ruta", "/umbrales")): 1}
    assert peticiones[(("codigo", "503"), ("metodo", "POST"), ("ruta", "/consulta"))] == 1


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



# -------------------------------------------------------------------------------------
# Métricas del dato (fase 8, ADR 0013): /metrics las calcula leyendo la base en cada lectura
# -------------------------------------------------------------------------------------


@pytest.fixture
def app_con_reloj(app):
    """La app con el reloj fijo en T0: la antigüedad de cada dato se calcula con `ahora`, igual que /health."""
    app.dependency_overrides[ahora] = lambda: T0
    return app


def por_endpoint(cliente: TestClient, nombre: str) -> dict[str, float]:
    """{endpoint: valor} de una métrica de fuente (el endpoint ya distingue la fuente: no hace falta la etiqueta)."""
    return {dict(etiquetas)["endpoint"]: valor for etiquetas, valor in muestras(cliente, nombre).items()}


def test_frescura_y_estado_de_cada_fuente(app_con_reloj):
    with TestClient(app_con_reloj) as c:
        # app.state.motor existe desde que arranca el lifespan (dentro del `with`).
        guardar(app_con_reloj.state.motor, tablas.estado_fuentes, [
            # Bien hace 30 s: fresca y no caída.
            EstadoFuente(fuente="radar", endpoint="/fleet?type=all", ultimo_ok=T0 - timedelta(seconds=30),
                         http_status=200, latencia_ms=250),
            # Su ÚLTIMA petición falló (429 después del último OK): caída.
            EstadoFuente(fuente="renfe", endpoint="/trip_updates.json", ultimo_ok=T0 - timedelta(seconds=60),
                         ultimo_error=T0 - timedelta(seconds=5), http_status=429, latencia_ms=80),
            # Se pide cada 24 h: 20 h sin pedirla es lo normal, NO está caída (por eso no se mira la antigüedad).
            EstadoFuente(fuente="radar", endpoint="/stations", ultimo_ok=T0 - timedelta(hours=20)),
            # Retirado (2026-12-11 se pasó a type=all): sin actividad en 25 h, no debe salir en ninguna métrica.
            EstadoFuente(fuente="radar", endpoint="/fleet?type=ld", ultimo_ok=T0 - timedelta(days=2),
                         ultimo_error=T0 - timedelta(days=3)),
        ])
        global_ = muestras(c, "ccf_dato_antiguedad_segundos")
        antiguedad = por_endpoint(c, "ccf_fuente_antiguedad_segundos")
        caida = por_endpoint(c, "ccf_fuente_caida")
        latencia = por_endpoint(c, "ccf_fuente_latencia_segundos")
        status = por_endpoint(c, "ccf_fuente_http_status")

    assert global_ == {(): 30}  # la del último dato bueno de cualquier fuente, como /health
    assert antiguedad == {"/fleet?type=all": 30, "/trip_updates.json": 60, "/stations": 20 * 3600}
    assert caida == {"/fleet?type=all": 0, "/trip_updates.json": 1, "/stations": 0}
    assert latencia == {"/fleet?type=all": 0.25, "/trip_updates.json": 0.08}  # /stations no la tiene: no sale
    assert status == {"/fleet?type=all": 200, "/trip_updates.json": 429}


def test_sin_datos_la_antiguedad_es_infinita(app_con_reloj):
    """Base recién creada (o sondeo que nunca arrancó): ningún dato es fresco. +Inf queda por encima de cualquier
    umbral del panel; un 0 lo pintaría como "recién llegado"."""
    with TestClient(app_con_reloj) as c:
        assert muestras(c, "ccf_dato_antiguedad_segundos") == {(): math.inf}
        assert muestras(c, "ccf_fuente_caida") == {}


def test_trenes_y_alertas(app_con_reloj):
    with TestClient(app_con_reloj) as c:
        motor = app_con_reloj.state.motor
        guardar(motor, tablas.trenes, [
            tren("00001"), tren("00002"), tren("00003", obsoleto=True),
            tren("20001", segmento="cercanias", nucleo="Madrid"),
        ])
        guardar(motor, tablas.alertas, [
            alerta_retraso("ld-00001-2026-12-03", T0),  # activa, aviso
            alerta_retraso("ld-00002-2026-12-03", T0 - timedelta(hours=1), cerrada_en=T0),  # cerrada
        ])
        trenes = muestras(c, "ccf_trenes")
        activas = muestras(c, "ccf_alertas_activas")
        registradas = muestras(c, "ccf_alertas_registradas")
        # Un tren deja de estar obsoleto: su serie (ld, true) debe DESAPARECER, no quedarse con el último valor.
        guardar(motor, tablas.trenes, [tren("00003", obsoleto=False)])
        trenes_despues = muestras(c, "ccf_trenes")

    assert trenes == {
        (("obsoleto", "false"), ("segmento", "ld")): 2,
        (("obsoleto", "true"), ("segmento", "ld")): 1,
        (("obsoleto", "false"), ("segmento", "cercanias")): 1,
    }
    assert activas == {(("severidad", "aviso"), ("tipo", "retraso")): 1}
    # Todas las filas, también las cerradas: la tabla nunca se borra, así que solo sube (en Grafana, delta()).
    assert registradas == {(("tipo", "retraso"),): 2}
    assert trenes_despues == {
        (("obsoleto", "false"), ("segmento", "ld")): 3,
        (("obsoleto", "false"), ("segmento", "cercanias")): 1,
    }


def test_si_la_base_falla_siguen_las_metricas_del_sistema():
    """Si /metrics diera 500, Prometheus perdería TAMBIÉN las del sistema justo cuando más falta hacen."""
    motor_vacio = crear_motor("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with TestClient(crear_app(motor_vacio, agente=None)) as c:  # base sin tablas: las consultas fallan
        c.get("/no-existe")  # una petición que no toca la base, para que haya métricas del sistema
        respuesta = c.get("/metrics")
        assert respuesta.status_code == 200
        assert muestras(c, "ccf_api_peticiones_total")  # las del sistema siguen ahí
        assert muestras(c, "ccf_dato_antiguedad_segundos") == {(): math.inf}
        assert muestras(c, "ccf_trenes") == {}


# -------------------------------------------------------------------------------------
# Panel de Grafana (fase 8, paso 3): monitoring/grafana/provisioning/dashboards/
# -------------------------------------------------------------------------------------
PANEL = Path(__file__).parents[2] / "monitoring/grafana/provisioning/dashboards/ccf-monitorizacion.json"


def test_el_panel_de_grafana_solo_usa_metricas_que_existen(app):
    """Una errata en el nombre de una métrica no da error en Grafana: el gráfico sale vacío ("No data") sin más.
    Se comprueba aquí contra las métricas que declara la API."""
    panel = json.loads(PANEL.read_text(encoding="utf-8"))
    consultas = [
        objetivo["expr"]
        for fila_o_grafico in panel["panels"]
        for grafico in [fila_o_grafico, *fila_o_grafico.get("panels", [])]  # los de una fila plegada van dentro
        for objetivo in grafico.get("targets", [])
    ]
    assert consultas, "el panel no tiene ninguna consulta"
    # Prometheus añade sufijos a algunas familias: el contador ccf_x se lee como ccf_x_total, el histograma como
    # ccf_x_bucket / _count / _sum. Se quitan para comparar con el nombre de la familia.
    citadas = {re.sub(r"_(total|bucket|count|sum)$", "", m) for c in consultas for m in re.findall(r"\bccf_\w+", c)}
    declaradas = {familia.name for familia in app.state.metricas.registro.collect()}
    assert citadas - declaradas == set()
    # Todas las consultas van a la fuente de datos aprovisionada (uid fijo en datasources/prometheus.yml).
    uids = {g["datasource"]["uid"] for f in panel["panels"] for g in [f, *f.get("panels", [])] if "targets" in g}
    assert uids == {"prometheus"}


# -------------------------------------------------------------------------------------
# Series del agente creadas a 0 al arrancar (fase 8, revisión del panel en vivo 2026-12-13)
# -------------------------------------------------------------------------------------


def base_vacia():
    motor = crear_motor("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    tablas.metadata.create_all(motor)
    return motor


def test_con_agente_las_series_conocidas_nacen_a_cero():
    """Un contador que aparece por primera vez ya en 1 no "aumenta" para Prometheus: no hay un 0 anterior con el
    que comparar, e increase()/rate() dan 0. Con pocas consultas por hora, el panel perdía la primera de cada tipo
    (2026-12-13: dos rechazos, uno por capa, y "Rechazos por capa" en 0). Por eso nacen a 0 al arrancar."""
    # Un agente mínimo: para preparar las series solo hace falta saber su modelo.
    with TestClient(crear_app(base_vacia(), agente=SimpleNamespace(modelo="m1"))) as c:
        consultas = muestras(c, "ccf_agente_consultas_total")
        rechazos = muestras(c, "ccf_agente_rechazos_total")
        tokens = muestras(c, "ccf_llm_tokens_total")
        llamadas = muestras(c, "ccf_llm_llamadas_total")
        latencia_total = muestras(c, "ccf_agente_latencia_segundos_count")
    assert consultas == {(("resultado", r),): 0 for r in ("respondida", "rechazada", "error")}
    assert rechazos == {(("capa", capa),): 0 for capa in ("entrada", "entender", "validacion")}
    assert tokens == {(("modelo", "m1"), ("tipo", t)): 0 for t in ("entrada", "salida")}
    assert llamadas == {(("modelo", "m1"), ("resultado", r)): 0 for r in ("ok", "error")}
    assert latencia_total == {(("nodo", "total"),): 0}


def test_sin_agente_no_se_inventan_series():
    with TestClient(crear_app(base_vacia(), agente=None)) as c:
        assert muestras(c, "ccf_agente_consultas_total") == {}


def test_las_capas_coinciden_con_los_motivos_de_rechazo():
    """La API no importa ccf.agentes (arranca sin el extra): la lista de capas se repite en metricas.py y aquí se
    comprueba que no se desincroniza si aparece un motivo nuevo."""
    from ccf.agentes.modelos import MotivoRechazo
    from ccf.api.metricas import CAPAS_RECHAZO

    assert set(CAPAS_RECHAZO) == set(get_args(MotivoRechazo)) - {"error"}  # "error" no es una capa: es un fallo

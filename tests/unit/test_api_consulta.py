"""Tests de POST /consulta y GET /conversaciones/{id} (docs/plan_agentes.md, Tarea 8; diseño A3, A11, A14).

Sin red: la API en memoria con un `ServicioAgente` cuyo LLM es `ModeloFalso` (guion, como en test_agentes_grafo.py)
y cuyas herramientas leen esa misma API por HTTP (`api_con_agente` en agentes_falsos.py).
"""

import inspect
import time

import pytest

pytest.importorskip("langgraph")  # sin el extra `agentes` estos tests se saltan

from agentes_falsos import api_con_agente, base_de_ejemplo  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from test_agentes_grafo import BUSCA, PREGUNTA, TREN, entiende, escribe, pide  # noqa: E402
from test_metricas import muestras  # noqa: E402

from ccf.agentes.guardrails import LONGITUD_MAXIMA, MENSAJES  # noqa: E402
from ccf.api.app import crear_app  # noqa: E402

TEXTO = "El 622 lleva 3 min de retraso [D1]. Si llega tarde, tienes derecho a una indemnización [F1]."
MIXTA = [entiende("mixta"), pide(TREN), pide(BUSCA), escribe(TEXTO)]  # 4 llamadas al LLM, con [F1] y [D1]


@pytest.fixture(autouse=True)
def _proveedor_falso(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "falso")


def consultar(http, pregunta: str = PREGUNTA, conversacion_id: str | None = None):
    return http.post("/consulta", json={"pregunta": pregunta, "conversacion_id": conversacion_id})


def test_consulta_devuelve_esquema_completo():
    with api_con_agente(MIXTA) as (http, _):
        r = consultar(http)
    assert r.status_code == 200
    cuerpo = r.json()
    assert set(cuerpo) == {
        "conversacion_id", "respuesta", "citas", "fuentes", "herramientas_usadas", "rechazada", "motivo",
        "proveedor", "modelo", "latencia_ms", "tokens_entrada", "tokens_salida",
    }
    assert len(cuerpo["conversacion_id"]) == 32  # sin id, el servicio crea uno (uuid4().hex)
    assert cuerpo["respuesta"] == TEXTO and not cuerpo["rechazada"] and cuerpo["motivo"] is None
    assert [c["marca"] for c in cuerpo["citas"]] == ["F1"] and cuerpo["citas"][0]["url_origen"] == "https://www.boe.es/rcf"
    assert [f["marca"] for f in cuerpo["fuentes"]] == ["D1"]
    assert cuerpo["herramientas_usadas"] == ["estado_tren", "buscar_procedimientos"]
    assert (cuerpo["proveedor"], cuerpo["modelo"]) == ("falso", "falso") and cuerpo["latencia_ms"] >= 0
    assert (cuerpo["tokens_entrada"], cuerpo["tokens_salida"]) == (40, 20)


def test_sin_llm_configurado_503():
    with TestClient(crear_app(base_de_ejemplo(), agente=None)) as http:
        r = consultar(http, "hola")
        assert r.status_code == 503 and r.json()["detail"] == MENSAJES["llm_no_configurado"]
        assert http.get("/conversaciones/abc").status_code == 503


def test_por_defecto_sin_proveedor_arranca_sin_agente(monkeypatch):
    # LLM_PROVIDER vacío no cae en `falso` (A3): la API arranca igual y /consulta responde 503.
    monkeypatch.delenv("LLM_PROVIDER")
    app = crear_app(base_de_ejemplo())
    with TestClient(app) as http:
        assert app.state.agente is None and consultar(http, "hola").status_code == 503


@pytest.mark.parametrize("cuerpo", [
    {"pregunta": "   "},  # vacía tras quitar los espacios de los extremos
    {"pregunta": "a" * 4001},
    {"pregunta": "hola", "conversacion_id": "x" * 65},
    {"pregunta": "hola", "extra": 1},  # campo desconocido (extra="forbid")
])
def test_entrada_invalida_422(cuerpo):
    with api_con_agente() as (http, _):
        assert http.post("/consulta", json=cuerpo).status_code == 422


def test_conversacion_se_repinta():
    with api_con_agente([*MIXTA, entiende("ayuda", pregunta="Gracias")]) as (http, _):
        conversacion = consultar(http).json()["conversacion_id"]
        consultar(http, "Gracias", conversacion)
        r = http.get(f"/conversaciones/{conversacion}")
    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["conversacion_id"] == conversacion
    assert [t["pregunta"] for t in cuerpo["turnos"]] == [PREGUNTA, "Gracias"]
    primero, segundo = (t["respuesta"] for t in cuerpo["turnos"])
    assert [c["marca"] for c in primero["citas"]] == ["F1"] and [f["marca"] for f in primero["fuentes"]] == ["D1"]
    assert segundo["respuesta"] == MENSAJES["ayuda"]


def test_conversacion_inexistente_404():
    with api_con_agente() as (http, _):
        assert http.get("/conversaciones/no-existe").status_code == 404


def test_rutas_son_def_no_async():
    # /consulta llama a la propia API por HTTP: dentro de un `async def` esa llamada bloquearía el bucle de
    # eventos, que es justo quien tendría que atenderla (A11).
    from ccf.api.rutas import consulta

    assert not inspect.iscoroutinefunction(consulta.consultar)
    assert not inspect.iscoroutinefunction(consulta.leer_conversacion)


class GrafoLento:
    """Hace de grafo compilado: tarda más que el tiempo máximo del servicio."""

    def invoke(self, entrada, config):
        time.sleep(1)


def test_tiempo_agotado():
    with api_con_agente(grafo=GrafoLento(), tiempo_maximo_s=0.2) as (http, _):
        inicio = time.perf_counter()
        r = consultar(http).json()
        assert time.perf_counter() - inicio < 0.9  # no espera a que el grafo acabe
        assert r["respuesta"] == MENSAJES["tiempo_agotado"] and r["rechazada"] and r["motivo"] == "error"
        assert muestras(http, "ccf_agente_consultas_total")[(("resultado", "error"),)] == 1


def test_limite_de_la_consulta_y_espera_del_cliente():
    # 180 s con el razonamiento del Ultra activado (2026-12-09: con 90 s, una consulta de estación se cortaba a los
    # 90,5 s). El cliente de la UI debe esperar MÁS que el servicio: si no, cortaría antes de que llegue el mensaje fijo.
    from ccf.agentes.servicio import TIEMPO_MAXIMO_S
    from ccf.cliente_api import TIMEOUT_CONSULTA_S

    assert TIEMPO_MAXIMO_S == 180 and TIMEOUT_CONSULTA_S > TIEMPO_MAXIMO_S


def test_una_consulta_a_la_vez_por_conversacion():
    # Tras agotar el tiempo, el grafo sigue en su hilo. Si se vuelve a preguntar en la MISMA conversación antes de que
    # acabe, no se lanza otro grafo (escribirían los dos a la vez en sus checkpoints): mensaje fijo y no se guarda.
    with api_con_agente(grafo=GrafoLento(), tiempo_maximo_s=0.2) as (http, _):
        assert consultar(http, "Hola", "c1").json()["respuesta"] == MENSAJES["tiempo_agotado"]
        r = consultar(http, "¿Sigues?", "c1").json()
        assert r["respuesta"] == MENSAJES["consulta_en_marcha"] and r["rechazada"] and r["motivo"] == "entrada"
        # Otra conversación no espera: su grafo se lanza (y también agota el tiempo).
        assert consultar(http, "Hola", "c2").json()["respuesta"] == MENSAJES["tiempo_agotado"]
        time.sleep(1.2)  # el grafo de c1 ya ha acabado: la conversación queda libre otra vez
        assert consultar(http, "Ya", "c1").json()["respuesta"] == MENSAJES["tiempo_agotado"]


def test_llm_caido_mensaje_fijo_y_la_conversacion_sigue():
    with api_con_agente() as (http, llm):  # guion vacío: la primera llamada al LLM lanza
        r = consultar(http, "Hola", "c1").json()
        assert r["respuesta"] == MENSAJES["llm_no_disponible"] and r["rechazada"] and r["motivo"] == "error"
        assert muestras(http, "ccf_llm_llamadas_total")[(("modelo", "falso"), ("resultado", "error"))] == 1
        # El turno fallido queda guardado tal como lo vio el usuario...
        turnos = http.get("/conversaciones/c1").json()["turnos"]
        assert [(t["pregunta"], t["respuesta"]["respuesta"]) for t in turnos] == [("Hola", MENSAJES["llm_no_disponible"])]
        # ...y la conversación sigue con normalidad. El ModeloFalso cuenta también la llamada que falló (la n.º 1),
        # así que la siguiente es la n.º 2 del guion.
        llm.guion.extend([AIMessage(content="no se usa"), entiende("ayuda", pregunta="¿Sigues ahí?")])
        assert consultar(http, "¿Sigues ahí?", "c1").json()["respuesta"] == MENSAJES["ayuda"]
        assert len(http.get("/conversaciones/c1").json()["turnos"]) == 2


def test_metricas_del_agente():
    with api_con_agente(MIXTA) as (http, _):
        consultar(http)
        consultar(http, "a" * (LONGITUD_MAXIMA + 1))  # la rechaza el filtro (capa "entrada") sin llamar al LLM
        consultas = muestras(http, "ccf_agente_consultas_total")
        assert consultas[(("resultado", "respondida"),)] == 1 and consultas[(("resultado", "rechazada"),)] == 1
        assert muestras(http, "ccf_agente_rechazos_total")[(("capa", "entrada"),)] == 1
        tokens = muestras(http, "ccf_llm_tokens_total")
        assert tokens[(("modelo", "falso"), ("tipo", "entrada"))] == 40 and tokens[(("modelo", "falso"), ("tipo", "salida"))] == 20
        assert muestras(http, "ccf_llm_llamadas_total")[(("modelo", "falso"), ("resultado", "ok"))] == 4
        latencias = muestras(http, "ccf_agente_latencia_segundos_count")
        assert latencias[(("nodo", "total"),)] == 2 and latencias[(("nodo", "redactar"),)] == 1


def test_por_defecto_crea_el_agente_y_limpia_al_arrancar(monkeypatch, tmp_path):
    # El camino de verdad (lifespan → crear_servicio_por_defecto), con el LLM falso y una base temporal.
    from datetime import UTC, datetime, timedelta

    from langgraph.checkpoint.base import empty_checkpoint

    from ccf.agentes.conversaciones import abrir_checkpointer

    ruta = tmp_path / "sin_crear" / "conversaciones.db"
    monkeypatch.setenv("CONVERSACIONES_RUTA", str(ruta))
    vieja = abrir_checkpointer(str(ruta))  # una conversación de hace 8 días, escrita antes de arrancar la API
    checkpoint = empty_checkpoint()
    checkpoint["ts"] = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    vieja.put({"configurable": {"thread_id": "vieja", "checkpoint_ns": ""}}, checkpoint, {}, {})
    vieja.conn.close()

    app = crear_app(base_de_ejemplo())
    with TestClient(app) as http:
        assert app.state.agente is not None
        assert http.get("/conversaciones/vieja").status_code == 404  # la limpieza de arranque la borró

"""Tests de las trazas del agente en Langfuse (fase 11, opcionales).

No se habla con Langfuse: se comprueba que sin claves no se activa nada y que, con un handler, este llega a la
configuración con la que se invoca el grafo (que es lo único que hace falta para que LangGraph le mande la traza).
"""

import pytest

pytest.importorskip("langchain_core")  # sin el extra `agentes` estos tests se saltan

from langchain_core.callbacks import BaseCallbackHandler  # noqa: E402

from ccf import config  # noqa: E402
from ccf.agentes.modelos import RespuestaAgente  # noqa: E402
from ccf.agentes.servicio import ServicioAgente, crear_trazas  # noqa: E402


class _GrafoQueApunta:
    """Lo mínimo de un grafo compilado para `consultar`: guarda la configuración con la que se le invoca."""

    def __init__(self) -> None:
        self.configuracion: dict | None = None

    def invoke(self, entrada: dict, configuracion: dict) -> dict:
        self.configuracion = configuracion
        respuesta = RespuestaAgente(conversacion_id="c1", respuesta="ok", proveedor="falso", modelo="falso", latencia_ms=1)
        return {"respuesta": respuesta, "tiempos": {}}


@pytest.mark.parametrize(
    "publica, secreta, activas",
    [(None, None, False), ("pk-lf-1", None, False), ("pk-lf-1", "", False), ("pk-lf-1", "sk-lf-1", True)],
)
def test_trazas_solo_con_las_dos_claves(monkeypatch, publica, secreta, activas):
    for variable, valor in (("LANGFUSE_PUBLIC_KEY", publica), ("LANGFUSE_SECRET_KEY", secreta)):
        if valor is None:
            monkeypatch.delenv(variable, raising=False)
        else:
            monkeypatch.setenv(variable, valor)
    assert config.trazas_langfuse() is activas


def test_sin_claves_no_hay_handler(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    assert crear_trazas() is None


def test_sin_trazas_la_configuracion_no_cambia():
    grafo = _GrafoQueApunta()
    ServicioAgente(grafo, checkpointer=None, proveedor="falso", modelo="falso").consultar("hola", "c1")
    assert len(grafo.configuracion["callbacks"]) == 1  # solo el contador de llamadas al LLM
    assert "metadata" not in grafo.configuracion
    assert "run_name" not in grafo.configuracion


def test_con_trazas_el_handler_va_al_grafo_con_la_conversacion_como_sesion():
    grafo, trazas = _GrafoQueApunta(), BaseCallbackHandler()
    ServicioAgente(grafo, checkpointer=None, proveedor="falso", modelo="falso", trazas=trazas).consultar("hola", "c1")
    assert trazas in grafo.configuracion["callbacks"]
    assert grafo.configuracion["metadata"] == {"langfuse_session_id": "c1"}  # agrupa los turnos en Langfuse
    assert grafo.configuracion["run_name"] == "consulta_agente"  # nombre de la traza, no el genérico "LangGraph"

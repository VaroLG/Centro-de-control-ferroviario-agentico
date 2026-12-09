"""Tests de la capa del LLM (src/ccf/agentes/llm.py; diseno_agentes A1, A3; plan_agentes Tarea 1).

Sin red ni clave: los proveedores reales solo se CONSTRUYEN (ChatOpenAI no llama a nadie al crearse) y se
comprueba su configuración; el comportamiento se prueba con el ModeloFalso y su guion.
"""

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from ccf.agentes.llm import LLMNoConfigurado, crear_llm, limpiar_razonamiento, tokens_de
from ccf.config import conversaciones_retencion_dias, conversaciones_ruta


@pytest.fixture(autouse=True)
def _entorno_limpio(monkeypatch):
    """Cada test parte de cero: nada del entorno de quien ejecuta (ni un OPENAI_API_KEY suelto) se cuela."""
    for var in ("LLM_PROVIDER", "LLM_MODEL", "LLM_API_KEY", "LLM_BASE_URL", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)


# ------------------------------------------------------------------ proveedores reales (solo construcción)


def test_nvidia_usa_su_url_y_el_modelo_por_defecto(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "NVIDIA")  # en mayúsculas a propósito: se normaliza
    monkeypatch.setenv("LLM_API_KEY", "x")
    llm = crear_llm()
    assert isinstance(llm, ChatOpenAI)
    assert str(llm.openai_api_base) == "https://integrate.api.nvidia.com/v1"
    assert llm.model_name == "nvidia/nemotron-3-ultra-550b-a55b"
    # 60 s y 1 reintento: con 30 s y 3 reintentos, una generación larga del Ultra (~25-30 s) se cortaba y se repetía
    # desde cero (2026-12-09: 3 cortes + 1 buena = 119,5 s en una sola llamada).
    assert llm.temperature == 0 and llm.request_timeout == 60 and llm.max_retries == 1


def test_groq_y_local_y_base_url_sustituye(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("LLM_API_KEY", "x")
    llm = crear_llm()
    assert str(llm.openai_api_base) == "https://api.groq.com/openai/v1"
    assert llm.model_name == "openai/gpt-oss-120b"

    monkeypatch.setenv("LLM_PROVIDER", "local")
    monkeypatch.delenv("LLM_API_KEY")
    monkeypatch.setenv("LLM_MODEL", "qwen3:8b")
    assert str(crear_llm().openai_api_base) == "http://localhost:11434/v1"  # local no pide clave

    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:1234/v1")  # LM Studio: gana a la URL del proveedor
    assert str(crear_llm().openai_api_base) == "http://localhost:1234/v1"


def test_local_sin_modelo_es_error(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "local")
    with pytest.raises(LLMNoConfigurado, match="LLM_MODEL"):
        crear_llm()


@pytest.mark.parametrize("proveedor", ["nvidia", "groq"])
def test_proveedor_remoto_sin_clave_es_error(monkeypatch, proveedor):
    # Sin este control, ChatOpenAI cogería OPENAI_API_KEY del entorno y se la mandaría a NVIDIA o Groq.
    monkeypatch.setenv("LLM_PROVIDER", proveedor)
    monkeypatch.setenv("OPENAI_API_KEY", "clave-de-otra-cosa")
    with pytest.raises(LLMNoConfigurado, match="LLM_API_KEY"):
        crear_llm()


@pytest.mark.parametrize("valor", ["", "openrouter"])
def test_proveedor_vacio_o_desconocido_es_error(monkeypatch, valor):
    monkeypatch.setenv("LLM_PROVIDER", valor)
    with pytest.raises(LLMNoConfigurado):  # nunca cae en `falso` ni en otro proveedor (antiobjetivo A3)
        crear_llm()


# ------------------------------------------------------------------ modelo falso


def test_falso_sigue_el_guion_y_registra_llamadas(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "falso")
    llamada = {"name": "estado_tren", "args": {"codigo": "03141"}, "id": "1"}
    llm = crear_llm(guion=[AIMessage("", tool_calls=[llamada]), AIMessage("fin")])
    r1 = llm.bind_tools([]).invoke([HumanMessage("hola")])
    assert r1.tool_calls[0]["name"] == "estado_tren" and llm.invoke("x").content == "fin"
    assert len(llm.llamadas) == 2 and llm.llamadas[0][0].content == "hola"
    assert tokens_de(r1) == (10, 5)


def test_falso_con_guion_agotado_falla(monkeypatch):
    # Si el grafo llama al LLM más veces de las previstas, el test tiene que enterarse (posible bucle).
    monkeypatch.setenv("LLM_PROVIDER", "falso")
    llm = crear_llm(guion=[AIMessage("única")])
    llm.invoke("1")
    with pytest.raises(RuntimeError, match="guion"):
        llm.invoke("2")


def test_falso_sirve_with_structured_output(monkeypatch):
    class Comprension(BaseModel):  # el de verdad llega en la Tarea 6; aquí basta uno cualquiera
        tipo: str

    monkeypatch.setenv("LLM_PROVIDER", "falso")
    llamada = {"name": "Comprension", "args": {"tipo": "datos"}, "id": "1"}
    llm = crear_llm(guion=[AIMessage("", tool_calls=[llamada])])
    assert llm.with_structured_output(Comprension).invoke("¿Cómo va el 03141?") == Comprension(tipo="datos")


def test_tokens_de_mensaje_sin_uso_es_cero():
    assert tokens_de(AIMessage("sin usage_metadata")) == (0, 0)


# ------------------------------------------------------------------ razonamiento de Nemotron


def test_limpiar_razonamiento():
    assert limpiar_razonamiento("<think>pienso</think>\nRespuesta [F1]") == "Respuesta [F1]"
    assert limpiar_razonamiento("Sin etiquetas") == "Sin etiquetas"
    assert limpiar_razonamiento("<think>\nvarias\nlíneas\n</think>Hola") == "Hola"


def test_limpiar_razonamiento_sin_cerrar_quita_hasta_el_final():
    # Respuesta cortada a medias: el razonamiento nunca llega al usuario, aunque quede vacía.
    assert limpiar_razonamiento("<think>empiezo a pensar y se corta") == ""


# ------------------------------------------------------------------ configuración de conversaciones


def test_conversaciones_valores_por_defecto(monkeypatch):
    monkeypatch.delenv("CONVERSACIONES_RUTA", raising=False)
    monkeypatch.delenv("CONVERSACIONES_RETENCION_DIAS", raising=False)
    assert conversaciones_ruta() == "data/conversaciones.db" and conversaciones_retencion_dias() == 7
    monkeypatch.setenv("CONVERSACIONES_RETENCION_DIAS", "3")
    assert conversaciones_retencion_dias() == 3

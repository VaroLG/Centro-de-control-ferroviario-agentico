"""Capa del modelo de lenguaje (docs/diseno_agentes.md A1, A3; ADR 0012).

`crear_llm()` lee LLM_PROVIDER y devuelve el modelo de chat que usará el grafo:

- `nvidia`, `groq`, `local` → `ChatOpenAI` de langchain-openai con la `base_url` de cada uno.
  Por qué UNA sola clase: los tres hablan el formato de la API de OpenAI (/chat/completions con
  `tools`), así que el mismo cliente da el mismo comportamiento con herramientas en todos. Cambiar de
  proveedor es cambiar tres variables del .env, no código.
- `falso` → `ModeloFalso`: devuelve, en orden, los mensajes de un guion que escribe cada test (llamadas a
  herramientas incluidas). Sin red ni clave: es lo que usa la CI. Mismo patrón que EMBEDDINGS_PROVIDER=falso.

Antiobjetivo (A1, A3): NUNCA se cambia de proveedor ni de modelo automáticamente. Si NVIDIA falla, la
consulta falla con un mensaje claro; pasar a Groq lo decide una persona editando el .env. Por eso un
proveedor vacío, desconocido o sin clave es un error (`LLMNoConfigurado`) y no un "mejor esto que nada".
Los reintentos (máx. 3, con espera, ante 429/5xx) los hace el propio ChatOpenAI y son al MISMO modelo.
"""

from __future__ import annotations

import re
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai import ChatOpenAI
from pydantic import Field

from ccf import config

# URL de cada proveedor real, en el código (A3). LLM_BASE_URL la sustituye si hace falta (p. ej. LM Studio).
URLS: dict[str, str] = {
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "local": "http://localhost:11434/v1",  # Ollama; LM Studio escucha en :1234
}

# Modelo si LLM_MODEL está vacía. `local` no tiene: depende de lo que cada uno haya descargado.
MODELOS_POR_DEFECTO: dict[str, str] = {
    "nvidia": "nvidia/nemotron-3-ultra-550b-a55b",  # alternativa: nvidia/nemotron-3.5-super-vl-120b-a12b (A2, ADR 0012)
    "groq": "openai/gpt-oss-120b",
}

TEMPERATURA = 0  # respuestas reproducibles: mismo dato → misma respuesta (y tests de evaluación estables)
# Por llamada; el límite de 180 s por consulta entera lo pone el servicio (servicio.py). Eran 30 s y 3 reintentos, pero
# una generación larga del Ultra (600-800 tokens) roza los 30 s: se cortaba, se tiraba y se repetía desde cero
# (2026-12-09: 119,5 s en una sola llamada). Con 60 s cabe; y basta 1 reintento (ante 429/5xx, al mismo modelo).
TIEMPO_MAXIMO_S = 60
REINTENTOS = 1


class LLMNoConfigurado(Exception):
    """Falta o sobra algo en LLM_*: el agente no puede arrancar (la API lo traduce a un 503)."""


def crear_llm(guion: list[AIMessage] | None = None) -> BaseChatModel:
    """Modelo de chat según LLM_PROVIDER. `guion` solo se usa con `falso` (tests)."""
    proveedor = config.llm_proveedor()
    if proveedor == "falso":
        return ModeloFalso(guion=list(guion or []))  # copia: el test conserva su lista intacta

    if proveedor not in URLS:
        validos = ", ".join([*URLS, "falso"])
        raise LLMNoConfigurado(f"LLM_PROVIDER={proveedor!r} no es válido; usa uno de: {validos}")

    modelo = config.llm_modelo() or MODELOS_POR_DEFECTO.get(proveedor)
    if not modelo:
        raise LLMNoConfigurado(f"LLM_PROVIDER={proveedor} no tiene modelo por defecto: rellena LLM_MODEL")

    clave = config.llm_api_clave()
    if not clave:
        if proveedor != "local":
            # Sin esto, ChatOpenAI usaría OPENAI_API_KEY del entorno (si existe) y la mandaría a otro proveedor.
            raise LLMNoConfigurado(f"LLM_PROVIDER={proveedor} necesita LLM_API_KEY")
        clave = "no-necesaria"  # Ollama/LM Studio no la comprueban, pero el cliente de OpenAI exige una

    return ChatOpenAI(
        model=modelo,
        base_url=config.llm_base_url() or URLS[proveedor],
        api_key=clave,
        temperature=TEMPERATURA,
        timeout=TIEMPO_MAXIMO_S,
        max_retries=REINTENTOS,
    )


class ModeloFalso(BaseChatModel):
    """Modelo de chat con guion, para tests: la llamada n devuelve `guion[n]`.

    - `llamadas` guarda los mensajes que recibió en cada llamada: el test puede comprobar qué vio el LLM
      (p. ej. que los resultados de una herramienta llegan envueltos como datos no confiables, A6).
    - `bind_tools` devuelve el propio modelo: las herramientas no cambian el guion, pero así el grafo
      usa exactamente el mismo código que con ChatOpenAI. Con eso también funciona
      `with_structured_output` (LangChain lo monta sobre `bind_tools` + un lector de tool_calls).
    - Cada respuesta lleva 10 tokens de entrada y 5 de salida, para probar el recuento sin modelo real.
    """

    guion: list[AIMessage]
    llamadas: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "falso"

    def bind_tools(self, tools: Any, **kwargs: Any) -> ModeloFalso:
        return self

    def _generate(self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        self.llamadas.append(list(messages))
        n = len(self.llamadas)
        if n > len(self.guion):
            # Más llamadas de las previstas: suele ser un bucle del grafo. Mejor que el test lo vea.
            raise RuntimeError(f"ModeloFalso: llamada {n}, pero el guion solo tiene {len(self.guion)} mensajes")
        uso = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
        mensaje = self.guion[n - 1].model_copy(update={"usage_metadata": uso})  # copia: el guion no cambia
        return ChatResult(generations=[ChatGeneration(message=mensaje)])


# `<think>…</think>` de los modelos que razonan en voz alta (Nemotron). Si la respuesta se cortó y no hay
# cierre, se quita hasta el final (\Z): el razonamiento nunca llega al usuario, aunque el texto quede vacío.
_RAZONAMIENTO = re.compile(r"<think>.*?(?:</think>|\Z)", re.DOTALL)


def limpiar_razonamiento(texto: str) -> str:
    """Quita los bloques de razonamiento antes de validar y de responder (foco de revisión 3)."""
    return _RAZONAMIENTO.sub("", texto).strip()


def tokens_de(mensaje: AIMessage) -> tuple[int, int]:
    """(entrada, salida) de una respuesta; (0, 0) si el proveedor no los informa."""
    uso = mensaje.usage_metadata or {}
    return uso.get("input_tokens", 0), uso.get("output_tokens", 0)

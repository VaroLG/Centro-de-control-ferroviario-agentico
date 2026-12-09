"""Conversaciones del agente (docs/diseno_agentes.md A10).

De momento solo el recorte del contexto que ve el LLM; la Tarea 7 añade el guardado en SQLite y la limpieza.
"""

from __future__ import annotations

from langchain_core.messages import AnyMessage

TURNOS_CONTEXTO = 3  # A10: el LLM ve los 3 últimos turnos; más contexto = más tokens y más latencia


def ultimos_turnos(mensajes: list[AnyMessage], n: int = TURNOS_CONTEXTO) -> list[AnyMessage]:
    """Los últimos n turnos de la conversación. Un turno = pregunta + respuesta final = 2 mensajes, porque
    `mensajes` solo guarda eso (lo intermedio de cada consulta no se acumula)."""
    return mensajes[-2 * n:] if n > 0 else []  # ojo: mensajes[-0:] devolvería TODA la lista

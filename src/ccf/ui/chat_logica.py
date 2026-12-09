"""Lógica pura del chat con el agente (Tarea 9, diseño A12): textos y carga inicial, sin Streamlit.

Va aparte de la página (`paginas/chat.py`) para probarla con funciones normales, sin `AppTest`, y en la CI, que
no instala el extra `ui`. La página solo pinta lo que estas funciones devuelven.
"""

from uuid import uuid4

from ccf.api.esquemas import CitaSalida, ConsultaSalida, TurnoSalida
from ccf.cliente_api import ClienteAPI
from ccf.config import conversaciones_retencion_dias


def citas_en_markdown(citas: list[CitaSalida]) -> str:
    """Una línea por cita: marca, enlace al documento y "(derogado)" si el fragmento ya no está vigente.

    La URL viene de la API (la pone el código, nunca el LLM: A7), así que el enlace es de fiar.
    """
    return "\n".join(
        f"- **[{c.marca}]** [{c.titulo_doc} · {c.seccion}]({c.url_origen})" + ("" if c.vigente else " (derogado)")
        for c in citas
    )


def resumen_tecnico(salida: ConsultaSalida) -> str:
    """Texto del desplegable técnico: herramientas usadas, modelo, latencia y tokens."""
    herramientas = ", ".join(f"`{h}`" for h in salida.herramientas_usadas) or "ninguna"
    segundos = f"{salida.latencia_ms / 1000:.1f}".replace(".", ",")  # coma decimal, en español
    # Dos espacios al final de una línea de markdown = salto de línea (sin ellos todo saldría en un párrafo).
    return (
        f"**Herramientas:** {herramientas}  \n"
        f"**Modelo:** {salida.modelo}  \n"
        f"**Latencia:** {segundos} s  \n"
        f"**Tokens:** {salida.tokens_entrada} de entrada · {salida.tokens_salida} de salida"
    )


def conversacion_inicial(
    cliente: ClienteAPI, conversacion_id: str | None
) -> tuple[str, list[TurnoSalida], str | None]:
    """Decide con qué conversación abre el chat: `(id a usar, turnos a pintar, aviso o None)`.

    - Sin id (URL sin `?conversacion=`): una nueva, sin preguntar a la API. El id lo crea la UI con el mismo
      formato que el servicio (uuid4 en hexadecimal), así la URL es un enlace válido desde el primer momento.
    - Con id que la API no conoce (la limpieza borra las inactivas: foco de revisión 4): una nueva y un aviso.
    - Con id conocido: ese id y sus turnos guardados.

    Los fallos de la API (`APINoDisponible`, `ErrorAPI`) no se capturan aquí: suben a la página, que avisa.
    """
    if conversacion_id is None:
        return uuid4().hex, [], None
    guardada = cliente.conversacion(conversacion_id)
    if guardada is None:
        dias = conversaciones_retencion_dias()
        return uuid4().hex, [], f"La conversación ya no existe (se borran tras {dias} días sin uso); empezamos una nueva."
    return conversacion_id, guardada.turnos, None

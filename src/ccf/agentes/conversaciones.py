"""Conversaciones del agente (docs/diseno_agentes.md A10).

Se guardan con el checkpointer de LangGraph: cada conversación es un *hilo* (thread_id = conversacion_id) y cada
paso del grafo deja en él un *checkpoint* con el estado completo. Al invocar el grafo con el mismo thread_id,
LangGraph carga el último checkpoint y sigue desde ahí: así "recuerda" la conversación.

- `abrir_checkpointer`: el SqliteSaver de data/conversaciones.db (separada de ccf.db, A10).
- `ultimos_turnos`: lo poco que ve el LLM de esa conversación (3 turnos).
- `mensaje_final`: el AIMessage con el que acaba cada turno (lo escriben el grafo y, si este falla, el servicio).
- `turnos_guardados`: la conversación entera, para que la UI repinte el chat (GET /conversaciones/{id}).
- `limpiar_inactivas`: al arrancar la API borra las conversaciones sin uso en N días.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver

from ccf.agentes import modelos
from ccf.agentes.modelos import RespuestaAgente, TurnoGuardado

TURNOS_CONTEXTO = 3  # A10: el LLM ve los 3 últimos turnos; más contexto = más tokens y más latencia


def ultimos_turnos(mensajes: list[AnyMessage], n: int = TURNOS_CONTEXTO) -> list[AnyMessage]:
    """Los últimos n turnos de la conversación. Un turno = pregunta + respuesta final = 2 mensajes, porque
    `mensajes` solo guarda eso (lo intermedio de cada consulta no se acumula)."""
    return mensajes[-2 * n:] if n > 0 else []  # ojo: mensajes[-0:] devolvería TODA la lista


# Tipos propios que viajan en el estado del grafo (T9, 2026-12-11). Sin lista, LangGraph los carga con el aviso
# "Deserializing unregistered type … will be blocked in a future version"; con lista, uno que falte se bloquea y la
# conversación vuelve a medias: test_los_tipos_propios_se_recuperan_tal_cual_y_con_lista_explicita relee un turno
# completo (datos + documentos). Solo los del PRIMER nivel del estado: LangGraph los rehace con model_construct y
# lo anidado (fragmentos, citas) vuelve como diccionario, sin pasar por la lista. Si se añade un campo al estado
# con un modelo propio, añadirlo aquí.
TIPOS_GUARDADOS = (modelos.Comprension, modelos.ResultadoHerramienta, modelos.RespuestaAgente)


def abrir_checkpointer(ruta: str) -> SqliteSaver:
    """Abre (o crea) la base de conversaciones; las tablas las crea SqliteSaver al primer uso (sin Alembic).
    Quien la abre la cierra con `checkpointer.conn.close()`."""
    Path(ruta).parent.mkdir(parents=True, exist_ok=True)  # en un clon limpio la carpeta puede no existir
    # check_same_thread=False: FastAPI atiende cada petición `def` en un hilo distinto y todas comparten esta
    # conexión. Es seguro porque SqliteSaver ya pasa cada operación por su propio lock.
    serde = JsonPlusSerializer(allowed_msgpack_modules=[(t.__module__, t.__name__) for t in TIPOS_GUARDADOS])
    return SqliteSaver(sqlite3.connect(ruta, check_same_thread=False), serde=serde)


def mensaje_final(respuesta: RespuestaAgente) -> AIMessage:
    """El mensaje con el que acaba un turno. Lleva la RespuestaAgente entera en additional_kwargs: así queda
    guardada en la conversación y `turnos_guardados` repinta cada turno con sus citas. Como dict JSON, que es como
    vuelve del checkpointer (ChatOpenAI no manda additional_kwargs al proveedor: no gasta tokens)."""
    return AIMessage(respuesta.respuesta, additional_kwargs={"respuesta": respuesta.model_dump(mode="json")})


def turnos_guardados(checkpointer: BaseCheckpointSaver, conversacion_id: str) -> list[TurnoGuardado] | None:
    """Los turnos completos de una conversación, o None si no existe (nunca existió o ya la borró la limpieza)."""
    tupla = checkpointer.get_tuple({"configurable": {"thread_id": conversacion_id}})  # sin id = el último
    if tupla is None:
        return None
    mensajes = tupla.checkpoint["channel_values"].get("mensajes", [])
    # Turno = pregunta seguida de su `mensaje_final`. Una pregunta sin respuesta (corte a mitad de consulta) no forma par y se omite.
    return [
        TurnoGuardado(pregunta=pregunta.content, respuesta=RespuestaAgente.model_validate(final.additional_kwargs["respuesta"]))
        for pregunta, final in pairwise(mensajes)  # (m0, m1), (m1, m2)…: cada mensaje con el siguiente
        if isinstance(pregunta, HumanMessage) and isinstance(final, AIMessage) and "respuesta" in final.additional_kwargs
    ]


def limpiar_inactivas(checkpointer: BaseCheckpointSaver, dias: int, ahora: datetime) -> int:
    """Borra las conversaciones ENTERAS cuyo último checkpoint es anterior a `ahora - dias`; devuelve cuántas.
    `ahora` con zona horaria: el `ts` de los checkpoints lo pone LangGraph en UTC con zona."""
    # Solo la API común a todos los checkpointers (memoria, SQLite y, en la fase 9, Postgres).
    # Limitación conocida: lee y deserializa TODOS los checkpoints; basta una vez al arrancar, pasar a SQL si tarda en arrancar.
    ultimo: dict[str, datetime] = {}
    for tupla in checkpointer.list(None):  # None = de todas las conversaciones
        hilo = tupla.config["configurable"]["thread_id"]
        ts = datetime.fromisoformat(tupla.checkpoint["ts"])
        ultimo[hilo] = max(ts, ultimo.get(hilo, ts))  # cuenta el ÚLTIMO: una conversación vieja pero en uso se queda
    limite = ahora - timedelta(days=dias)
    viejas = [hilo for hilo, ts in ultimo.items() if ts < limite]
    for hilo in viejas:  # después de recorrer `list`: no se borra con su cursor todavía abierto
        checkpointer.delete_thread(hilo)  # checkpoints y escrituras pendientes del hilo
    return len(viejas)

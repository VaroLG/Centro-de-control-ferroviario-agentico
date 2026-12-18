"""Servicio del agente: lo que usan POST /consulta y GET /conversaciones/{id} (docs/diseno_agentes.md A3, A10, A11).

Añade al grafo lo que el grafo no hace por sí mismo:
- Un id de conversación nuevo si no llega ninguno.
- Tiempo máximo por consulta (180 s): el grafo corre en un hilo del pool y se le espera con
  `futuro.result(timeout=…)`. Un hilo de Python no se puede matar: tras el tiempo máximo se responde con el mensaje
  fijo y el grafo sigue en segundo plano hasta acabar (por eso el pool tiene tope).
- Un fallo (el LLM no responde tras sus reintentos, o lanza) → mensaje fijo, guardado en la conversación.
- Las medidas para /metrics (tiempo por nodo, llamadas al LLM): las devuelve y las registra la ruta, así este
  paquete no sabe nada de Prometheus.
- Las trazas en Langfuse (fase 11, opcional): si hay claves, cada consulta se envía como una traza con sus pasos.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Any
from uuid import uuid4

from langchain_core.callbacks import BaseCallbackHandler
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from ccf import config
from ccf.agentes.conversaciones import abrir_checkpointer, limpiar_inactivas, mensaje_final, turnos_guardados
from ccf.agentes.grafo import construir_grafo
from ccf.agentes.guardrails import MENSAJES
from ccf.agentes.herramientas import Herramientas
from ccf.agentes.llm import crear_llm
from ccf.agentes.modelos import MotivoRechazo, RespuestaAgente, TurnoGuardado
from ccf.cliente_api import ClienteAPI
from ccf.rag.busqueda import buscar

log = logging.getLogger(__name__)

# Por consulta entera (A11); cada llamada al LLM tiene además sus 60 s (llm.py). Eran 90 s, pero con el razonamiento
# del Ultra activado (se decidió mantenerlo) planificar y redactar gastan ~35 s cada uno: una consulta de estación
# acabó a los 90,5 s (2026-12-09). El cliente de la UI espera algo más (cliente_api.TIMEOUT_CONSULTA_S).
TIEMPO_MAXIMO_S = 180.0
NOMBRE_TRAZA = "consulta_agente"  # cómo se llama cada traza en Langfuse
HILOS = 4  # consultas a la vez. Sobra para un usuario en local y pone tope a las que siguen tras agotar el tiempo


@dataclass
class Consulta:
    """Lo que devuelve `consultar`: la respuesta (cuerpo de /consulta) y sus medidas para /metrics."""

    respuesta: RespuestaAgente
    tiempos: dict[str, float]  # segundos por nodo (vacío si no hubo estado final: error o tiempo agotado)
    llamadas_ok: int
    llamadas_error: int


class _ContadorLLM(BaseCallbackHandler):
    """Callback de LangChain: va en la config de la consulta y LangGraph lo hace llegar a cada llamada al LLM de
    los nodos. Cuenta las que acaban bien y las que fallan. Los reintentos internos de ChatOpenAI (429/5xx) no se
    ven: una llamada que falla tras agotarlos cuenta como un solo error."""

    def __init__(self) -> None:
        self.ok = 0
        self.error = 0

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        self.ok += 1

    def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
        self.error += 1


class ServicioAgente:
    """El grafo compilado y su checkpointer, con tiempo máximo y mensajes fijos ante fallos."""

    def __init__(
        self,
        grafo: CompiledStateGraph,
        checkpointer: BaseCheckpointSaver,
        proveedor: str,
        modelo: str,
        tiempo_maximo_s: float = TIEMPO_MAXIMO_S,
        trazas: BaseCallbackHandler | None = None,
    ) -> None:
        self.grafo = grafo
        self.trazas = trazas  # handler de Langfuse, o None si las trazas están apagadas
        self.checkpointer = checkpointer
        self.proveedor = proveedor  # para las respuestas fijas, que no pasan por el nodo final del grafo
        self.modelo = modelo
        self.tiempo_maximo_s = tiempo_maximo_s
        self._hilos = ThreadPoolExecutor(max_workers=HILOS, thread_name_prefix="agente")
        # Conversaciones con un grafo en marcha. Un grafo que agota el tiempo SIGUE en su hilo; si en ese rato llega
        # otra pregunta de la misma conversación, no se lanza un segundo grafo: los dos escribirían a la vez en los
        # checkpoints del mismo thread_id. El cerrojo hace atómico "¿está ocupada? → márcala".
        self._en_marcha: set[str] = set()
        self._cerrojo = threading.Lock()

    def consultar(self, pregunta: str, conversacion_id: str | None = None) -> Consulta:
        conversacion_id = conversacion_id or uuid4().hex
        contador = _ContadorLLM()
        configuracion: dict[str, Any] = {"configurable": {"thread_id": conversacion_id}, "callbacks": [contador]}
        if self.trazas is not None:
            # Un callback más, igual que el contador: LangGraph lo pasa a cada nodo, llamada al LLM y herramienta, y
            # Langfuse arma con eso el árbol de la traza. `langfuse_session_id` agrupa las trazas de una misma
            # conversación (en Langfuse, "Sessions"): se ve la charla entera, turno a turno.
            configuracion["callbacks"].append(self.trazas)
            configuracion["metadata"] = {"langfuse_session_id": conversacion_id}
            # Nombre de la traza (buenas prácticas de Langfuse): sin él sale el genérico "LangGraph" y no se filtra bien.
            configuracion["run_name"] = NOMBRE_TRAZA
        inicio = time.perf_counter()
        with self._cerrojo:
            if conversacion_id in self._en_marcha:
                # No se guarda en la conversación: el grafo anterior aún escribe en ella.
                return Consulta(self._fija("consulta_en_marcha", conversacion_id, inicio, motivo="entrada"), {}, 0, 0)
            self._en_marcha.add(conversacion_id)
        try:
            futuro = self._hilos.submit(self.grafo.invoke, {"pregunta": pregunta}, configuracion)
        except BaseException:  # p. ej. el pool ya cerrado al parar la API: que la conversación no quede ocupada
            self._liberar(conversacion_id)
            raise
        try:
            estado = futuro.result(timeout=self.tiempo_maximo_s)
        except TimeoutError:
            # No se escribe en la conversación: el grafo sigue en su hilo y los dos escribirían a la vez. Si acaba,
            # su respuesta queda guardada (aunque el usuario no la viera). Hasta entonces la conversación sigue
            # ocupada: la libera el propio grafo al terminar (el callback se ejecuta cuando el futuro acaba).
            log.warning("Consulta %s: más de %s s, se responde con el mensaje fijo", conversacion_id, self.tiempo_maximo_s)
            futuro.add_done_callback(lambda _: self._liberar(conversacion_id))
            respuesta = self._fija("tiempo_agotado", conversacion_id, inicio)
        except Exception:
            log.exception("Consulta %s: falló el grafo (normalmente el LLM)", conversacion_id)
            respuesta = self._fija("llm_no_disponible", conversacion_id, inicio)
            # Aquí el grafo ya paró: se guarda el turno con el mensaje fijo, igual que lo vio el usuario, para que el
            # repintado y los 3 turnos de contexto no se desalineen. as_node="rechazar": como si lo hubiera escrito
            # ese nodo, que acaba en END, así no queda ningún paso pendiente para la próxima pregunta.
            try:
                self.grafo.update_state(
                    {"configurable": {"thread_id": conversacion_id}},
                    {"respuesta": respuesta, "mensajes": [mensaje_final(respuesta)]},
                    as_node="rechazar",
                )
            finally:
                self._liberar(conversacion_id)  # después de guardar: nadie más escribe mientras tanto
        else:
            self._liberar(conversacion_id)
            return Consulta(estado["respuesta"], estado["tiempos"], contador.ok, contador.error)
        return Consulta(respuesta, {}, contador.ok, contador.error)

    def _liberar(self, conversacion_id: str) -> None:
        with self._cerrojo:
            self._en_marcha.discard(conversacion_id)

    def conversacion(self, conversacion_id: str) -> list[TurnoGuardado] | None:
        return turnos_guardados(self.checkpointer, conversacion_id)

    def cerrar(self) -> None:
        """Al parar la API. No espera a las consultas que sigan en segundo plano."""
        self._hilos.shutdown(wait=False, cancel_futures=True)
        if self.trazas is not None:
            # Langfuse envía las trazas por tandas, en segundo plano: al parar la API se manda lo pendiente, o las
            # últimas consultas antes de cerrar el contenedor no llegarían. Igual que al crearlo, un fallo no molesta.
            try:
                from langfuse import get_client

                get_client().flush()
            except Exception:
                log.warning("No se pudieron enviar las últimas trazas a Langfuse al cerrar", exc_info=True)
        conexion = getattr(self.checkpointer, "conn", None)  # el SqliteSaver; el de memoria de los tests no tiene
        if conexion is not None:
            conexion.close()

    def _fija(self, clave: str, conversacion_id: str, inicio: float, motivo: MotivoRechazo = "error") -> RespuestaAgente:
        return RespuestaAgente(
            conversacion_id=conversacion_id, respuesta=MENSAJES[clave], rechazada=True, motivo=motivo,
            proveedor=self.proveedor, modelo=self.modelo, latencia_ms=int((time.perf_counter() - inicio) * 1000),
        )


def crear_servicio_por_defecto() -> ServicioAgente:
    """El servicio de verdad según LLM_* y CONVERSACIONES_*. Lanza LLMNoConfigurado si falta configuración.
    Al crearlo (al arrancar la API) borra las conversaciones inactivas (A10)."""
    llm = crear_llm()  # lo primero: si falta configuración, no se llega a abrir la base de conversaciones
    checkpointer = abrir_checkpointer(config.conversaciones_ruta())
    ahora = partial(datetime.now, UTC)
    borradas = limpiar_inactivas(checkpointer, config.conversaciones_retencion_dias(), ahora())
    log.info("Conversaciones inactivas borradas al arrancar: %d", borradas)
    herramientas = Herramientas(ClienteAPI(), buscar, ahora=ahora)  # ClienteAPI() = CCF_API_URL, la propia API
    grafo = construir_grafo(llm, herramientas, checkpointer, herramientas.glosario, ahora)
    modelo = getattr(llm, "model_name", None) or llm._llm_type  # como en construir_grafo
    return ServicioAgente(grafo, checkpointer, config.llm_proveedor(), modelo, trazas=crear_trazas())


def crear_trazas() -> BaseCallbackHandler | None:
    """El handler de Langfuse si hay claves (config.trazas_langfuse); si no, o si falla al crearse, None.

    Las trazas son para MIRAR el agente, no parte de él: un fallo aquí (librería sin instalar, configuración rara)
    se avisa en el log y el agente sigue funcionando sin trazas. Por lo mismo, se importa aquí dentro: sin claves,
    langfuse ni se carga.
    """
    if not config.trazas_langfuse():
        return None
    try:
        from langfuse.langchain import CallbackHandler

        handler = CallbackHandler()
    except Exception:
        log.exception("No se pudieron activar las trazas de Langfuse: el agente sigue sin ellas")
        return None
    log.info("Trazas del agente activadas: cada consulta se envía a Langfuse")
    return handler

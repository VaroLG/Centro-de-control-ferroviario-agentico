"""POST /consulta y GET /conversaciones/{id}: el agente (docs/diseno_agentes.md A11, A14).

Las dos rutas se declaran con `def`, no `async def`: el agente llama a esta misma API por HTTP (ClienteAPI). FastAPI
ejecuta una ruta `def` en un hilo aparte, así el bucle de eventos queda libre para atender esas llamadas; con
`async def`, la llamada síncrona bloquearía el bucle, que se quedaría esperándose a sí mismo.

No importa nada de ccf.agentes salvo `guardrails` (sin dependencias): la API arranca sin el extra `agentes`.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from ccf.agentes.guardrails import MENSAJES
from ccf.api.esquemas import ConsultaEntrada, ConsultaSalida, ConversacionSalida, TurnoSalida
from ccf.api.metricas import MetricasAPI

router = APIRouter(tags=["agente"])

SIN_AGENTE = {503: {"description": "El asistente no está configurado (falta el extra `agentes` o LLM_PROVIDER)"}}


@router.post(
    "/consulta",
    response_model=ConsultaSalida,
    summary="Pregunta en lenguaje natural sobre el estado de la red o la normativa",
    responses=SIN_AGENTE,
)
def consultar(entrada: ConsultaEntrada, request: Request) -> ConsultaSalida:
    """Responde con datos de la API y normativa del RAG, con citas comprobables. Síncrona, sin streaming, 180 s
    como mucho. Una pregunta fuera de ámbito, un intento de manipulación o un fallo del modelo devuelven un 200
    con `rechazada=true`, el `motivo` y un mensaje fijo."""
    consulta = _agente(request).consultar(entrada.pregunta, entrada.conversacion_id)
    _registrar(request.app.state.metricas, consulta)
    return ConsultaSalida.model_validate(consulta.respuesta)


@router.get(
    "/conversaciones/{conversacion_id}",
    response_model=ConversacionSalida,
    summary="Turnos guardados de una conversación (para repintar el chat)",
    responses={**SIN_AGENTE, 404: {"description": "No existe (o se borró tras días sin uso)"}},
)
def leer_conversacion(conversacion_id: str, request: Request) -> ConversacionSalida:
    turnos = _agente(request).conversacion(conversacion_id)
    if turnos is None:
        raise HTTPException(404, "Conversación no encontrada: no existe o se borró tras días sin uso")
    return ConversacionSalida(conversacion_id=conversacion_id, turnos=[TurnoSalida.model_validate(t) for t in turnos])


def _agente(request: Request) -> Any:
    agente = request.app.state.agente
    if agente is None:
        raise HTTPException(503, MENSAJES["llm_no_configurado"])
    return agente


def _registrar(metricas: MetricasAPI, consulta: Any) -> None:
    """Las métricas del agente (A14) a partir de la respuesta y las medidas de `ServicioAgente.consultar`."""
    r = consulta.respuesta
    resultado = "error" if r.motivo == "error" else "rechazada" if r.rechazada else "respondida"
    metricas.agente_consultas.labels(resultado).inc()
    if resultado == "rechazada":
        metricas.agente_rechazos.labels(r.motivo).inc()
    metricas.agente_latencia.labels("total").observe(r.latencia_ms / 1000)
    for nodo, segundos in consulta.tiempos.items():
        metricas.agente_latencia.labels(nodo).observe(segundos)
    metricas.llm_tokens.labels("entrada", r.modelo).inc(r.tokens_entrada)
    metricas.llm_tokens.labels("salida", r.modelo).inc(r.tokens_salida)
    metricas.llm_llamadas.labels(r.modelo, "ok").inc(consulta.llamadas_ok)
    metricas.llm_llamadas.labels(r.modelo, "error").inc(consulta.llamadas_error)

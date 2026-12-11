"""Grafo del agente (docs/diseno_agentes.md A6-A9; plan_agentes.md Tarea 6).

    pregunta → filtro → entender → planificar ⇄ herramientas → redactar → validar → respuesta
                 │         │           │        (≤ 2 rondas)      ↑          │
                 └─────────┴───────────┴──→ rechazar              └─ fallo 1 ┤
                                     (mensaje fijo, sin LLM)  ←──── fallo 2 ─┘

- filtro: reglas sin LLM (capa 1 de A6) y, sobre todo, REINICIA los campos del turno. El checkpointer guarda
  todo el estado de la conversación: sin ese reinicio, la 2.ª pregunta vería los resultados, el borrador y las
  rondas de la 1.ª (foco de revisión 1).
- entender: el LLM clasifica (ámbito, manipulación) y reescribe la pregunta. Fuera, ayuda o manipulación →
  mensaje fijo sin gastar herramientas (A8).
- planificar ⇄ herramientas: el LLM pide herramientas y el código las ejecuta. Los límites los pone el CÓDIGO,
  no el prompt: tras 2 rondas ya no se planifica, y buscar_procedimientos se ejecuta como mucho una vez (A9).
- redactar: el LLM escribe con los resultados numerados [D1]/[F1] y envueltos como datos no confiables (A6, A7).
- validar: comprobación determinista de las citas (capa 3). 1.er fallo → se redacta otra vez con los errores;
  2.º fallo → mensaje fijo.
- rechazar: devuelve el mensaje fijo del caso. También la presentación de `ayuda`, que no es un rechazo.

`mensajes` es lo único que se acumula entre turnos (pregunta y respuesta final de cada uno): es lo que ve
`entender` de la conversación, y lo que la Tarea 8 devolverá en GET /conversaciones/{id}.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, TypedDict, get_args

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langchain_core.messages.tool import ToolCall
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph

from ccf.agentes import citas, prompts
from ccf.agentes.conversaciones import mensaje_final, ultimos_turnos
from ccf.agentes.guardrails import MENSAJES, envolver_no_confiable, filtrar_entrada
from ccf.agentes.herramientas import NOMBRES, Herramientas, hora_madrid
from ccf.agentes.llm import limpiar_razonamiento, tokens_de
from ccf.agentes.modelos import Comprension, MotivoRechazo, RespuestaAgente, ResultadoHerramienta
from ccf.config import llm_proveedor
from ccf.rag.modelos import OperadorRag

log = logging.getLogger(__name__)

MAX_RONDAS = 2  # de herramientas (A9): la mixta con Nemotron necesita las dos (una herramienta por llamada)
MAX_INTENTOS = 2  # de redacción (A7): el 2.º fallo del validador acaba en mensaje fijo
BUSCAR = "buscar_procedimientos"
OPERADORES_RAG = get_args(OperadorRag)  # ("Renfe", "Ouigo", "Iryo"): los únicos que entiende Filtros.operador


class EstadoAgente(TypedDict, total=False):
    # Se acumula entre turnos: add_messages AÑADE lo que devuelve cada nodo en vez de sustituir la lista.
    mensajes: Annotated[list[AnyMessage], add_messages]
    # --- Del turno: `filtro` los reinicia todos ---
    pregunta: str
    comprension: Comprension | None
    peticiones: list[ToolCall]  # lo que pidió `planificar` en su última llamada
    rondas: int
    resultados: list[ResultadoHerramienta]
    busquedas: int
    borrador: str
    errores: list[str]  # del validador, para el siguiente intento de redactar
    intentos: int
    rechazo: MotivoRechazo | None
    mensaje_fijo: str | None  # clave de MENSAJES con la que acaba la consulta (None = la redacta el LLM)
    respuesta: RespuestaAgente | None
    tokens: tuple[int, int]  # (entrada, salida), sumados en todas las llamadas al LLM del turno
    tiempos: dict[str, float]  # segundos por nodo (redactar suma sus dos intentos)


def construir_grafo(
    llm: BaseChatModel,
    herramientas: Herramientas,
    checkpointer: BaseCheckpointSaver,
    glosario: dict[str, str],
    ahora: Callable[[], datetime],
) -> CompiledStateGraph:
    """Compila el grafo. Se invoca con `{"pregunta": …}` y `config={"configurable": {"thread_id": id}}`."""
    con_herramientas = llm.bind_tools(herramientas.definiciones())
    # method="function_calling" (A9 [C]): Nemotron no admite response_format; con ChatOpenAI hay que pedirlo.
    clasificador = llm.with_structured_output(Comprension, method="function_calling", include_raw=True)
    modelo = getattr(llm, "model_name", None) or llm._llm_type  # ChatOpenAI tiene model_name; el falso, no

    # ----------------------------------------------------------------------------------------------
    # Nodos. Cada uno recibe el estado y devuelve SOLO los campos que cambia.
    # ----------------------------------------------------------------------------------------------

    def filtro(estado: EstadoAgente, config: RunnableConfig) -> dict[str, Any]:
        clave = filtrar_entrada(estado["pregunta"])
        return {
            "mensajes": [HumanMessage(estado["pregunta"])],
            "comprension": None, "peticiones": [], "rondas": 0, "resultados": [], "busquedas": 0,
            "borrador": "", "errores": [], "intentos": 0, "respuesta": None, "tokens": (0, 0), "tiempos": {},
            "rechazo": "entrada" if clave else None, "mensaje_fijo": clave,
        }

    def entender(estado: EstadoAgente, config: RunnableConfig) -> dict[str, Any]:
        # [:-1]: el último mensaje es la pregunta actual, que el prompt ya pone aparte.
        turnos = ultimos_turnos(estado["mensajes"][:-1])
        salida = clasificador.invoke(prompts.entender(estado["pregunta"], turnos, glosario, ahora()))
        comprension: Comprension | None = salida["parsed"]  # None si no rellenó Comprension (o lo hizo mal)
        cambios: dict[str, Any] = {"comprension": comprension, "tokens": _sumar(estado, salida["raw"])}
        if comprension is None:
            # Sin esta línea el fallo no deja rastro: el usuario ve "el modelo no responde" y el log, nada. El texto
            # va recortado: basta para ver si el modelo contestó en prosa, en otro formato o con razonamiento.
            log.warning(
                "entender: el modelo no rellenó Comprension (error de lectura: %s; respondió: %.300r)",
                salida.get("parsing_error"), salida["raw"].content,
            )
            cambios |= {"rechazo": "error", "mensaje_fijo": "llm_no_disponible"}
        elif comprension.manipulacion:
            cambios |= {"rechazo": "entender", "mensaje_fijo": "manipulacion"}
        elif comprension.ambito == "fuera":
            cambios |= {"rechazo": "entender", "mensaje_fijo": "fuera"}
        elif comprension.ambito == "ayuda":
            cambios |= {"mensaje_fijo": "ayuda"}  # sin `rechazo`: un saludo se atiende, no se rechaza
        return cambios

    def planificar(estado: EstadoAgente, config: RunnableConfig) -> dict[str, Any]:
        def pedir(insistir: bool) -> AIMessage:
            return con_herramientas.invoke(prompts.planificar(
                estado["comprension"], _bloques(estado["resultados"]), MAX_RONDAS - estado["rondas"], ahora(),
                insistir=insistir,
            ))

        mensaje = pedir(insistir=False)
        tokens = _sumar(estado, mensaje)
        if not mensaje.tool_calls and estado["rondas"] == 0:
            # Primera ronda sin pedir nada: una vez más, pidiendo la herramienta más cercana (2026-12-11, Álvaro:
            # aunque no se pueda responder exacto, se da lo relacionado; el mensaje fijo era una negativa seca).
            mensaje = pedir(insistir=True)
            tokens = _sumar({**estado, "tokens": tokens}, mensaje)
        cambios: dict[str, Any] = {"peticiones": mensaje.tool_calls, "tokens": tokens}
        if not mensaje.tool_calls and estado["rondas"] == 0:
            # Pregunta de datos o documentos sin consultar nada: el validador no exigiría citas y pasaría una
            # respuesta "de memoria". Se corta aquí (decisión de la Tarea 6).
            cambios |= {"rechazo": "validacion", "mensaje_fijo": "validacion"}
        return cambios

    def ejecutar(estado: EstadoAgente, config: RunnableConfig) -> dict[str, Any]:
        resultados, busquedas = list(estado["resultados"]), estado["busquedas"]
        # buscar, la última de la ronda (sorted es estable y False < True): así puede usar el operador de un
        # estado_tren pedido en la misma llamada.
        for peticion in sorted(estado["peticiones"], key=lambda p: p["name"] == BUSCAR):
            nombre, args = peticion["name"], dict(peticion["args"])
            if nombre == BUSCAR:
                if busquedas:
                    continue  # A9: ≤ 1 búsqueda; su resultado ya está en `resultados` (no se duplica)
                busquedas += 1
                # Operador: manda lo que dijo el usuario (argumento o `entender`); si no, el del tren consultado.
                operador = args.get("operador") or estado["comprension"].operador or _operador_de_tren(resultados)
                if operador:
                    args["operador"] = operador
            resultados.append(herramientas.ejecutar(nombre, args))  # nunca lanza (foco de revisión 2)
        return {"resultados": resultados, "busquedas": busquedas, "rondas": estado["rondas"] + 1}

    def redactar(estado: EstadoAgente, config: RunnableConfig) -> dict[str, Any]:
        mensaje = llm.invoke(prompts.redactar(
            estado["comprension"].pregunta_reescrita, _bloques(estado["resultados"]), estado["errores"], ahora(),
        ))
        return {"borrador": mensaje.text, "intentos": estado["intentos"] + 1, "tokens": _sumar(estado, mensaje)}

    def validar(estado: EstadoAgente, config: RunnableConfig) -> dict[str, Any]:
        texto = limpiar_razonamiento(estado["borrador"])  # el <think> de Nemotron nunca llega al usuario
        citables = citas.numerar(estado["resultados"])
        errores = ([] if texto else ["La respuesta está vacía: escribe la respuesta para el usuario."]) + citas.validar(
            texto, citables,
            rag_rechazado=any(r.rag_rechazado for r in estado["resultados"]),
            # Errores y rechazos del RAG no se pueden citar: si solo hubo eso, no se exigen marcas.
            hubo_herramientas=bool(citables),
        )
        if not errores:
            lista_citas, fuentes = citas.separar(texto, citables)
            return _final(estado, config, texto, citas=lista_citas, fuentes=fuentes)
        if estado["intentos"] < MAX_INTENTOS:
            return {"errores": errores}  # → redactar otra vez, con estos errores en el prompt
        # Dos borradores sin citas válidas: los datos consultados tal cual, escritos por el código (2026-12-11).
        if respaldo := citas.respuesta_con_datos(estado["resultados"], citables):
            lista_citas, fuentes = citas.separar(respaldo, citables)
            return _final(estado, config, respaldo, citas=lista_citas, fuentes=fuentes)
        return {"errores": errores, "rechazo": "validacion", "mensaje_fijo": "validacion"}

    def rechazar(estado: EstadoAgente, config: RunnableConfig) -> dict[str, Any]:
        motivo = estado["rechazo"]
        return _final(estado, config, MENSAJES[estado["mensaje_fijo"]], rechazada=motivo is not None, motivo=motivo)

    def _final(estado: EstadoAgente, config: dict, texto: str, **campos: Any) -> dict[str, Any]:
        """La respuesta del turno (cuerpo de /consulta) y su mensaje en la conversación."""
        entrada, salida = estado["tokens"]
        respuesta = RespuestaAgente(
            conversacion_id=config["configurable"]["thread_id"],
            respuesta=texto,
            herramientas_usadas=list(dict.fromkeys(r.herramienta for r in estado["resultados"])),  # sin repetir
            proveedor=llm_proveedor(),
            modelo=modelo,
            latencia_ms=int(sum(estado["tiempos"].values()) * 1000),
            tokens_entrada=entrada,
            tokens_salida=salida,
            **campos,
        )
        return {"respuesta": respuesta, "mensajes": [mensaje_final(respuesta)]}

    # ----------------------------------------------------------------------------------------------
    # Aristas. Cada función de enrutado mira el estado tras el nodo y dice cuál va después.
    # ----------------------------------------------------------------------------------------------

    def tras_filtro_o_entender(siguiente: str) -> Callable[[EstadoAgente], str]:
        return lambda estado: "rechazar" if estado["mensaje_fijo"] else siguiente

    def tras_planificar(estado: EstadoAgente) -> str:
        if estado["mensaje_fijo"]:
            return "rechazar"
        return "herramientas" if estado["peticiones"] else "redactar"

    def tras_herramientas(estado: EstadoAgente) -> str:
        return "planificar" if estado["rondas"] < MAX_RONDAS else "redactar"  # nunca una 3.ª ronda

    def tras_validar(estado: EstadoAgente) -> str:
        if estado["respuesta"] is not None:
            return END
        return "rechazar" if estado["mensaje_fijo"] else "redactar"

    grafo = StateGraph(EstadoAgente)
    for nombre, nodo in [
        ("filtro", filtro), ("entender", entender), ("planificar", planificar), ("herramientas", ejecutar),
        ("redactar", redactar), ("validar", validar), ("rechazar", rechazar),
    ]:
        grafo.add_node(nombre, _medido(nombre, nodo))
    grafo.add_edge(START, "filtro")
    grafo.add_conditional_edges("filtro", tras_filtro_o_entender("entender"), ["entender", "rechazar"])
    grafo.add_conditional_edges("entender", tras_filtro_o_entender("planificar"), ["planificar", "rechazar"])
    grafo.add_conditional_edges("planificar", tras_planificar, ["herramientas", "redactar", "rechazar"])
    grafo.add_conditional_edges("herramientas", tras_herramientas, ["planificar", "redactar"])
    grafo.add_edge("redactar", "validar")
    grafo.add_conditional_edges("validar", tras_validar, ["redactar", "rechazar", END])
    grafo.add_edge("rechazar", END)
    return grafo.compile(checkpointer=checkpointer)


# =====================================================================================
# Ayudantes (sin estado propio)
# =====================================================================================


def _medido(nombre: str, nodo: Callable[[EstadoAgente, RunnableConfig], dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Envuelve un nodo para sumar su duración a `tiempos[nombre]` (la latencia de la respuesta sale de ahí)."""

    # `config: RunnableConfig`: LangGraph mira la anotación para pasarle la configuración (thread_id).
    def medido(estado: EstadoAgente, config: RunnableConfig) -> dict[str, Any]:
        inicio = time.perf_counter()
        cambios = nodo(estado, config)
        tiempos = cambios.get("tiempos", estado.get("tiempos", {}))  # `filtro` los reinicia: usar los suyos
        return {**cambios, "tiempos": {**tiempos, nombre: tiempos.get(nombre, 0.0) + time.perf_counter() - inicio}}

    return medido


def _sumar(estado: EstadoAgente, mensaje: AIMessage) -> tuple[int, int]:
    (entrada, salida), (nueva_entrada, nueva_salida) = estado["tokens"], tokens_de(mensaje)
    return entrada + nueva_entrada, salida + nueva_salida


def _operador_de_tren(resultados: list[ResultadoHerramienta]) -> str | None:
    """El operador del primer tren consultado con estado_tren, si es uno de los que conoce el RAG."""
    return next((d["operador"] for r in resultados if r.herramienta == "estado_tren"
                 for d in r.datos if d.get("operador") in OPERADORES_RAG), None)


def _bloques(resultados: list[ResultadoHerramienta]) -> str:
    """Los resultados como texto para el prompt: cada uno con su marca [F…]/[D…] y envuelto (A6 capa 2, A7)."""
    # numerar() recorre los resultados en este mismo orden (F por fragmento, D por resultado de datos, nada para
    # errores y rechazos), así que basta con ir sacando sus marcas una a una.
    marcas = iter(citas.numerar(resultados))
    partes: list[str] = []
    for r in resultados:
        # El nombre lo eligió el LLM (podría ser "borrar_todo" o algo peor): fuera del atributo si no es nuestro.
        origen = r.herramienta if r.herramienta in NOMBRES else "desconocida"
        if r.error is not None:
            partes.append(envolver_no_confiable(origen, f"ERROR: {r.error}"))
        elif r.rag_rechazado:
            partes.append(envolver_no_confiable(origen, "La búsqueda no encontró información fiable."))
        elif r.fragmentos:
            for encontrado in r.fragmentos:
                f = encontrado.fragmento
                cabecera = f"{encontrado.cita.titulo_doc} — {f.ruta}" + ("" if f.vigente else " (DEROGADO)")
                partes.append(f"[{next(marcas)}]\n" + envolver_no_confiable(origen, f"{cabecera}\n{f.texto}"))
        else:
            # La hora, como las de los datos, ya en hora de Madrid (ver herramientas.hora_madrid).
            cuerpo = json.dumps(
                {"fuente": r.fuente, "hora": hora_madrid(r.hora) if r.hora else None, "nota": r.nota, "datos": r.datos},
                ensure_ascii=False,
            )
            if r.total > len(r.datos):
                cuerpo += f"\n(y {r.total - len(r.datos)} más)"
            partes.append(f"[{next(marcas)}]\n" + envolver_no_confiable(origen, cuerpo))
    return "\n\n".join(partes)

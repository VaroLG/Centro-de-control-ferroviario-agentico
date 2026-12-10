"""Modelos del agente: lo que entiende de la pregunta, lo que devuelven las herramientas y la respuesta final.

Diseño: docs/diseno_agentes.md A5, A7, A9. Heredan de `ModeloDominio` (extra="forbid"): un campo con errata
es un error nuestro y debe avisar, también cuando el LLM rellena `Comprension` con una llamada a función.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from ccf.processing.modelos import ModeloDominio
from ccf.rag.modelos import FragmentoEncontrado, OperadorRag

# Qué tipo de pregunta es (nodo `entender`, A9). `ayuda` = saludos y "¿qué sabes hacer?": mensaje fijo.
Ambito = Literal["datos", "documentos", "mixta", "ayuda", "fuera"]
# En qué paso se paró la consulta: filtro de entrada, `entender`, validador de salida o un fallo técnico.
MotivoRechazo = Literal["entrada", "entender", "validacion", "error"]


class Comprension(ModeloDominio):
    """Salida estructurada de `entender` (la rellena el LLM por llamada a función)."""

    ambito: Ambito
    manipulacion: bool  # intento de cambiar el papel del asistente o sacar sus instrucciones
    pregunta_reescrita: str  # autocontenida: "¿y el siguiente?" ya resuelto con los turnos previos
    codigos_tren: list[str] = Field(default_factory=list)
    estaciones: list[str] = Field(default_factory=list)
    operador: OperadorRag | None = None  # → Filtros.operador de buscar()


class ResultadoHerramienta(ModeloDominio):
    """Lo que devuelve una herramienta, ya compacto (A5). Datos de la API o fragmentos del RAG, o un error."""

    herramienta: str
    datos: list[dict[str, Any]] = Field(default_factory=list)  # ≤ ~10 elementos
    total: int = 0  # cuántos había en total (para el "y N más")
    error: str | None = None  # la herramienta falló (API caída, argumentos inválidos…): no se puede citar
    fuente: str | None = None  # de dónde sale el dato (radar, trenalia, renfe, adif…)
    hora: datetime | None = None  # de cuándo es el dato
    # Cómo leer `datos` (p. ej. que van ordenados). Redactar no ve la descripción de la herramienta, solo esto.
    nota: str | None = None
    fragmentos: list[FragmentoEncontrado] = Field(default_factory=list)  # solo buscar_procedimientos
    rag_rechazado: bool = False  # buscar() no encontró nada fiable


class CitaRespuesta(ModeloDominio):
    """Cita de un fragmento del RAG tal como sale en la respuesta. La URL la pone el código (A7)."""

    marca: str  # "F1"
    doc: str
    titulo_doc: str
    seccion: str
    url_origen: str
    vigente: bool


class FuenteDato(ModeloDominio):
    """De dónde sale un dato de la API citado en la respuesta."""

    marca: str  # "D1"
    herramienta: str
    fuente: str | None = None
    hora: datetime | None = None


class RespuestaAgente(ModeloDominio):
    """Lo que devuelve una consulta (cuerpo de `POST /consulta`, Tarea 8)."""

    conversacion_id: str
    respuesta: str
    citas: list[CitaRespuesta] = Field(default_factory=list)
    fuentes: list[FuenteDato] = Field(default_factory=list)
    herramientas_usadas: list[str] = Field(default_factory=list)
    rechazada: bool = False
    motivo: MotivoRechazo | None = None
    proveedor: str
    modelo: str
    latencia_ms: int
    tokens_entrada: int = 0
    tokens_salida: int = 0


class TurnoGuardado(ModeloDominio):
    """Un turno de una conversación guardada (GET /conversaciones/{id}, Tarea 8): para repintar el chat."""

    pregunta: str
    respuesta: RespuestaAgente

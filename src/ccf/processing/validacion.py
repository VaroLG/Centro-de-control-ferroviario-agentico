"""Validación ELEMENTO A ELEMENTO de las respuestas de las APIs.

El problema
-----------
Si validamos una respuesta entera de golpe (`FlotaRadar.model_validate(datos)`) y UN tren de 279
llega mal formado, Pydantic rechaza la respuesta completa y perdemos los 278 buenos.

La solución
-----------
1. Se valida el "sobre" (count, updatedAt...) por separado. Si el sobre está mal, sí se rechaza
   todo: sin `updatedAt` no sabemos de cuándo es el dato.
2. Se valida cada elemento por su cuenta. El que falla se DESCARTA, se anota el motivo y el código
   de tren (si se puede leer) y se registra un aviso. Los demás siguen adelante.

El tren descartado NO se trata como "desaparecido": su fila conserva el último dato bueno, se marca
`dato_incompleto` y se recupera solo en el siguiente sondeo si vuelve a llegar bien.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Generic, TypeVar, get_args

from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)

M = TypeVar("M", bound=BaseModel)  # un modelo de respuesta (FlotaRadar, FeedTripUpdates...)
E = TypeVar("E")  # tipo de entrada (p. ej. TrenRadar)
S = TypeVar("S")  # tipo de salida (p. ej. Tren)


@dataclass(frozen=True)
class Descartado:
    """Un elemento que no se pudo usar y por qué."""

    codigo_tren: str | None  # None si ni siquiera se pudo leer el código
    motivo: str


@dataclass
class Resultado(Generic[S]):
    """Lo que sale de procesar una lista: los elementos buenos y los descartados."""

    validos: list[S] = field(default_factory=list)
    descartados: list[Descartado] = field(default_factory=list)


def resumir_error(error: Exception, max_errores: int = 3) -> str:
    """Convierte un ValidationError en una línea legible: 'latitude: Input should be a valid number'."""
    if isinstance(error, ValidationError):
        partes = [
            f"{'.'.join(str(p) for p in e['loc']) or 'modelo'}: {e['msg']}"
            for e in error.errors()[:max_errores]
        ]
        return "; ".join(partes)
    return str(error)


def _avisar(descartados: list[Descartado], origen: str) -> None:
    """Un aviso por elemento descartado, con campos estructurados en `extra`.

    `extra` añade claves al registro de log: hoy salen como texto, pero cuando configuremos el
    logging estructurado (JSON) cada clave será un campo filtrable (evento, codigo_tren...).
    """
    for d in descartados:
        log.warning(
            "elemento descartado en %s: %s",
            origen,
            d.motivo,
            extra={"evento": "elemento_descartado", "origen": origen, "codigo_tren": d.codigo_tren},
        )


def validar_respuesta(
    datos: dict,
    modelo: type[M],
    clave_lista: str,
    clave_codigo: str | None = "trainCode",
) -> tuple[M, list[Descartado]]:
    """Valida una respuesta descartando solo los elementos mal formados.

    Parámetros
    - datos: el JSON ya leído (dict).
    - modelo: modelo de la respuesta completa, p. ej. `FlotaRadar`.
    - clave_lista: nombre de la lista en el JSON, p. ej. "trains".
    - clave_codigo: clave del JSON con el código de tren, para identificar al descartado.

    Devuelve (respuesta con solo los elementos válidos, lista de descartados).
    Lanza ValidationError si el sobre está mal (respuesta inutilizable).
    """
    # 1) El sobre: validamos la respuesta con la lista vacía.
    sobre = modelo.model_validate({**datos, clave_lista: []})

    # 2) ¿De qué tipo es cada elemento? Se lee de la anotación del campo: list[TrenRadar] -> TrenRadar.
    tipo_elemento = get_args(modelo.model_fields[clave_lista].annotation)[0]

    validos: list = []
    descartados: list[Descartado] = []
    for bruto in datos.get(clave_lista) or []:
        try:
            validos.append(tipo_elemento.model_validate(bruto))
        except ValidationError as error:
            codigo = bruto.get(clave_codigo) if isinstance(bruto, dict) and clave_codigo else None
            descartados.append(Descartado(str(codigo) if codigo is not None else None, resumir_error(error)))

    _avisar(descartados, modelo.__name__)
    # model_copy(update=...) crea una copia con la lista sustituida (el modelo es inmutable).
    return sobre.model_copy(update={clave_lista: validos}), descartados


def normalizar_cada(
    elementos: Iterable[E],
    funcion: Callable[[E], S],
    codigo: Callable[[E], str | None],
    origen: str,
) -> Resultado[S]:
    """Aplica `funcion` a cada elemento; si falla para uno, se descarta ese y se sigue con el resto.

    Cubre los fallos de la TRADUCCIÓN (no de la lectura): p. ej. un tipo de tren desconocido o una
    coordenada fuera de rango que el modelo de dominio rechaza.
    """
    resultado: Resultado[S] = Resultado()
    for e in elementos:
        try:
            resultado.validos.append(funcion(e))
        except (ValidationError, ValueError) as error:  # ValidationError hereda de ValueError
            resultado.descartados.append(Descartado(codigo(e), resumir_error(error)))
    _avisar(resultado.descartados, origen)
    return resultado

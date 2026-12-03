"""GET /health: ¿está viva la API, responde la base y llegan datos del sondeo?"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from ccf.api.dependencias import Ahora, Conexion
from ccf.api.esquemas import Salud
from ccf.storage.repositorio import ultima_actualizacion

router = APIRouter(tags=["salud"])

# El sondeo escribe cada 10 s (ADR 0005) y espera como mucho 60 s tras un 429: más de 2 min sin un
# solo dato bueno de ninguna fuente significa que `ccf-sondeo` está parado o que todas las fuentes fallan.
MAX_ANTIGUEDAD_S = 120


@router.get(
    "/health",
    response_model=Salud,
    summary="Estado de la API, de la base y de la llegada de datos",
    responses={503: {"model": Salud, "description": "La base de datos no responde"}},
)
def salud(con: Conexion, instante: Ahora) -> Salud | JSONResponse:
    """Devuelve 200 mientras la API y la base respondan, aunque los datos sean antiguos: así un
    orquestador (Docker, fase 9) no reinicia la API por un problema que está en el sondeo. Lo que pasa
    con los datos se lee en `estado`. Solo si la base falla se responde 503."""
    try:
        ultima = ultima_actualizacion(con)
    except SQLAlchemyError:
        # Se devuelve la respuesta a mano para poder cambiar el código HTTP manteniendo el mismo esquema.
        return JSONResponse(status_code=503, content=Salud(estado="error").model_dump(mode="json"))
    if ultima is None:
        return Salud(estado="sin_datos")
    antiguedad = (instante - ultima).total_seconds()
    estado = "ok" if antiguedad <= MAX_ANTIGUEDAD_S else "datos_antiguos"
    return Salud(estado=estado, ultima_actualizacion=ultima, antiguedad_s=round(antiguedad, 1))

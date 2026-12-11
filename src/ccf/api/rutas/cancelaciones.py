"""GET /cancelaciones: trenes que Renfe Data publica como cancelados (scheduleRelationship = CANCELED).

Tanda amplia del agente (2026-12-11): la tabla tenía ~400 cancelaciones y nadie podía leerlas; a "¿está cancelado
el 622?" se respondía "no" solo porque circulaba. Ojo al leerlas: en LD la fecha del trip_id de Renfe NO es la del
tren (notebooks/02 §6b), así que una cancelación vigente de un tren que circula puede ser de otro día o parcial.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from ccf.api.dependencias import Conexion
from ccf.api.esquemas import CancelacionSalida
from ccf.storage import repositorio

router = APIRouter(prefix="/cancelaciones", tags=["cancelaciones"])


@router.get("", response_model=list[CancelacionSalida], summary="Cancelaciones publicadas por Renfe")
def listar_cancelaciones(
    con: Conexion,
    codigo: Annotated[
        str | None, Query(description="Código del tren, p. ej. '00622' o '622' (se rellenan los ceros)")
    ] = None,
    vigentes: Annotated[bool, Query(description="true (por defecto) = solo las que siguen en el feed de Renfe")] = True,
) -> list[CancelacionSalida]:
    return [
        CancelacionSalida.model_validate(c)
        for c in repositorio.buscar_cancelaciones(con, codigo=codigo, solo_vigentes=vigentes)
    ]

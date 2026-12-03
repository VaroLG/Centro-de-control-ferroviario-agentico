"""GET /estaciones: catálogo de estaciones (cambia poco; se refresca una vez al día)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from ccf.api.dependencias import Conexion
from ccf.api.esquemas import EstacionSalida
from ccf.storage import repositorio

router = APIRouter(prefix="/estaciones", tags=["estaciones"])


@router.get("", response_model=list[EstacionSalida], summary="Catálogo de estaciones")
def listar_estaciones(
    con: Conexion,
    cercanias: Annotated[
        bool | None, Query(description="true = solo estaciones con Cercanías; false = sin Cercanías")
    ] = None,
    q: Annotated[
        str | None, Query(min_length=2, description="Busca en nombre y ciudad, sin distinguir tildes ni mayúsculas")
    ] = None,
) -> list[EstacionSalida]:
    return [EstacionSalida.model_validate(e) for e in repositorio.leer_estaciones(con, cercanias=cercanias, q=q)]

"""GET /incidencias: avisos e incidencias de Trenalia (ADIF, Renfe...)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from ccf.api.dependencias import Conexion
from ccf.api.esquemas import IncidenciaSalida
from ccf.processing.modelos import Segmento
from ccf.storage import repositorio
from ccf.storage.repositorio import EstadoFiltro

router = APIRouter(prefix="/incidencias", tags=["incidencias"])


@router.get("", response_model=list[IncidenciaSalida], summary="Incidencias y avisos")
def listar_incidencias(
    con: Conexion,
    estado: Annotated[EstadoFiltro, Query(description="activas (por defecto), cerradas o todas")] = "activas",
    segmento: Segmento | None = None,
    nucleo: str | None = None,
) -> list[IncidenciaSalida]:
    incidencias = repositorio.leer_incidencias(con, estado=estado, segmento=segmento, nucleo=nucleo)
    return [IncidenciaSalida.model_validate(i) for i in incidencias]

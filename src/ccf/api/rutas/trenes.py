"""GET /trenes y GET /trenes/{id}: estado actual de la red."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from ccf.api.dependencias import Conexion
from ccf.api.esquemas import ObservacionSalida, TrenDetalle, TrenSalida
from ccf.processing.modelos import Segmento
from ccf.storage import repositorio

router = APIRouter(prefix="/trenes", tags=["trenes"])


@router.get("", response_model=list[TrenSalida], summary="Trenes en circulación")
def listar_trenes(
    con: Conexion,
    # Query(...): parámetro de la URL (?segmento=ld). La descripción sale en /docs.
    segmento: Annotated[Segmento | None, Query(description="ld o cercanias (ADR 0004: una pestaña cada uno)")] = None,
    nucleo: Annotated[str | None, Query(description="Núcleo de Cercanías, p. ej. '10' (Madrid)")] = None,
    retraso_min: Annotated[
        int | None, Query(description="Solo trenes con AL MENOS este retraso (filtro de vista; no crea alertas)")
    ] = None,
) -> list[TrenSalida]:
    trenes = repositorio.buscar_trenes(con, segmento=segmento, nucleo=nucleo, retraso_min=retraso_min)
    return [TrenSalida.model_validate(t) for t in trenes]


@router.get(
    "/{tren_id}",
    response_model=TrenDetalle,
    summary="Un tren, con lo que dice cada fuente",
    responses={404: {"description": "El tren no está en circulación"}},
)
def detalle_tren(tren_id: str, con: Conexion) -> TrenDetalle:
    tren = repositorio.leer_tren(con, tren_id)
    if tren is None:
        # HTTPException corta la ruta y FastAPI responde {"detail": "..."} con ese código.
        raise HTTPException(status_code=404, detail=f"No hay ningún tren en circulación con id {tren_id!r}")
    observaciones = [ObservacionSalida.model_validate(o) for o in repositorio.leer_observaciones(con, tren_id)]
    # model_dump() del esquema de salida + la lista de observaciones = el detalle.
    return TrenDetalle(**TrenSalida.model_validate(tren).model_dump(), observaciones=observaciones)

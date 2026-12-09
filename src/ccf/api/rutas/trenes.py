"""GET /trenes, GET /trenes/{id} y GET /trenes/{id}/eventos: estado actual de la red e historial de un tren."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime

from ccf.api.dependencias import Conexion
from ccf.api.esquemas import EventoRetrasoSalida, ObservacionSalida, TrenDetalle, TrenSalida
from ccf.processing.modelos import CodigoEstacion, Segmento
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
    codigo: Annotated[
        str | None, Query(description="Código del tren, p. ej. '00622' o '622' (se rellenan los ceros); todas sus fechas")
    ] = None,
    # CodigoEstacion: el mismo normalizador que el dominio ("4040" → "04040"); letras o > 5 dígitos → 422.
    estacion: Annotated[
        CodigoEstacion | None, Query(description="Código (5 dígitos) de la PRÓXIMA estación del tren")
    ] = None,
    ultima_estacion: Annotated[
        CodigoEstacion | None,
        Query(description="Código (5 dígitos) de la ÚLTIMA estación por la que pasó: los que acaban de salir de ella"),
    ] = None,
) -> list[TrenSalida]:
    trenes = repositorio.buscar_trenes(
        con, segmento=segmento, nucleo=nucleo, retraso_min=retraso_min, codigo=codigo, estacion=estacion,
        ultima_estacion=ultima_estacion,
    )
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


@router.get(
    "/{tren_id}/eventos",
    response_model=list[EventoRetrasoSalida],
    summary="Historial de un tren: aparece, cambios de retraso, desaparece",
    responses={404: {"description": "Ni eventos ni tren en circulación con ese id"}},
)
def eventos_tren(
    tren_id: str,
    con: Conexion,
    # AwareDatetime, como en /alertas: una hora sin zona sería ambigua → 422.
    desde: Annotated[AwareDatetime | None, Query(description="Solo eventos desde esta hora (incluida)")] = None,
) -> list[EventoRetrasoSalida]:
    eventos = repositorio.leer_eventos(con, tren_id, desde)
    # 404 solo si el tren es desconocido. "Nada desde esa hora" o "en circulación sin eventos aún" es [].
    # La comprobación extra solo se hace con la lista vacía, que es el caso raro.
    if not eventos and repositorio.leer_tren(con, tren_id) is None and (
        desde is None or not repositorio.leer_eventos(con, tren_id)
    ):
        raise HTTPException(status_code=404, detail=f"No hay eventos ni tren en circulación con id {tren_id!r}")
    return [EventoRetrasoSalida.model_validate(e) for e in eventos]

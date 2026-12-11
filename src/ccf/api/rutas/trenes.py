"""GET /trenes, GET /trenes/{id}, /trenes/{id}/recorrido y /trenes/{id}/eventos: estado de la red e historial."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime

from ccf.api.dependencias import Conexion
from ccf.api.esquemas import EventoRetrasoSalida, ObservacionSalida, ParadaRecorridoSalida, TrenDetalle, TrenSalida
from ccf.processing.modelos import CodigoEstacion, Segmento
from ccf.processing.recorrido import marcar_recorrido
from ccf.storage import repositorio

router = APIRouter(prefix="/trenes", tags=["trenes"])


@router.get("", response_model=list[TrenSalida], summary="Trenes en circulación")
def listar_trenes(
    con: Conexion,
    # Query(...): parámetro de la URL (?segmento=ld). La descripción sale en /docs.
    segmento: Annotated[Segmento | None, Query(description="ld o cercanias (ADR 0004: una pestaña cada uno)")] = None,
    nucleo: Annotated[str | None, Query(description="Núcleo de Cercanías por su nombre, p. ej. 'Madrid' o 'Murcia/Alicante'")] = None,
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
) -> list[TrenSalida]:
    trenes = repositorio.buscar_trenes(
        con, segmento=segmento, nucleo=nucleo, retraso_min=retraso_min, codigo=codigo, estacion=estacion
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
    "/{tren_id}/recorrido",
    response_model=list[ParadaRecorridoSalida],
    summary="Recorrido de un tren LD: por qué paradas ha pasado ya y a qué hora aproximada",
    responses={404: {"description": "El tren no está en circulación"}},
)
def recorrido_tren(tren_id: str, con: Conexion) -> list[ParadaRecorridoSalida]:
    tren = repositorio.leer_tren(con, tren_id)
    if tren is None:
        raise HTTPException(status_code=404, detail=f"No hay ningún tren en circulación con id {tren_id!r}")
    # [] si no tiene recorrido (Cercanías, LD solo de Trenalia): no es un error, es que no se sabe.
    return [
        ParadaRecorridoSalida(**m.parada.model_dump(exclude={"tren_id"}), pasada=m.pasada, hora_aprox=m.hora_aprox)
        for m in marcar_recorrido(tren, repositorio.leer_recorrido(con, tren_id))
    ]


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

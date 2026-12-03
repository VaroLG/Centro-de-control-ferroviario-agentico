"""GET /alertas y GET /alertas/{id}: alertas activas e histórico (ADR 0008, decisiones 2-A y 4-B)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime

from ccf.api.dependencias import Conexion
from ccf.api.esquemas import AlertaSalida, Pagina, TipoAlerta
from ccf.detection.modelos import Severidad
from ccf.processing.modelos import Segmento
from ccf.storage import repositorio
from ccf.storage.repositorio import EstadoFiltro

router = APIRouter(prefix="/alertas", tags=["alertas"])

LIMIT_POR_DEFECTO = 50
LIMIT_MAXIMO = 500  # tope por petición: nadie puede pedir el histórico entero de golpe


@router.get("", response_model=Pagina[AlertaSalida], summary="Alertas activas o histórico, paginadas")
def listar_alertas(
    con: Conexion,
    estado: Annotated[EstadoFiltro, Query(description="activas (por defecto), cerradas o todas")] = "activas",
    segmento: Segmento | None = None,
    nucleo: str | None = None,
    tipo: TipoAlerta | None = None,
    severidad_min: Annotated[
        Severidad | None, Query(description="Severidad actual mínima: 'aviso' oculta las info (plan_fases §5)")
    ] = None,
    # AwareDatetime: exige zona horaria ("2026-12-03T12:00:00Z" o "+01:00"). Una hora sin zona sería
    # ambigua (¿Madrid o UTC?) y la base la rechazaría; así el cliente recibe un 422 claro.
    desde: Annotated[
        AwareDatetime | None, Query(description="Alertas activas en algún momento desde esta hora")
    ] = None,
    hasta: Annotated[
        AwareDatetime | None, Query(description="... y hasta esta hora (se solapan con el intervalo)")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=LIMIT_MAXIMO)] = LIMIT_POR_DEFECTO,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Pagina[AlertaSalida]:
    if desde is not None and hasta is not None and desde > hasta:
        raise HTTPException(status_code=422, detail="'desde' no puede ser posterior a 'hasta'")
    total, alertas = repositorio.buscar_alertas(
        con,
        estado=estado,
        segmento=segmento,
        nucleo=nucleo,
        tipo=tipo,
        severidad_min=severidad_min,
        desde=desde,
        hasta=hasta,
        limit=limit,
        offset=offset,
    )
    return Pagina[AlertaSalida](
        total=total, limit=limit, offset=offset, items=[AlertaSalida.model_validate(a) for a in alertas]
    )


# `{alerta_id:path}`: el id lleva la clave de la evidencia, que puede contener casi cualquier carácter
# (nombres de núcleo, ids de incidencia de Trenalia). Con `:path` la ruta acepta también "/" dentro del id.
@router.get(
    "/{alerta_id:path}",
    response_model=AlertaSalida,
    summary="Una alerta con su evidencia",
    responses={404: {"description": "No existe ninguna alerta con ese id"}},
)
def detalle_alerta(alerta_id: str, con: Conexion) -> AlertaSalida:
    alerta = repositorio.leer_alerta(con, alerta_id)
    if alerta is None:
        raise HTTPException(status_code=404, detail=f"No existe ninguna alerta con id {alerta_id!r}")
    return AlertaSalida.model_validate(alerta)

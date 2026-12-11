"""GET /estaciones (catálogo; cambia poco, se refresca una vez al día) y /estaciones/{codigo}/pasados."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from ccf.api import alias_estaciones
from ccf.api.dependencias import Conexion
from ccf.api.esquemas import EstacionSalida, PasoSalida, TrenSalida
from ccf.processing.modelos import CodigoEstacion
from ccf.processing.recorrido import paso_por
from ccf.storage import repositorio

router = APIRouter(prefix="/estaciones", tags=["estaciones"])


@router.get("", response_model=list[EstacionSalida], summary="Catálogo de estaciones")
def listar_estaciones(
    con: Conexion,
    cercanias: Annotated[
        bool | None, Query(description="true = solo estaciones con Cercanías; false = sin Cercanías")
    ] = None,
    q: Annotated[
        str | None,
        Query(min_length=2, description="Busca en nombre y ciudad, sin distinguir tildes ni mayúsculas; admite alias "
              "('Gerona', 'Puerta de Atocha'; data/estaciones_alias.json) y ordena por importancia"),
    ] = None,
) -> list[EstacionSalida]:
    alias = alias_estaciones.codigos(q) if q else None
    estaciones = repositorio.leer_estaciones(con, cercanias=cercanias, q=None if alias else q)
    if alias:
        estaciones = [e for e in estaciones if e.codigo in alias]
    if q:  # con búsqueda, las principales primero: en "Madrid" (18) quedaban fuera Atocha y Chamartín (2026-12-11)
        estaciones.sort(key=lambda e: (e.nivel_servicio is None, e.nivel_servicio or 0, e.nombre))
    return [
        EstacionSalida.model_validate(e).model_copy(update={"complejo": alias_estaciones.complejo(e.codigo)})
        for e in estaciones
    ]


@router.get(
    "/{codigo}/pasados",
    response_model=list[PasoSalida],
    summary="Trenes en circulación que ya pasaron por la estación, del más reciente al más antiguo",
)
def trenes_pasados(codigo: CodigoEstacion, con: Conexion) -> list[PasoSalida]:
    # CodigoEstacion también en la ruta: "4040" → "04040"; letras o > 5 dígitos → 422.
    pasos = []
    for tren, recorrido in repositorio.trenes_que_pasaron_por(con, codigo):
        ya_paso, hora = paso_por(tren, recorrido, codigo)
        if ya_paso:
            pasos.append(PasoSalida(tren=TrenSalida.model_validate(tren), hora_paso=hora))
    # Más reciente primero; los que no tienen hora (sin recorrido), al final.
    pasos.sort(key=lambda p: (p.hora_paso is not None, p.hora_paso or 0), reverse=True)
    return pasos

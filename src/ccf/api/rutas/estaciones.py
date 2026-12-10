"""GET /estaciones (catálogo; cambia poco, se refresca una vez al día) y /estaciones/{codigo}/pasados."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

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
        str | None, Query(min_length=2, description="Busca en nombre y ciudad, sin distinguir tildes ni mayúsculas")
    ] = None,
) -> list[EstacionSalida]:
    return [EstacionSalida.model_validate(e) for e in repositorio.leer_estaciones(con, cercanias=cercanias, q=q)]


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

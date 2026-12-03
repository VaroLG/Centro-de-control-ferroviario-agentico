"""GET /umbrales y PUT /umbrales/{segmento}: umbrales de aviso y grave de las alertas de retraso.

El detector (`ccf-sondeo`) los vuelve a leer en cada vuelta (≤ 10 s): un cambio hecho aquí se aplica
en la siguiente vuelta sin reiniciar nada. Las alertas ya abiertas guardan en su evidencia los umbrales
con que se evaluaron, así que siguen explicando por qué saltaron.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from ccf.api.dependencias import Ahora, Conexion, exigir_clave
from ccf.api.esquemas import UmbralesEntrada, UmbralesSalida
from ccf.detection.modelos import UmbralesAlerta
from ccf.processing.modelos import Segmento
from ccf.storage import repositorio

router = APIRouter(prefix="/umbrales", tags=["umbrales"])


@router.get("", response_model=list[UmbralesSalida], summary="Umbrales vigentes de cada segmento")
def leer_umbrales(con: Conexion) -> list[UmbralesSalida]:
    umbrales = repositorio.leer_umbrales(con)  # los guardados + los de por defecto para los que falten
    return [UmbralesSalida.model_validate(umbrales[s]) for s in sorted(umbrales)]


@router.put(
    "/{segmento}",
    response_model=UmbralesSalida,
    summary="Cambiar los umbrales de un segmento (requiere X-API-Key)",
    # `dependencies=[...]`: se ejecuta antes de la ruta pero su resultado no se usa. Si la clave falla,
    # lanza 401/503 y la ruta ni se llega a ejecutar.
    dependencies=[Depends(exigir_clave)],
    responses={
        401: {"description": "Falta la cabecera X-API-Key o no es válida"},
        503: {"description": "El servidor no tiene CCF_API_KEY: escritura deshabilitada"},
    },
)
def cambiar_umbrales(
    segmento: Segmento,
    cuerpo: UmbralesEntrada,  # un modelo Pydantic como argumento = el cuerpo JSON de la petición
    con: Conexion,
    instante: Ahora,
) -> UmbralesSalida:
    # Se pasa por el modelo de DOMINIO antes de guardar: valida las mismas reglas que usa el detector.
    umbrales = UmbralesAlerta(
        segmento=segmento, aviso_min=cuerpo.aviso_min, grave_min=cuerpo.grave_min, actualizado=instante
    )
    # Transacción explícita: el COMMIT ocurre al salir del `with`, ANTES de responder. Así, cuando el
    # cliente recibe el 200, el cambio ya está guardado y la siguiente vuelta del sondeo lo verá.
    with con.begin():
        repositorio.guardar_umbrales(con, umbrales)
    return UmbralesSalida.model_validate(umbrales)

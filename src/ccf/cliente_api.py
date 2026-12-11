"""Cliente tipado de la API (fase 5, D22): lo usan el panel de Streamlit y, en la fase 7, los agentes.

¿Por qué un cliente y no `httpx.get(...)` suelto por la UI?
- Un único sitio sabe las URLs, los parámetros y los errores: si la API cambia, se toca aquí.
- Devuelve MODELOS (los esquemas de `ccf.api.esquemas`), no diccionarios: la UI trabaja con
  `tren.retraso_min` y el editor avisa de erratas; el contrato se valida al recibir cada respuesta.
- Traduce los fallos de red y los códigos HTTP a dos excepciones propias, fáciles de capturar y de
  mostrar al operador (`APINoDisponible` = no hay servidor; `ErrorAPI` = el servidor dijo que no).

Solo se habla con la API; nunca con la base ni con las fuentes (ADR 0004).
La clave de escritura se recibe como argumento en cada llamada: aquí no se guarda ni se escribe
en ningún mensaje de error (D20).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from functools import cache
from typing import Any, get_args
from urllib.parse import quote

import httpx

from ccf.api.esquemas import (
    AlertaSalida,
    CancelacionSalida,
    ConsultaSalida,
    ConversacionSalida,
    EstacionSalida,
    EventoRetrasoSalida,
    IncidenciaSalida,
    Pagina,
    ParadaRecorridoSalida,
    PasoSalida,
    Salud,
    TipoAlerta,
    TrenDetalle,
    TrenSalida,
    UmbralesSalida,
)
from ccf.config import api_url
from ccf.detection.modelos import Evidencia, Severidad
from ccf.processing.modelos import Segmento

# El agente puede tardar hasta 180 s por consulta (A11, agentes/servicio.py). Con el timeout general (5 s) la UI
# cortaría antes de que llegue la respuesta; por eso SOLO `consultar` espera más, y un poco por encima de esos 180 s.
TIMEOUT_CONSULTA_S = 190.0


class APINoDisponible(Exception):
    """No se pudo hablar con la API: conexión rechazada, servidor caído o tiempo agotado."""

    def __init__(self, url: str) -> None:
        super().__init__(f"No se pudo conectar con la API en {url}")
        self.url = url


class ErrorAPI(Exception):
    """La API respondió con un código >= 400. `detalle` es el campo `detail` del JSON de FastAPI."""

    def __init__(self, codigo: int, detalle: str) -> None:
        super().__init__(f"La API respondió {codigo}: {detalle}")
        self.codigo = codigo
        self.detalle = detalle


class RespuestaInesperada(ErrorAPI):
    """La API respondió 2xx, pero el cuerpo no es lo que el contrato promete (no es JSON, falta un campo...).

    Es un `ErrorAPI` a propósito: las vistas ya capturan `ErrorAPI` y muestran un aviso, así que un cuerpo
    raro no tumba la página. `detalle` NO copia el cuerpo recibido: puede ser un HTML largo de un proxy.
    """


@cache
def _clases_de_evidencia() -> dict[str, type]:
    """Mapa `tipo` -> clase de evidencia, sacado de la unión `Evidencia` (se construye una sola vez).

    `Evidencia` es `Annotated[A | B | ..., Field(discriminator="tipo")]`: el primer `get_args` quita el
    Annotated y deja la unión; el segundo, las clases. Si se añade un tipo de alerta al dominio,
    entra aquí solo, sin tocar el cliente.
    """
    clases = get_args(get_args(Evidencia)[0])
    return {clase.model_fields["tipo"].default: clase for clase in clases}


def _validar_alerta(datos: dict[str, Any]) -> AlertaSalida:
    """JSON de la API -> `AlertaSalida`, resolviendo el problema de los campos calculados (D22).

    La API publica la evidencia COMPLETA, con campos calculados (p. ej. `distancia_km` en un salto de
    posición). Pero los modelos de dominio son `extra="forbid"`: al validar ese JSON rechazan
    esos campos como "extra". Solución: quitarlos antes; al construir el modelo se vuelven a calcular
    a partir de los hechos (coordenadas y horas), así que nunca contradicen a los datos.
    """
    evidencia = dict(datos["evidencia"])  # copia: no se modifica el JSON recibido
    clase = _clases_de_evidencia()[evidencia["tipo"]]
    for calculado in clase.model_computed_fields:
        evidencia.pop(calculado, None)
    return AlertaSalida.model_validate({**datos, "evidencia": evidencia})


@contextmanager
def _interpretando(respuesta: httpx.Response) -> Iterator[None]:
    """Envuelve el parseo del cuerpo de una respuesta 2xx: lo que falle se traduce a `RespuestaInesperada`.

    Sin esto, un proxy que devuelve "<html>" con 200 (`ValueError` de `.json()`), un esquema que ya no
    cuadra (`ValidationError` de pydantic, que ES un `ValueError`) o un `tipo` de evidencia que este cliente
    no conoce (`KeyError`) escaparían como excepciones sueltas y tumbarían la página de Streamlit, que solo
    captura `APINoDisponible` y `ErrorAPI`. Se hace en UN sitio para no repetir el try/except en cada método.
    El detalle no incluye el cuerpo ni el mensaje original (pueden traer datos); la causa queda encadenada.
    """
    try:
        yield
    except (ValueError, KeyError, TypeError) as error:
        detalle = "la respuesta de la API no tiene el formato esperado"
        raise RespuestaInesperada(respuesta.status_code, detalle) from error


class ClienteAPI:
    """Cliente HTTP de la API del centro de control.

    `url_base=None` usa `CCF_API_URL` (por defecto http://127.0.0.1:8000). Si se pasa `http`, se usa
    tal cual en lugar de crear uno: los tests le dan el `TestClient` de FastAPI y así el cliente se
    prueba contra la API real, en memoria, sin abrir ningún puerto.
    """

    def __init__(self, url_base: str | None = None, *, http: httpx.Client | None = None, timeout: float = 5.0) -> None:
        self.url = (url_base or api_url()).rstrip("/")
        # Sin `http` se crea uno propio con la URL base; con `http`, él ya sabe a dónde apunta.
        self._http = http if http is not None else httpx.Client(base_url=self.url, timeout=timeout)

    # ---------------------------------------------------------------------------------
    # Núcleo: una única función hace la petición y traduce los errores
    # ---------------------------------------------------------------------------------

    def _pedir(
        self,
        metodo: str,
        ruta: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        cabeceras: dict[str, str] | None = None,
        aceptar: tuple[int, ...] = (),
        timeout: float | None = None,
    ) -> httpx.Response:
        """Hace la petición. Los códigos de `aceptar` se devuelven tal cual; el resto de >= 400 es `ErrorAPI`.

        `timeout` cambia el tiempo de espera solo para esta petición; sin él se usa el del cliente. Por eso solo se
        pasa a httpx cuando se da: allí `timeout=None` significa "esperar para siempre". (Y no se usa el centinela
        `httpx.USE_CLIENT_DEFAULT`: el TestClient de Starlette trae su propia copia de httpx y no lo reconoce.)
        """
        por_peticion = {} if timeout is None else {"timeout": timeout}
        # Los parámetros None no se envían: la API aplica sus valores por defecto.
        # Las horas van en ISO 8601 ("2026-12-03T12:00:00+00:00"): str() pondría un espacio en vez de la "T".
        params = {k: v.isoformat() if isinstance(v, datetime) else v for k, v in (params or {}).items() if v is not None}
        try:
            respuesta = self._http.request(
                metodo, ruta, params=params, json=json, headers={"User-Agent": "ccf-ui", **(cabeceras or {})},
                **por_peticion,
            )
        except httpx.TransportError as error:  # ConnectError, tiempo agotado, red caída...
            raise APINoDisponible(self.url) from error
        if respuesta.status_code >= 400 and respuesta.status_code not in aceptar:
            raise ErrorAPI(respuesta.status_code, _detalle(respuesta))
        return respuesta

    # ---------------------------------------------------------------------------------
    # Endpoints
    # ---------------------------------------------------------------------------------

    def salud(self) -> Salud:
        # El 503 de /health NO es un fallo del cliente: trae un `Salud(estado="error")` que la UI muestra.
        respuesta = self._pedir("GET", "/health", aceptar=(503,))
        with _interpretando(respuesta):
            return Salud.model_validate(respuesta.json())

    def trenes(
        self,
        segmento: Segmento | None = None,
        nucleo: str | None = None,
        retraso_min: int | None = None,
        codigo: str | None = None,
        estacion: str | None = None,
    ) -> list[TrenSalida]:
        """`estacion`: trenes cuya PRÓXIMA parada es esa (los que ya pasaron por ella: `pasados`)."""
        params = {
            "segmento": segmento, "nucleo": nucleo, "retraso_min": retraso_min, "codigo": codigo, "estacion": estacion,
        }
        respuesta = self._pedir("GET", "/trenes", params=params)
        with _interpretando(respuesta):
            return [TrenSalida.model_validate(t) for t in respuesta.json()]

    def tren(self, tren_id: str) -> TrenDetalle | None:
        # quote(safe=""): codifica también "/" y espacios, para que el id sea UN solo segmento de la ruta.
        respuesta = self._pedir("GET", f"/trenes/{quote(tren_id, safe='')}", aceptar=(404,))
        if respuesta.status_code == 404:
            return None
        with _interpretando(respuesta):
            return TrenDetalle.model_validate(respuesta.json())

    def recorrido(self, tren_id: str) -> list[ParadaRecorridoSalida] | None:
        """Recorrido marcado (pasada, hora aproximada); [] si el tren no tiene recorrido, None si no circula (404)."""
        respuesta = self._pedir("GET", f"/trenes/{quote(tren_id, safe='')}/recorrido", aceptar=(404,))
        if respuesta.status_code == 404:
            return None
        with _interpretando(respuesta):
            return [ParadaRecorridoSalida.model_validate(p) for p in respuesta.json()]

    def eventos_tren(self, tren_id: str, desde: datetime | None = None) -> list[EventoRetrasoSalida] | None:
        """Historial de un tren por orden de hora; None si la API no lo conoce (404). `desde` debe llevar zona."""
        ruta = f"/trenes/{quote(tren_id, safe='')}/eventos"  # mismo escape que en `tren()`
        respuesta = self._pedir("GET", ruta, params={"desde": desde}, aceptar=(404,))
        if respuesta.status_code == 404:
            return None
        with _interpretando(respuesta):
            return [EventoRetrasoSalida.model_validate(e) for e in respuesta.json()]

    def estaciones(self, q: str | None = None, cercanias: bool | None = None) -> list[EstacionSalida]:
        """Catálogo de estaciones; `q` busca en nombre y ciudad sin tildes ni mayúsculas (mínimo 2 letras)."""
        respuesta = self._pedir("GET", "/estaciones", params={"q": q, "cercanias": cercanias})
        with _interpretando(respuesta):
            return [EstacionSalida.model_validate(e) for e in respuesta.json()]

    def pasados(self, codigo: str) -> list[PasoSalida]:
        """Trenes en circulación que ya pasaron por la estación, del más reciente al más antiguo."""
        respuesta = self._pedir("GET", f"/estaciones/{quote(codigo, safe='')}/pasados")
        with _interpretando(respuesta):
            return [PasoSalida.model_validate(p) for p in respuesta.json()]

    def cancelaciones(self, codigo: str | None = None, vigentes: bool = True) -> list[CancelacionSalida]:
        """Trenes que Renfe publica como cancelados (por defecto, solo las vigentes)."""
        respuesta = self._pedir("GET", "/cancelaciones", params={"codigo": codigo, "vigentes": vigentes})
        with _interpretando(respuesta):
            return [CancelacionSalida.model_validate(c) for c in respuesta.json()]

    def incidencias(
        self, segmento: Segmento | None = None, nucleo: str | None = None, estado: str = "activas"
    ) -> list[IncidenciaSalida]:
        respuesta = self._pedir(
            "GET", "/incidencias", params={"segmento": segmento, "nucleo": nucleo, "estado": estado}
        )
        with _interpretando(respuesta):
            return [IncidenciaSalida.model_validate(i) for i in respuesta.json()]

    def alertas(
        self,
        estado: str = "activas",
        severidad_min: Severidad | None = None,
        limit: int = 500,
        offset: int = 0,
        segmento: Segmento | None = None,
        nucleo: str | None = None,
        tipo: TipoAlerta | None = None,
        desde: datetime | None = None,
        hasta: datetime | None = None,
    ) -> Pagina[AlertaSalida]:
        params = {
            "estado": estado, "severidad_min": severidad_min, "limit": limit, "offset": offset,
            "segmento": segmento, "nucleo": nucleo, "tipo": tipo, "desde": desde, "hasta": hasta,
        }
        respuesta = self._pedir("GET", "/alertas", params=params)
        with _interpretando(respuesta):
            cuerpo = respuesta.json()
            # Pagina[AlertaSalida] (genérico ya concretado) en vez de validar el sobre entero:
            # cada alerta pasa antes por `_validar_alerta`, que arregla la evidencia.
            return Pagina[AlertaSalida](
                total=cuerpo["total"],
                limit=cuerpo["limit"],
                offset=cuerpo["offset"],
                items=[_validar_alerta(a) for a in cuerpo["items"]],
            )

    def umbrales(self) -> dict[Segmento, UmbralesSalida]:
        respuesta = self._pedir("GET", "/umbrales")
        with _interpretando(respuesta):
            return {u.segmento: u for u in (UmbralesSalida.model_validate(x) for x in respuesta.json())}

    def guardar_umbrales(self, segmento: Segmento, aviso_min: int, grave_min: int, clave: str) -> UmbralesSalida:
        """Cambia los umbrales de un segmento. `clave` viaja SOLO en la cabecera `X-API-Key` (D20)."""
        respuesta = self._pedir(
            "PUT",
            f"/umbrales/{segmento}",
            json={"aviso_min": aviso_min, "grave_min": grave_min},
            cabeceras={"X-API-Key": clave},
        )
        with _interpretando(respuesta):
            return UmbralesSalida.model_validate(respuesta.json())

    def consultar(self, pregunta: str, conversacion_id: str | None = None) -> ConsultaSalida:
        """Pregunta al agente (POST /consulta). Sin `conversacion_id` la API empieza una conversación nueva.

        Un 503 (agente sin configurar) es un `ErrorAPI` más; una pregunta rechazada NO es un error: llega con
        `rechazada=True` y el mensaje fijo en `respuesta`.
        """
        cuerpo = {"pregunta": pregunta, "conversacion_id": conversacion_id}
        respuesta = self._pedir("POST", "/consulta", json=cuerpo, timeout=TIMEOUT_CONSULTA_S)
        with _interpretando(respuesta):
            return ConsultaSalida.model_validate(respuesta.json())

    def conversacion(self, conversacion_id: str) -> ConversacionSalida | None:
        """Turnos guardados de una conversación; None si no existe o la limpieza ya la borró (404)."""
        ruta = f"/conversaciones/{quote(conversacion_id, safe='')}"  # mismo escape que en `tren()`
        respuesta = self._pedir("GET", ruta, aceptar=(404,))
        if respuesta.status_code == 404:
            return None
        with _interpretando(respuesta):
            return ConversacionSalida.model_validate(respuesta.json())


def _detalle(respuesta: httpx.Response) -> str:
    """El `detail` del JSON de FastAPI; si el cuerpo no es JSON (p. ej. un proxy), el texto tal cual."""
    try:
        detalle = respuesta.json()["detail"]
    except (ValueError, KeyError, TypeError):
        return respuesta.text or respuesta.reason_phrase
    # En un 422 `detail` es una lista de errores de validación: se deja como texto legible.
    return detalle if isinstance(detalle, str) else str(detalle)

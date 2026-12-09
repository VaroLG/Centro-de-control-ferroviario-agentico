"""Cliente HTTP común a todas las fuentes: User-Agent, ETag/304, reintento, 429 y validación.

Decisiones (2026-12-02):
- Síncrono y en secuencia (httpx.Client): ~5 peticiones de ~0,3 s caben de sobra en una ronda de 10 s.
- ETag: se guarda en memoria el último cuerpo VALIDADO de cada URL. Con un 304 ("sin cambios") se
  devuelve ese mismo dato marcado `sin_cambios`: para el resto del programa la fuente sigue viva
  (un 304 de Radar no debe hacer "desaparecer" trenes).
- Errores: timeout 5 s; ante timeout, fallo de red o 5xx, UN reintento al cabo de 1 s. Ante 429 no se
  reintenta: se respeta `Retry-After` y no se vuelve a pedir nada a ese host hasta que pase.
  Así una ronda nunca se bloquea mucho más de ~11 s por una fuente.
- Nunca lanza excepciones por culpa de la fuente: devuelve una `Respuesta` con estado "error"
  y el motivo. El bucle decide qué hacer (normalmente: esa fuente "no disponible" en esta ronda).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any, Generic, Literal, Self, TypeVar
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, ValidationError

from ccf.processing.validacion import Descartado, resumir_error, validar_respuesta

log = logging.getLogger(__name__)

M = TypeVar("M", bound=BaseModel)
EstadoRespuesta = Literal["ok", "sin_cambios", "error"]

TIMEOUT_S = 5.0
ESPERA_REINTENTO_S = 1.0
RETRY_AFTER_POR_DEFECTO_S = 30.0  # si un 429 no dice cuánto esperar


@dataclass
class Respuesta(Generic[M]):
    """Resultado de pedir un endpoint. Lleva también lo necesario para `EstadoFuente`."""

    fuente: str  # "radar", "trenalia", "renfe"
    endpoint: str  # "/fleet?type=ld"
    estado: EstadoRespuesta
    datos: M | None = None  # respuesta validada (con un 304, la última buena)
    descartados: list[Descartado] = field(default_factory=list)  # elementos mal formados
    http_status: int | None = None
    latencia_ms: int | None = None
    error: str | None = None
    etag: str | None = None
    version_api: str | None = None  # cabecera X-Radar-Version
    aviso_deprecacion: bool = False  # cabeceras Deprecation / Sunset

    @property
    def ok(self) -> bool:
        """¿Hay dato utilizable? (200 o 304 con dato validado)."""
        return self.estado != "error" and self.datos is not None


@dataclass
class _Guardado:
    """Último resultado bueno de una URL, para contestar un 304 sin volver a validar."""

    etag: str
    datos: Any
    descartados: list[Descartado]


def _segundos_retry_after(valor: str | None) -> float:
    """`Retry-After` puede ser un número de segundos ("30") o una fecha HTTP. Se admiten las dos."""
    if not valor:
        return RETRY_AFTER_POR_DEFECTO_S
    try:
        return max(0.0, float(valor))
    except ValueError:
        try:
            return max(0.0, parsedate_to_datetime(valor).timestamp() - time.time())
        except (TypeError, ValueError):
            return RETRY_AFTER_POR_DEFECTO_S


class ClienteHTTP:
    """Un cliente para todo el proceso (reutiliza conexiones). Uso:

        with ClienteHTTP(user_agent()) as cliente:
            r = cliente.obtener("radar", url_radar(), "/fleet", FlotaRadar, params={"type": "ld"},
                                clave_lista="trains")

    `transport`, `dormir` y `reloj` existen para los tests: permiten simular la red y el tiempo
    sin esperar de verdad ni conectarse a Internet.
    """

    def __init__(
        self,
        user_agent: str,
        *,
        timeout: float = TIMEOUT_S,
        espera_reintento: float = ESPERA_REINTENTO_S,
        transport: httpx.BaseTransport | None = None,
        dormir: Callable[[float], None] = time.sleep,
        reloj: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = httpx.Client(
            headers={"User-Agent": user_agent},
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
        )
        self._espera_reintento = espera_reintento
        self._dormir = dormir
        self._reloj = reloj  # monotónico: no salta si cambia la hora del sistema
        self._guardados: dict[str, _Guardado] = {}  # URL completa -> último dato bueno
        self._bloqueado_hasta: dict[str, float] = {}  # host -> instante (reloj) en que se puede volver

    # `with ClienteHTTP(...) as c:` cierra las conexiones al salir del bloque.
    def __enter__(self) -> Self:  # Self = "esta misma clase" (Python 3.11+)
        return self

    def __exit__(self, *_: object) -> None:
        self.cerrar()

    def cerrar(self) -> None:
        self._http.close()

    def _pedir(self, url: str, cabeceras: dict[str, str]) -> tuple[httpx.Response | None, str | None]:
        """GET con un reintento ante timeout, fallo de red o 5xx. Devuelve (respuesta, error)."""
        error: str | None = None
        for intento in (1, 2):
            try:
                r = self._http.get(url, headers=cabeceras)
            except httpx.HTTPError as e:  # timeout, DNS, conexión cortada...
                r, error = None, f"{type(e).__name__}: {e}"
            else:
                if r.status_code < 500:
                    return r, None
                error = f"HTTP {r.status_code}"
            if intento == 1:
                log.info(
                    "reintento tras error",
                    extra={"evento": "reintento", "url": url, "error": error},
                )
                self._dormir(self._espera_reintento)
        return r, error

    def obtener(
        self,
        fuente: str,
        base: str,
        ruta: str,
        modelo: type[M],
        *,
        params: dict[str, Any] | None = None,
        clave_lista: str | None = None,
        clave_codigo: str | None = None,
        guardar_etag: bool = True,
    ) -> Respuesta[M]:
        """Pide `base + ruta`, valida con `modelo` y devuelve una `Respuesta` (nunca lanza por la fuente).

        - clave_lista: si la respuesta es una lista de elementos ("trains", "entity"...), se valida
          elemento a elemento (validacion.validar_respuesta): uno roto se descarta y el resto sirve.
        - clave_codigo: clave del código de tren en cada elemento, para identificar a los descartados.
        - guardar_etag: False para URL que no se repiten (/stops de cada tren): guardarlas para un 304
          que nunca llega solo haría crecer la caché (auditoría 2026-12-09, punto 5).
        """
        endpoint = ruta + (f"?{urlencode(params)}" if params else "")
        url = base.rstrip("/") + endpoint
        resp: Respuesta[M] = Respuesta(fuente=fuente, endpoint=endpoint, estado="error")

        host = httpx.URL(url).host
        if self._reloj() < self._bloqueado_hasta.get(host, 0.0):
            resp.error = "en espera por un 429 anterior (Retry-After)"
            return resp

        guardado = self._guardados.get(url)
        cabeceras = {"If-None-Match": guardado.etag} if guardado else {}
        inicio = time.perf_counter()
        r, error = self._pedir(url, cabeceras)
        resp.latencia_ms = round((time.perf_counter() - inicio) * 1000)
        if r is None or error:
            resp.http_status = r.status_code if r is not None else None
            resp.error = error
            return resp

        resp.http_status = r.status_code
        resp.version_api = r.headers.get("X-Radar-Version")
        resp.aviso_deprecacion = "Deprecation" in r.headers or "Sunset" in r.headers

        if r.status_code == 429:
            espera = _segundos_retry_after(r.headers.get("Retry-After"))
            self._bloqueado_hasta[host] = self._reloj() + espera
            resp.error = f"HTTP 429: límite superado, espera {espera:.0f} s"
            log.warning(
                "429 recibido",
                extra={"evento": "rate_limited", "host": host, "espera_s": espera},
            )
            return resp

        if r.status_code == 304:
            if guardado is None:  # no debería pasar: solo mandamos If-None-Match si hay algo guardado
                resp.error = "HTTP 304 sin dato guardado"
                return resp
            resp.estado, resp.datos, resp.descartados = (
                "sin_cambios",
                guardado.datos,
                guardado.descartados,
            )
            resp.etag = guardado.etag
            return resp

        if r.status_code != 200:
            resp.error = f"HTTP {r.status_code}"
            return resp

        try:
            cuerpo = r.json()
            if clave_lista:
                datos, descartados = validar_respuesta(cuerpo, modelo, clave_lista, clave_codigo)
            else:
                datos, descartados = modelo.model_validate(cuerpo), []
        except ValueError as e:  # JSON roto o ValidationError (hereda de ValueError) en el "sobre"
            resp.error = f"respuesta rechazada: {resumir_error(e) if isinstance(e, ValidationError) else e}"
            log.warning(
                "respuesta rechazada",
                extra={"evento": "respuesta_rechazada", "url": url, "error": resp.error},
            )
            return resp

        resp.estado, resp.datos, resp.descartados = "ok", datos, descartados
        resp.etag = r.headers.get("ETag")
        if resp.etag and guardar_etag:  # solo se guarda lo que VALIDÓ: un 304 nunca devolverá un dato roto
            self._guardados[url] = _Guardado(resp.etag, datos, descartados)
        return resp

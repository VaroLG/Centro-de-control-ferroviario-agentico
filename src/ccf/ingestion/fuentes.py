"""Una función por endpoint: qué URL, con qué modelo y cómo se valida. Más el criterio de "disponible".

Cada función devuelve una `Respuesta` (ingestion/cliente.py) con el modelo de FUENTE validado.
La traducción al esquema común la hace processing/normalizacion.py.

"Disponible" (decidido 2026-12-02; medido en notebooks/02 §12)
----------------------------------------------------------------
Una fuente cuenta como disponible en una ronda si su respuesta es válida (200 o 304) Y su propio
timestamp tiene menos de 120 s. Medido en 3 capturas: todas llegan con < 30 s (mediana 2–10 s), así que
120 s no rechaza un feed sano y sí uno que contesta pero está parado. Es el criterio que usan la regla D
(cobertura de Renfe), la vigencia de cancelaciones e incidencias y la consolidación.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from ccf.config import url_radar, url_renfe, url_trenalia
from ccf.ingestion.cliente import ClienteHTTP, Respuesta
from ccf.ingestion.modelos_fuente import (
    AvisosServicioTrenalia,
    CatalogoEstacionesRadar,
    FeedTripUpdates,
    FlotaRadar,
    IncidenciasTrenalia,
    ParadasTrenRadar,
    TrenesTrenalia,
)
from ccf.processing.modelos import EstadoFuente, Segmento

UMBRAL_DISPONIBLE = timedelta(seconds=120)
LIMITE_TRENES_TRENALIA = (
    500  # /trains devuelve 50 por defecto; hay ~450 trenes a la vez
)

# =====================================================================================
# RadarDeTrenes
# =====================================================================================


def flota_radar(
    cliente: ClienteHTTP, tipo: Literal["ld", "commuter", "all"]
) -> Respuesta[FlotaRadar]:
    return cliente.obtener(
        "radar",
        url_radar(),
        "/fleet",
        FlotaRadar,
        params={"type": tipo},
        clave_lista="trains",
        clave_codigo="trainCode",
    )


def estaciones_radar(cliente: ClienteHTTP) -> Respuesta[CatalogoEstacionesRadar]:
    """Catálogo de estaciones (cambia poco: refresco diario)."""
    return cliente.obtener(
        "radar",
        url_radar(),
        "/stations",
        CatalogoEstacionesRadar,
        clave_lista="stations",
    )


def paradas_radar(cliente: ClienteHTTP, id_radar: str) -> Respuesta[ParadasTrenRadar]:
    """Paradas de un tren (`id` de la flota, p. ej. "ld-17021"): de aquí sale su fecha_salida.
    Una petición por tren NUEVO; el resultado se cachea en el bucle (por eso no se guarda para un 304)."""
    return cliente.obtener(
        "radar", url_radar(), f"/trains/{id_radar}/stops", ParadasTrenRadar, guardar_etag=False
    )


# =====================================================================================
# Trenalia
# =====================================================================================


def trenes_trenalia(cliente: ClienteHTTP) -> Respuesta[TrenesTrenalia]:
    return cliente.obtener(
        "trenalia",
        url_trenalia(),
        "/trains",
        TrenesTrenalia,
        params={"limit": LIMITE_TRENES_TRENALIA},
        clave_lista="trains",
        clave_codigo="id",
    )


def incidencias_trenalia(cliente: ClienteHTTP) -> Respuesta[IncidenciasTrenalia]:
    return cliente.obtener(
        "trenalia",
        url_trenalia(),
        "/incidents",
        IncidenciasTrenalia,
        clave_lista="incidents",
    )


def avisos_trenalia(cliente: ClienteHTTP) -> Respuesta[AvisosServicioTrenalia]:
    return cliente.obtener(
        "trenalia",
        url_trenalia(),
        "/service-alerts",
        AvisosServicioTrenalia,
        clave_lista="alerts",
    )


# =====================================================================================
# Renfe Data
# =====================================================================================

RUTA_TRIP_UPDATES: dict[Segmento, str] = {
    "ld": "/trip_updates_LD.json",
    "cercanias": "/trip_updates.json",
}


def trip_updates_renfe(
    cliente: ClienteHTTP, segmento: Segmento
) -> Respuesta[FeedTripUpdates]:
    """Trip updates de Renfe (cancelaciones y viajes en servicio para la regla D)."""
    return cliente.obtener(
        "renfe",
        url_renfe(),
        RUTA_TRIP_UPDATES[segmento],
        FeedTripUpdates,
        clave_lista="entity",
    )


# =====================================================================================
# Hora de la fuente, disponibilidad y salud
# =====================================================================================


def hora_fuente(datos: BaseModel | None) -> datetime | None:
    """El timestamp que la propia fuente pone a su respuesta (None si ese endpoint no lo trae)."""
    if isinstance(datos, FlotaRadar):
        return datos.updated_at
    if isinstance(datos, TrenesTrenalia | IncidenciasTrenalia | AvisosServicioTrenalia):
        return datos.generated_at
    if isinstance(datos, FeedTripUpdates):
        return datetime.fromtimestamp(
            datos.header.timestamp, tz=UTC
        )  # epoch en segundos
    return None


def esta_disponible(
    r: Respuesta, ahora: datetime, umbral: timedelta = UMBRAL_DISPONIBLE
) -> bool:
    """¿Se puede usar esta respuesta como dato actual? Válida y con su hora a menos de `umbral`.

    Un endpoint sin hora propia (catálogo, paradas) cuenta como disponible si es válido.
    """
    if not r.ok:
        return False
    hora = hora_fuente(r.datos)
    return hora is None or ahora - hora < umbral


def estado_fuente(
    r: Respuesta, ahora: datetime, anterior: EstadoFuente | None = None
) -> EstadoFuente:
    """Fila de `estado_fuentes` para este endpoint. Conserva `ultimo_ok`/`ultimo_error` de `anterior`."""
    hora = hora_fuente(r.datos) if r.ok else None
    return EstadoFuente(
        fuente=r.fuente,
        endpoint=r.endpoint,
        ultimo_ok=ahora if r.ok else (anterior.ultimo_ok if anterior else None),
        ultimo_error=ahora
        if not r.ok
        else (anterior.ultimo_error if anterior else None),
        error=r.error if not r.ok else (anterior.error if anterior else None),
        http_status=r.http_status,
        latencia_ms=r.latencia_ms,
        desfase_s=(ahora - hora).total_seconds() if hora else None,
        n_registros=_contar(r.datos),
        n_descartados=len(r.descartados) if r.ok else None,
        etag=r.etag,
        version_api=r.version_api,
        aviso_deprecacion=r.aviso_deprecacion,
    )


def _contar(datos: BaseModel | None) -> int | None:
    """Elementos recibidos (trenes, incidencias, entidades...)."""
    for campo in ("trains", "incidents", "alerts", "entity", "stations"):
        lista = getattr(datos, campo, None)
        if lista is not None:
            return len(lista)
    return None

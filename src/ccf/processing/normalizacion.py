"""Normalización: traduce modelos de FUENTE a modelos de DOMINIO (esquema común).

Aquí se decide qué campo de cada API va a qué campo nuestro. Las convenciones (UTC, códigos de
5 dígitos, operador canónico) NO se aplican aquí: las aplica el propio modelo de dominio al crearse.

Funciones puras: reciben datos y devuelven datos, sin red ni base de datos. Lo que necesita estado
(p. ej. la fecha de salida cacheada de cada tren, o el catálogo de estaciones) se pasa como parámetro.
Así se prueban con los fixtures sin montar nada más.

Este archivo cubre RadarDeTrenes (trenes y estaciones) y Renfe Data (cancelaciones).
Pendiente: Trenalia, incidencias y la consolidación entre fuentes.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from ccf.ingestion.modelos_fuente import (
    EstacionRadar,
    FeedTripUpdates,
    ParadasTrenRadar,
    TrenRadar,
)
from ccf.processing.modelos import Cancelacion, Estacion, ObservacionFuente, Segmento, Tren
from ccf.processing.validacion import Resultado, normalizar_cada

# La zona de Madrid (con su cambio de hora) para calcular "el día" de un tren.
# En Windows, zoneinfo necesita el paquete `tzdata` (ya está entre las dependencias).
MADRID = ZoneInfo("Europe/Madrid")

# =====================================================================================
# Tablas de traducción
# =====================================================================================

SEGMENTOS_RADAR: dict[str, Segmento] = {"long_distance": "ld", "commuter": "cercanias"}

# clusterCode de Radar -> núcleo de Cercanías. Comprobado con datos reales (2026-12-02): provincia
# de las estaciones de origen/destino de los trenes de cada código. Un código que no esté aquí
# se guarda tal cual (p. ej. "45", sin estaciones reconocibles en el catálogo): no se inventa.
NUCLEOS: dict[str, str] = {
    "10": "Madrid", "20": "Asturias", "30": "Sevilla", "31": "Cádiz", "32": "Málaga",
    "40": "Valencia", "41": "Murcia/Alicante", "46": "A Coruña", "47": "León",
    "50": "Barcelona", "60": "Bilbao", "61": "San Sebastián", "62": "Santander", "70": "Zaragoza",
}


def segmento_radar(tipo: str) -> Segmento:
    """'long_distance' -> 'ld'. Un tipo nuevo lanza ValueError (el tren se descarta con aviso)."""
    try:
        return SEGMENTOS_RADAR[tipo]
    except KeyError:
        raise ValueError(f"tipo de tren desconocido en Radar: {tipo!r}") from None


def vacio_a_none(valor: str | None) -> str | None:
    """'' o '  ' -> None. Radar manda a veces códigos vacíos en vez de omitir el campo.

    Se hace aquí y no en el modelo de dominio a propósito: el modelo sigue rechazando "" como código,
    así que si otra parte del código pasara un vacío por error, el error no quedaría oculto.
    """
    if valor is None or not valor.strip():
        return None
    return valor


def dia_en_madrid(instante: datetime) -> date:
    """Día del calendario en Madrid. 00:30 en Madrid = 23:30 UTC del día anterior: importa la zona."""
    return instante.astimezone(MADRID).date()


# =====================================================================================
# RadarDeTrenes
# =====================================================================================


def estacion_desde_radar(e: EstacionRadar) -> Estacion:
    """Estación del catálogo. El código numérico (4040) lo convierte a "04040" el modelo."""
    return Estacion(
        codigo=e.code,
        nombre=e.name,
        lat=e.latitude,
        lon=e.longitude,
        ciudad=e.city,
        provincia=e.province,
        es_cercanias=e.is_commuter,
        tipo=e.type,
        nivel_servicio=e.service_level,
        accesibilidad=e.accessible,
    )


def fecha_salida_desde_paradas(paradas: ParadasTrenRadar) -> date:
    """Día (Madrid) en que el tren sale de su origen: la salida de la primera parada.

    Radar da los tiempos en MILISEGUNDOS desde 1970; fromtimestamp espera segundos -> / 1000.
    """
    primera = paradas.detail.stops[0]
    salida = datetime.fromtimestamp(primera.departure_time / 1000, tz=UTC)
    return dia_en_madrid(salida)


def tren_desde_radar(
    t: TrenRadar,
    *,
    fecha_salida: date,
    ts_fuente: datetime,
    ts_ingesta: datetime,
    nombres_estaciones: Mapping[str, str] | None = None,
) -> Tren:
    """Tren del esquema común a partir de un tren de la flota de Radar.

    - fecha_salida: la calcula quien llama (paradas del tren, cacheadas; o el día en que se vio
      por primera vez si no hay paradas, p. ej. en Cercanías).
    - ts_fuente: `updatedAt` del sobre de la flota (versión de la instantánea).
    - nombres_estaciones: catálogo {código de 5 dígitos: nombre} para rellenar nombres que faltan.
    El `*` obliga a pasar estos argumentos por nombre: evita confundir el orden de dos fechas.
    """
    nombres = nombres_estaciones or {}
    segmento = segmento_radar(t.type)
    destino = vacio_a_none(t.destination_code)
    return Tren(
        codigo_tren=t.train_code,
        segmento=segmento,
        fecha_salida=fecha_salida,
        trip_id=t.trip_id,
        producto=t.product_name,
        categoria=t.product_category,
        linea=t.line,
        nucleo=NUCLEOS.get(t.cluster_code, t.cluster_code) if t.cluster_code else None,
        origen_codigo=t.origin_code,
        # `or`: si el nombre falta (None) se busca en el catálogo; si tampoco está, queda None.
        origen_nombre=t.origin_name or nombres.get(t.origin_code.zfill(5)),
        destino_codigo=destino,  # puede ser None: destino desconocido
        destino_nombre=t.destination_name or (nombres.get(destino.zfill(5)) if destino else None),
        # Radar usa dos campos distintos para lo mismo según el segmento: aquí se unifican.
        # vacio_a_none en los códigos opcionales: un "" no debe tumbar el tren entero.
        ultima_estacion_codigo=vacio_a_none(t.previous_station_code) or vacio_a_none(t.current_station_code),
        proxima_estacion_codigo=vacio_a_none(t.next_station_code),
        proxima_estacion_nombre=t.next_station_name,
        proxima_llegada=t.next_station_arrival,  # +01:00 -> UTC lo hace el modelo
        anden_proximo=t.next_platform,
        lat=t.latitude,
        lon=t.longitude,
        velocidad_kmh=t.speed_kmh,
        # En Cercanías Radar interpola la posición entre estaciones (no es GPS).
        posicion_estimada=segmento == "cercanias",
        retraso_min=t.delay_minutes,
        accesible=t.accessible,
        material=t.rolling_stock,
        obsoleto=t.stale,
        ts_posicion=t.timestamp,
        ts_fuente=ts_fuente,
        ts_ingesta=ts_ingesta,
        fuente="radar",
    )


def observacion_desde_radar(t: TrenRadar, *, tren_id: str, ts_fuente: datetime, ts_ingesta: datetime) -> ObservacionFuente:
    """Lo que dice Radar de este tren ahora (fila de `observaciones_fuente`)."""
    return ObservacionFuente(
        tren_id=tren_id,
        fuente="radar",
        retraso_min=t.delay_minutes,
        lat=t.latitude,
        lon=t.longitude,
        posicion_estimada=segmento_radar(t.type) == "cercanias",
        ts_fuente=ts_fuente,
        ts_ingesta=ts_ingesta,
    )


# =====================================================================================
# Renfe Data — cancelaciones
# =====================================================================================

# tripId LD/MD: 5 cifras de código + 1 cifra + fecha. Ej.: "00194" + "1" + "2026-12-02".
# Los paréntesis con nombre (?P<...>) permiten sacar cada parte por su nombre.
_TRIP_ID_LD = re.compile(r"^(?P<codigo>\d{5})\d(?P<fecha>\d{4}-\d{2}-\d{2})$")


def cancelaciones_desde_feed(feed: FeedTripUpdates, *, segmento: Segmento, ts_ingesta: datetime) -> Resultado[Cancelacion]:
    """Cancelaciones explícitas (scheduleRelationship = CANCELED) de un feed de trip updates.

    - segmento: lo decide quien llama según el feed (trip_updates_LD -> "ld"; trip_updates -> "cercanias").
    - primera_vez_vista = ts_ingesta: al guardar, storage conserva la más antigua (no la sobrescribe).
    - vigente = True: está en el feed ahora. Storage marca False las que dejen de aparecer.
    """
    ts_fuente = datetime.fromtimestamp(feed.header.timestamp, tz=UTC)  # epoch en SEGUNDOS
    canceladas = [
        e for e in feed.entity
        if e.trip_update and e.trip_update.trip.schedule_relationship == "CANCELED"
    ]

    def convertir(trip_id: str) -> Cancelacion:
        if segmento == "ld":
            partes = _TRIP_ID_LD.match(trip_id)
            if partes is None:
                raise ValueError(f"tripId LD con formato inesperado: {trip_id!r}")
            codigo: str | None = partes["codigo"]
            fecha = date.fromisoformat(partes["fecha"])
        else:
            # Cercanías: el tripId no lleva ni código ni fecha. Fecha = día del feed en Madrid;
            # el código se rellena después, al cruzar con el Tren de Radar por trip_id.
            codigo = None
            fecha = dia_en_madrid(ts_fuente)
        return Cancelacion(
            trip_id=trip_id,
            segmento=segmento,
            fecha_salida=fecha,
            codigo_tren=codigo,
            primera_vez_vista=ts_ingesta,
            ts_fuente=ts_fuente,
            vigente=True,
        )

    trip_ids = [e.trip_update.trip.trip_id for e in canceladas]
    return normalizar_cada(trip_ids, convertir, codigo=lambda _: None, origen=f"cancelaciones_{segmento}")

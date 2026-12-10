"""Modelos de FUENTE: reflejan cada API externa tal cual llega (capa 1 de 2).

Arquitectura de dos capas
-------------------------
1. Modelos de fuente (este archivo, en `ingestion/`): uno por respuesta de cada API.
   - Los nombres de campo imitan a la API (en Python, snake_case: `trainCode` -> `train_code`).
   - Solo VALIDAN y dan tipos (str, int, datetime...). No traducen ni deciden nada.
2. Modelos de dominio (`processing/modelos.py`): el esquema común en español (`Tren`, `Estacion`...).
   La traducción fuente -> dominio vive en `processing/` (normalización).

Ventaja: si mañana RadarDeTrenes cambia un campo, solo se toca este archivo y la función que
traduce; el resto del sistema (API, detección, agentes) solo conoce el esquema común.

Reglas comunes a todos los modelos (ver `ModeloFuente`):
- Campos desconocidos -> se ignoran (ADR 0007 §3: Radar añade campos sin avisar).
- Solo se declaran los campos que usamos. Lo que no se declara se descarta al validar.
- Campo obligatorio = aparece en el 100 % de las respuestas reales guardadas en data/raw/.
  Si falta alguna vez, es opcional (`| None = None`), aunque el esquema común lo quiera.
- Las horas se validan como `AwareDatetime` (con zona horaria). La conversión a UTC se hace
  en la capa de dominio, no aquí: esta capa no modifica valores.
"""

from __future__ import annotations

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class ModeloFuente(BaseModel):
    """Base de todos los modelos de fuente: concentra la configuración en un único sitio."""

    model_config = ConfigDict(
        # Las APIs usan camelCase (trainCode); en Python escribimos snake_case (train_code).
        # El generador de alias traduce automáticamente: no hay que escribir Field(alias=...) en cada campo.
        alias_generator=to_camel,
        validate_by_alias=True,  # leer JSON con los nombres de la API (trainCode)
        validate_by_name=True,  # ...y también con el nombre Python (train_code), útil en tests
        extra="ignore",  # campos nuevos o que no usamos -> se descartan sin error
        frozen=True,  # inmutable: un dato recibido no se modifica por error más adelante
    )


# =====================================================================================
# RadarDeTrenes
# =====================================================================================


class TrenRadar(ModeloFuente):
    """Un tren de `/fleet` (larga/media distancia o Cercanías: misma forma, campos distintos)."""

    id: str  # "ld-18773" o "c-3035X35713C5" (id propio de Radar, no es nuestra clave)
    train_code: str  # código comercial, p. ej. "18773" (con ceros a la izquierda: "00190")
    trip_id: str | None = None  # solo Cercanías; coincide con el tripId de Renfe Data
    type: str  # "long_distance" | "commuter". str y no Literal: un tipo nuevo no rompe la flota
    latitude: float
    longitude: float
    timestamp: AwareDatetime  # momento de la posición (puede traer nanosegundos)
    origin_code: str
    destination_code: str  # ¡puede llegar vacío ("") en Cercanías! (~1 de cada 300 trenes)
    origin_name: str | None = None  # falta en ~3 % de Cercanías -> se rellena con el catálogo
    destination_name: str | None = None
    previous_station_code: str | None = None  # solo LD
    current_station_code: str | None = None  # solo Cercanías (equivalente a previous en LD)
    next_station_code: str | None = None
    next_station_name: str | None = None
    next_station_arrival: AwareDatetime | None = None  # llega en hora de Madrid (+01:00)
    product_name: str
    product_category: str | None = None
    line: str | None = None  # solo Cercanías ("C5", "R2N")
    cluster_code: str | None = None  # núcleo de Cercanías ("10" = Madrid...)
    next_platform: str | None = None
    delay_minutes: int | None = None
    accessible: bool | None = None
    rolling_stock: list[str] = Field(default_factory=list)  # solo LD
    speed_kmh: int | None = None  # solo algunos LD
    stale: bool = False  # si falta, la posición está al día
    stale_since: AwareDatetime | None = None


class FlotaRadar(ModeloFuente):
    """Respuesta completa de `/fleet`: la lista de trenes y su "sobre"."""

    trains: list[TrenRadar]
    count: int  # total real de trenes (en los fixtures recortados no coincide con len(trains))
    updated_at: AwareDatetime  # versión de la instantánea: cambia cada ~20 s


class EstacionRadar(ModeloFuente):
    """Una estación del catálogo `/stations`."""

    code: int  # ¡número! (4040). La flota da los códigos como texto ("04040"): se unifica en dominio
    name: str
    latitude: float
    longitude: float
    type: str | None = None
    accessible: int | None = None  # escala 0-2 de la fuente
    city: str | None = None
    province: str | None = None
    is_commuter: bool
    service_level: int | None = None


class CatalogoEstacionesRadar(ModeloFuente):
    """Respuesta completa de `/stations`."""

    stations: list[EstacionRadar]
    count: int


class ParadaRadar(ModeloFuente):
    """Una parada del recorrido de un tren (`/trains/{id}/stops`)."""

    station_code: str
    station_name: str
    stop_type: str | None = None
    # Epoch en MILISEGUNDOS (no segundos): se convierte en dominio. Opcionales desde 2026-12-10: Radar no da la
    # llegada del origen ni la salida del destino, y hay trenes sin ninguna (si fueran obligatorias, se
    # rechazaría /stops entero).
    arrival_time: int | None = None
    departure_time: int | None = None
    arrival_delay: int | None = None
    departure_delay: int | None = None


class DetalleTrenRadar(ModeloFuente):
    """Cuerpo de `/trains/{id}/stops`. Sirve para sacar `fecha_salida` (primera parada)."""

    train_code: str
    origin_code: str
    destination_code: str
    product: str | None = None
    operator: str | None = None
    stops: list[ParadaRadar]
    # Nota: `launchingDate` se ignora a propósito: es la hora de la consulta, no la fecha del tren.


class ParadasTrenRadar(ModeloFuente):
    """Respuesta completa de `/trains/{id}/stops`: todo viene dentro de `detail`."""

    detail: DetalleTrenRadar


# =====================================================================================
# Trenalia
# =====================================================================================


class EstacionRefTrenalia(ModeloFuente):
    """Referencia a una estación dentro de un tren de Trenalia (origin, dest)."""

    code: int | None = None
    name: str | None = None


class ProximaParadaTrenalia(ModeloFuente):
    """Próxima parada de un tren de Trenalia."""

    code: int | None = None
    name: str | None = None
    arrival: str | None = None  # "09:36": hora local SIN fecha -> no se usa como datetime
    platform: str | None = None


class TrenTrenalia(ModeloFuente):
    """Un tren de `/trains`."""

    id: str  # = trainCode de Radar: clave de unión entre fuentes
    product: str
    group: str  # "md", "ave", "alvia"... (minúsculas)
    company: str  # "Renfe" | "RENFE" | "Ouigo"...: se normaliza en dominio
    origin: EstacionRefTrenalia
    dest: EstacionRefTrenalia
    lat: float
    lon: float
    delay: int | None = None  # nulo en ~40 % de trenes
    projected_delay: int | None = None
    speed_kmh: int | None = None
    bearing: int | None = None
    next: ProximaParadaTrenalia | None = None
    live: bool
    estimated: bool
    scheduled: bool
    precision_m: int | None = None


class TrenesTrenalia(ModeloFuente):
    """Respuesta completa de `/trains`."""

    generated_at: AwareDatetime
    count: int
    trains: list[TrenTrenalia]
    attribution: str | None = None


class IncidenciaTrenalia(ModeloFuente):
    """Una incidencia de `/incidents`."""

    id: str  # "AVISO_529806" (mismo id que en /service-alerts)
    source: str  # "Renfe Cercanías", "ADIF"... -> atribución
    title: str
    text: str
    level: str  # "info" | "aviso" | "afecta"
    line: str | None = None
    start: int | None = None  # epoch en SEGUNDOS
    end: int | None = None
    first_seen: AwareDatetime
    url: str | None = None
    effect: str | None = None
    cause: str | None = None


class IncidenciasTrenalia(ModeloFuente):
    """Respuesta completa de `/incidents`."""

    generated_at: AwareDatetime
    incidents: list[IncidenciaTrenalia]
    attribution: str | None = None


class LugarTrenalia(ModeloFuente):
    """Estación afectada en un aviso. Trenalia da nombre y coordenadas, NO el código."""

    name: str
    lat: float | None = None
    lon: float | None = None


class TrenAfectadoTrenalia(ModeloFuente):
    """Tren afectado en un aviso. `matched` es el código de tren que Trenalia ha reconocido."""

    matched: str | None = None
    line: str | None = None
    origin: str | None = None
    dest: str | None = None
    time: str | None = None  # "08:52", hora local sin fecha


class PeriodoTrenalia(ModeloFuente):
    """Periodo de vigencia de un aviso."""

    # `from` es palabra reservada en Python: el campo se llama `desde` y se lee del JSON como "from".
    # Un alias explícito tiene prioridad sobre el generador camelCase.
    desde: AwareDatetime | None = Field(default=None, alias="from")
    to: AwareDatetime | None = None
    source: str | None = None  # "text": Trenalia lo ha deducido leyendo el texto del aviso


class AvisoServicioTrenalia(ModeloFuente):
    """Un aviso de `/service-alerts` (misma incidencia que /incidents, más interpretada)."""

    id: str
    source: str
    title: str
    text: str
    first_seen: AwareDatetime
    kind: str  # "access", "info", "bus", "delay", "noservice"...
    severity: int | None = None  # 0-3
    works: bool | None = None  # obra programada
    lines: list[str] = Field(default_factory=list)
    nucleo: str | None = None
    stations: list[LugarTrenalia] = Field(default_factory=list)
    trains: list[TrenAfectadoTrenalia] = Field(default_factory=list)
    period: PeriodoTrenalia | None = None
    expired: bool
    upcoming: bool
    url: str | None = None
    effect: str | None = None
    cause: str | None = None


class AvisosServicioTrenalia(ModeloFuente):
    """Respuesta completa de `/service-alerts`."""

    generated_at: AwareDatetime
    alerts: list[AvisoServicioTrenalia]
    attribution: str | None = None


# =====================================================================================
# Renfe Data — GTFS-Realtime trip updates en JSON (solo lo necesario para cancelaciones)
# =====================================================================================


class CabeceraGtfs(ModeloFuente):
    """`header` del feed."""

    gtfs_realtime_version: str
    timestamp: int  # epoch en SEGUNDOS; llega como texto ("1796205464") y Pydantic lo convierte


class ViajeGtfs(ModeloFuente):
    """`trip`: identifica el viaje y su estado."""

    trip_id: str  # LD: "001901" + "2026-12-02". Cercanías: "1035X20448C4b" (sin fecha)
    # GTFS-RT: si el campo falta, el valor por defecto del estándar es SCHEDULED.
    # Valores vistos: SCHEDULED, CANCELED, ADDED.
    schedule_relationship: str = "SCHEDULED"


class TripUpdateGtfs(ModeloFuente):
    """`tripUpdate`. En las cancelaciones solo viene `trip`."""

    trip: ViajeGtfs
    delay: int | None = None  # en SEGUNDOS (GTFS), no en minutos


class EntidadGtfs(ModeloFuente):
    """Cada elemento de `entity`."""

    id: str  # "TUUPDATE_..." o "TUCANCEL_..."
    trip_update: TripUpdateGtfs | None = None


class FeedTripUpdates(ModeloFuente):
    """Respuesta completa de `trip_updates_LD.json` o `trip_updates.json`."""

    header: CabeceraGtfs
    entity: list[EntidadGtfs] = Field(default_factory=list)

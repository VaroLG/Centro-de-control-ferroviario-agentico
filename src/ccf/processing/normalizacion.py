"""Normalización: traduce modelos de FUENTE a modelos de DOMINIO (esquema común).

Aquí se decide qué campo de cada API va a qué campo nuestro. Las convenciones (UTC, códigos de
5 dígitos, operador canónico) NO se aplican aquí: las aplica el propio modelo de dominio al crearse.

Funciones puras: reciben datos y devuelven datos, sin red ni base de datos. Lo que necesita estado
(p. ej. la fecha de salida cacheada de cada tren, o el catálogo de estaciones) se pasa como parámetro.
Así se prueban con los fixtures sin montar nada más.

Cubre RadarDeTrenes (trenes, estaciones), Trenalia (trenes, incidencias) y Renfe Data (cancelaciones).
La elección entre fuentes para un mismo tren está en `consolidacion.py`.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from ccf.ingestion.modelos_fuente import (
    AvisoServicioTrenalia,
    AvisosServicioTrenalia,
    EstacionRadar,
    FeedTripUpdates,
    IncidenciasTrenalia,
    IncidenciaTrenalia,
    ParadasTrenRadar,
    TrenRadar,
    TrenTrenalia,
)
from ccf.processing.modelos import (
    Cancelacion,
    Estacion,
    EstacionAfectada,
    EventoRetraso,
    Incidencia,
    ObservacionFuente,
    ParadaRecorrido,
    Segmento,
    Tren,
    copiar_validado,
)
from ccf.processing.validacion import Resultado, normalizar_cada

log = logging.getLogger(__name__)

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


# Más que esto entre dos paradas seguidas no es un tren, es un error de fecha: el 15702 (2026-12-10) llegó con el
# origen el día 10 y el resto el 11 (+23,6 h). Entre paradas de un LD hay minutos, como mucho un par de horas.
SALTO_MAX_PARADAS = timedelta(hours=6)


def _desde_ms(ms: int | None) -> datetime | None:
    """Hora de Radar (MILISEGUNDOS desde 1970) en UTC; fromtimestamp espera segundos -> / 1000."""
    return None if ms is None else datetime.fromtimestamp(ms / 1000, tz=UTC)


def fecha_salida_desde_paradas(paradas: ParadasTrenRadar) -> date:
    """Día (Madrid) en que el tren sale de su origen: la primera salida prevista del recorrido.

    Normalmente es la del origen; desde 2026-12-10 hay trenes cuyo origen no trae horas, y entonces se toma la
    siguiente parada que la tenga (solo cambiaría el día si sale justo antes de medianoche). Sin ninguna salida
    prevista, ValueError: el bucle lo cuenta como fallo de /stops.
    """
    salida = next((p.departure_time for p in paradas.detail.stops if p.departure_time is not None), None)
    if salida is None:
        raise ValueError("ninguna parada con hora de salida prevista")
    return dia_en_madrid(_desde_ms(salida))


def recorrido_desde_paradas(paradas: ParadasTrenRadar, *, tren_id: str) -> list[ParadaRecorrido]:
    """Recorrido del tren en orden (1 = origen), con las horas previstas en UTC (Radar: milisegundos).

    Retrasos y horas reales o estimadas de /stops se ignoran de momento (ver ParadaRecorrido). Una hora que
    falta queda en None (el origen no trae llegada; el destino, salida). Una parada inválida lanza ValueError:
    el bucle descarta el recorrido entero. Si las horas no van en orden (paso atrás o salto > SALTO_MAX_PARADAS
    entre paradas seguidas), se guarda sin horas: estaciones y orden siguen sirviendo para "ya ha pasado".
    """
    recorrido = [
        ParadaRecorrido(
            tren_id=tren_id,
            orden=orden,
            estacion_codigo=p.station_code,
            estacion_nombre=p.station_name,
            tipo_parada=p.stop_type,
            llegada_prevista=_desde_ms(p.arrival_time),
            salida_prevista=_desde_ms(p.departure_time),
        )
        for orden, p in enumerate(paradas.detail.stops, start=1)
    ]
    horas = [h for p in recorrido if (h := p.salida_prevista or p.llegada_prevista) is not None]
    if any(not timedelta(0) <= despues - antes <= SALTO_MAX_PARADAS for antes, despues in pairwise(horas)):
        log.warning(
            "recorrido con horas incoherentes: se guarda sin horas",
            extra={"evento": "recorrido_horas_incoherentes", "tren_id": tren_id},
        )
        return [copiar_validado(p, {"llegada_prevista": None, "salida_prevista": None}) for p in recorrido]
    return recorrido


# Detector de trenes congelados que no se fía de la hora (Renfe la renueva aunque la posición esté
# congelada). Medido en notebooks/02 §7c, 3 capturas: con 60 min detecta 143 de 184 instantáneas
# 'stale' de Radar en LD y da 0 falsas alarmas (con 30 min ya da 133).
UMBRAL_CONGELADO = timedelta(minutes=60)


def parece_congelado(
    ultima_estacion: str | None,
    proxima_estacion: str | None,
    llegada_prevista: datetime | None,
    ahora: datetime,
    umbral: timedelta = UMBRAL_CONGELADO,
) -> bool:
    """¿Lleva el tren "llegando" a la misma estación desde hace más de `umbral`?

    Señal: la estación anterior es la misma que la siguiente (está en ella o atascado ahí) y la llegada
    prevista a esa estación pasó hace más de una hora. Un tren real ya habría salido o terminado.
    """
    if not ultima_estacion or ultima_estacion != proxima_estacion or llegada_prevista is None:
        return False
    return ahora - llegada_prevista > umbral


# Cercanías "congelados" de Radar (notebook 07, 2026-12-10): coordenadas idénticas y retraso que sube al ritmo del
# reloj. parece_congelado no los ve (exige última = próxima y Radar va empujando la llegada prevista). En el historial,
# con 20 min salen 180 tramos y ningún LD; de ellos, 97 acabaron desapareciendo y 77 siguieron con el retraso inflado.
UMBRAL_QUIETO = timedelta(minutes=20)
RITMO_CONGELADO = 0.8  # minutos de retraso por minuto de reloj (un tren congelado da 1,0)


@dataclass(frozen=True)
class Quietud:
    """Desde cuándo un tren tiene exactamente las mismas coordenadas, y con qué retraso empezó."""

    lat: float
    lon: float
    desde: datetime
    retraso_desde: int | None
    # Ya se le vio congelado en esta quietud (fase 11): la marca dura hasta que se mueva. Sin ella, el 15255 (6 h
    # quieto, 18-dic) dejó de estar marcado en cuanto la fuente paró de subirle el retraso, y salió con 295 min.
    congelado: bool = False


def seguir_quietud(previa: Quietud | None, lat: float, lon: float, retraso_min: int | None, ahora: datetime) -> Quietud:
    """La misma `previa` si el tren no se ha movido nada; si se movió (o es nuevo), empieza a contar ahora."""
    if previa is not None and (previa.lat, previa.lon) == (lat, lon):
        return previa
    return Quietud(lat, lon, ahora, retraso_min)


def congelado_por_posicion(
    quietud: Quietud, retraso_min: int | None, ahora: datetime,
    umbral: timedelta = UMBRAL_QUIETO, ritmo: float = RITMO_CONGELADO,
) -> bool:
    """¿Lleva ≥ `umbral` sin moverse y con el retraso subiendo al ritmo del reloj? Un tren parado de verdad se ve igual:
    es el riesgo aceptado (notebook 07), por eso solo se aplica a Cercanías."""
    minutos = (ahora - quietud.desde).total_seconds() / 60
    if minutos < umbral.total_seconds() / 60 or retraso_min is None or quietud.retraso_desde is None:
        return False
    return retraso_min - quietud.retraso_desde >= ritmo * minutos


def seguir_congelado(quietud: Quietud, retraso_min: int | None, ahora: datetime) -> Quietud:
    """La quietud con su marca al día: congelado si ya lo estaba (no se ha movido desde entonces) o si lo está ahora."""
    if quietud.congelado or not congelado_por_posicion(quietud, retraso_min, ahora):
        return quietud
    return replace(quietud, congelado=True)


def quietud_desde_eventos(eventos: Sequence[EventoRetraso]) -> Quietud | None:
    """Reconstruye la quietud de UN tren desde su historial, para no perderla al reiniciar el sondeo (fase 11).

    `eventos`: los del tren, en orden de hora. La quietud empieza en el primer evento del último tramo sin moverse
    (un `desaparece` corta el tramo: al volver, el bucle también empieza a contar de cero). Es una estimación por
    lo bajo: entre dos eventos no se sabe dónde estuvo, así que puede llevar quieto algo más. Y está congelado si en
    algún evento del tramo se cumplía ya congelado_por_posicion.
    """
    tramo: list[EventoRetraso] = []
    for evento in reversed(eventos):
        if evento.tipo == "desaparece" or evento.lat is None or evento.lon is None:
            break
        if tramo and (evento.lat, evento.lon) != (tramo[0].lat, tramo[0].lon):
            break
        tramo.insert(0, evento)
    if not tramo:
        return None
    inicio = tramo[0]
    quietud = Quietud(inicio.lat, inicio.lon, inicio.ts, inicio.retraso_min)
    for evento in tramo:
        quietud = seguir_congelado(quietud, evento.retraso_min, evento.ts)
    return quietud


UMBRAL_VAIVEN = timedelta(minutes=5)
# Lo que cambia en el vaivén: en ~90 % de los saltos la lat/lon es la misma, pero en el resto también vuelve atrás.
CAMPOS_VAIVEN = (
    "ultima_estacion_codigo", "proxima_estacion_codigo", "proxima_estacion_nombre", "proxima_llegada",
    "anden_proximo", "retraso_min", "lat", "lon",
)


@dataclass(frozen=True)
class Avance:
    """Hasta dónde ha llegado un Cercanías: pares (última, próxima) por orden de aparición y su último estado aceptado."""

    orden: dict[tuple[str | None, str | None], int]
    mas_adelante: int
    aceptado: Tren
    atras_desde: datetime | None = None  # desde cuándo la fuente lo da atrás (None: no lo da)


def sin_vaiven(previo: Avance | None, tren: Tren, ahora: datetime, umbral: timedelta = UMBRAL_VAIVEN) -> tuple[Avance, Tren]:
    """Renfe devuelve a veces un Cercanías a la estación anterior ~40 s, con otro retraso (scripts/medir_vaiven.py).

    Mientras dure (< `umbral`), el tren sigue en su último estado aceptado, con las horas de ahora: el dato sigue vivo,
    solo se ignora el salto. Si dura `umbral`, se acepta: la fuente estaba corrigiendo de verdad.
    """
    par = (tren.ultima_estacion_codigo, tren.proxima_estacion_codigo)
    if previo is not None and previo.orden.get(par, previo.mas_adelante) < previo.mas_adelante:
        desde = previo.atras_desde or ahora
        if ahora - desde < umbral:
            atras = copiar_validado(tren, {c: getattr(previo.aceptado, c) for c in CAMPOS_VAIVEN})
            return replace(previo, atras_desde=desde), atras
        return Avance({par: 0}, 0, tren), tren  # se acepta: lo que había por delante ya no cuenta como "adelante"
    orden = {} if previo is None else dict(previo.orden)
    orden.setdefault(par, len(orden))
    mas_adelante = max(-1 if previo is None else previo.mas_adelante, orden[par])
    return Avance(orden, mas_adelante, tren), tren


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
    ultima = vacio_a_none(t.previous_station_code) or vacio_a_none(t.current_station_code)
    proxima = vacio_a_none(t.next_station_code)
    # Obsoleto = Radar lo marca 'stale' O el detector lo ve congelado (segunda señal, decisión
    # 2026-12-02: cubre los Cercanías, que Radar nunca marca, y fuentes que no marcan stale).
    congelado = t.stale or parece_congelado(ultima, proxima, t.next_station_arrival, ts_fuente)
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
        ultima_estacion_codigo=ultima,
        proxima_estacion_codigo=proxima,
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
        obsoleto=congelado,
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
# Trenalia — trenes
# =====================================================================================

# group de Trenalia (minúsculas) -> categoría de Radar. Comprobado con los trenes que salen en las
# dos fuentes (2026-12-02). Ouigo/Iryo no salen en Radar: se asignan a AV (son alta velocidad).
CATEGORIAS_TRENALIA: dict[str, str] = {
    "ave": "AV", "avlo": "AVLO", "avant": "AV-MD", "alvia": "LD", "euromed": "LD",
    "md": "MD", "ouigo": "AV", "iryo": "AV",
}


def tren_desde_trenalia(t: TrenTrenalia, *, fecha_salida: date, ts_fuente: datetime, ts_ingesta: datetime) -> Tren:
    """Tren a partir de Trenalia. Se usa para los trenes que NO están en Radar (p. ej. Ouigo).

    - segmento: siempre "ld". Trenalia /trains solo trae larga y media distancia. Si el tren está
      también en Radar, manda el segmento de Radar (lo resuelve la consolidación).
    - fecha_salida: Trenalia no da la fecha del tren -> día en que lo vimos por primera vez.
    - ts_posicion: Trenalia no da hora por tren; se usa `generatedAt` de la respuesta.
    """
    return Tren(
        codigo_tren=t.id,
        segmento="ld",
        fecha_salida=fecha_salida,
        operador=t.company,  # "RENFE" -> "Renfe" lo hace el modelo
        producto=t.product,
        categoria=CATEGORIAS_TRENALIA.get(t.group.lower(), t.group.upper()),
        origen_codigo=t.origin.code,  # número -> "05000" lo hace el modelo
        origen_nombre=t.origin.name,
        destino_codigo=t.dest.code,
        destino_nombre=t.dest.name,
        proxima_estacion_codigo=t.next.code if t.next else None,
        proxima_estacion_nombre=t.next.name if t.next else None,
        lat=t.lat,
        lon=t.lon,
        velocidad_kmh=t.speed_kmh,
        rumbo=t.bearing,
        # estimated = Trenalia ha calculado la posición (p. ej. por horario), no la ha observado.
        posicion_estimada=t.estimated,
        posicion_horario=not t.live,  # sin tiempo real: posición sacada del horario
        precision_m=t.precision_m,
        retraso_min=t.delay,
        retraso_proyectado_min=t.projected_delay,
        obsoleto=False,  # la antigüedad la juzga la consolidación con ts_fuente
        ts_posicion=ts_fuente,
        ts_fuente=ts_fuente,
        ts_ingesta=ts_ingesta,
        fuente="trenalia",
    )


def observacion_desde_trenalia(
    t: TrenTrenalia, *, tren_id: str, ts_fuente: datetime, ts_ingesta: datetime
) -> ObservacionFuente:
    """Lo que dice Trenalia de este tren ahora (fila de `observaciones_fuente`)."""
    return ObservacionFuente(
        tren_id=tren_id,
        fuente="trenalia",
        retraso_min=t.delay,
        lat=t.lat,
        lon=t.lon,
        posicion_estimada=t.estimated,
        ts_fuente=ts_fuente,
        ts_ingesta=ts_ingesta,
    )


# =====================================================================================
# Trenalia — incidencias
# =====================================================================================

# Tolerancia para IDENTIFICAR una estación: no tiene nada que ver con avisar a trenes ni con
# distancias de seguridad. Trenalia nombra la estación afectada con nombre + coordenadas pero sin
# código; para enlazarla con nuestro catálogo buscamos la estación del catálogo que está en ese
# mismo punto. Medido con datos reales: o coincide exactamente (0 m) o la más cercana está a más
# de 440 m (es otra estación: la afectada no está en el catálogo). 100 m separa los dos casos.
TOLERANCIA_MISMA_ESTACION_M = 100.0
RADIO_TIERRA_M = 6_371_000


def distancia_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia en metros entre dos puntos (fórmula del haversine: distancia sobre la esfera)."""
    f1, f2 = math.radians(lat1), math.radians(lat2)
    df, dl = f2 - f1, math.radians(lon2 - lon1)
    a = math.sin(df / 2) ** 2 + math.cos(f1) * math.cos(f2) * math.sin(dl / 2) ** 2
    return 2 * RADIO_TIERRA_M * math.asin(math.sqrt(a))


def codigo_por_coordenadas(
    lat: float | None,
    lon: float | None,
    estaciones: Sequence[Estacion],
    tolerancia_m: float = TOLERANCIA_MISMA_ESTACION_M,
) -> str | None:
    """Código de la estación del catálogo que está en ese punto (a ≤ `tolerancia_m`). Si no hay, None."""
    if lat is None or lon is None or not estaciones:
        return None
    cercana = min(estaciones, key=lambda e: distancia_m(lat, lon, e.lat, e.lon))
    return cercana.codigo if distancia_m(lat, lon, cercana.lat, cercana.lon) <= tolerancia_m else None


def _segmento_incidencia(fuente_original: str) -> Segmento:
    """Avisos de Renfe Cercanías y Rodalies -> 'cercanias'; cualquier otra fuente (ADIF...) -> 'ld'."""
    texto = fuente_original.lower()
    return "cercanias" if "cercan" in texto or "rodalies" in texto else "ld"


def _epoch_a_utc(segundos: int | None) -> datetime | None:
    return datetime.fromtimestamp(segundos, tz=UTC) if segundos is not None else None


def _incidencia(
    inc: IncidenciaTrenalia,
    aviso: AvisoServicioTrenalia | None,
    *,
    estaciones: Sequence[Estacion],
    ts_fuente: datetime,
    ts_ingesta: datetime,
) -> Incidencia:
    """Une una incidencia con su aviso de servicio (mismo id). El aviso puede faltar."""
    periodo = aviso.period if aviso else None
    inicio = _epoch_a_utc(inc.start) or (periodo.desde if periodo else None)
    fin = _epoch_a_utc(inc.end) or (periodo.to if periodo else None)

    if aviso is not None:
        # Decisión 2026-12-02: activa = afecta AHORA (ni caducada ni programada a futuro).
        activa = not aviso.expired and not aviso.upcoming
    else:
        # Sin aviso: activa si ya empezó (o no se sabe) y no ha terminado.
        activa = (inicio is None or inicio <= ts_fuente) and (fin is None or fin > ts_fuente)

    lineas = list(aviso.lines) if aviso and aviso.lines else ([inc.line] if inc.line else [])
    return Incidencia(
        id=inc.id,
        fuente_original=inc.source,
        titulo=inc.title,
        texto=inc.text,
        nivel=inc.level,
        severidad=aviso.severity if aviso else None,
        es_obra=aviso.works if aviso else None,
        segmento=_segmento_incidencia(inc.source),
        nucleo=aviso.nucleo if aviso else None,
        lineas=lineas,
        estaciones=[
            EstacionAfectada(
                nombre=s.name, lat=s.lat, lon=s.lon, codigo=codigo_por_coordenadas(s.lat, s.lon, estaciones)
            )
            for s in (aviso.stations if aviso else [])
        ],
        trenes=[t.matched for t in (aviso.trains if aviso else []) if t.matched],
        inicio=inicio,
        fin=fin,
        primera_vez_vista=inc.first_seen,
        activa=activa,
        causa=inc.cause,
        efecto=inc.effect,
        url=inc.url or (aviso.url if aviso else None),
        ts_fuente=ts_fuente,
        ts_ingesta=ts_ingesta,
    )


def incidencias_desde_trenalia(
    incidencias: IncidenciasTrenalia,
    avisos: AvisosServicioTrenalia | None,
    *,
    estaciones: Sequence[Estacion],
    ts_ingesta: datetime,
) -> Resultado[Incidencia]:
    """Incidencias del esquema común: /incidents como base + /service-alerts con el mismo id.

    En los datos reales los dos endpoints traen exactamente los mismos ids. Un aviso sin
    incidencia se ignora (con un log informativo): le faltaría el nivel, que solo da /incidents.
    """
    por_id = {a.id: a for a in avisos.alerts} if avisos else {}
    huerfanos = set(por_id) - {i.id for i in incidencias.incidents}
    if huerfanos:
        log.info("avisos sin incidencia ignorados: %s", sorted(huerfanos), extra={"evento": "aviso_sin_incidencia"})

    return normalizar_cada(
        incidencias.incidents,
        lambda i: _incidencia(
            i, por_id.get(i.id), estaciones=estaciones, ts_fuente=incidencias.generated_at, ts_ingesta=ts_ingesta
        ),
        codigo=lambda _: None,
        origen="incidencias_trenalia",
    )


# =====================================================================================
# Renfe Data — cancelaciones
# =====================================================================================

# tripId LD/MD: 5 cifras de código + 1 cifra + una fecha. Ej.: "00194" + "1" + "2026-12-01".
# ¡Esa fecha NO es el día del tren! (notebooks/02 §6b: de 108 trenes LD circulando el día 2, 95
# llevaban la del día 1). Parece una fecha interna de Renfe: solo se usa el código.
# Los paréntesis con nombre (?P<...>) permiten sacar cada parte por su nombre.
_TRIP_ID_LD = re.compile(r"^(?P<codigo>\d{5})\d(?P<fecha_interna>\d{4}-\d{2}-\d{2})$")


def cancelaciones_desde_feed(feed: FeedTripUpdates, *, segmento: Segmento, ts_ingesta: datetime) -> Resultado[Cancelacion]:
    """Cancelaciones explícitas (scheduleRelationship = CANCELED) de un feed de trip updates.

    - segmento: lo decide quien llama según el feed (trip_updates_LD -> "ld"; trip_updates -> "cercanias").
    - fecha_salida = día (Madrid) del timestamp del feed, en LD y en Cercanías (decisión 2026-12-02:
      la fecha del tripId LD no es la del tren). Si el tren está en Radar, `tren_id` enlaza con él.
    - primera_vez_vista = ts_ingesta: vigencia.plan_cancelaciones conserva la más antigua (no la sobrescribe).
    - vigente = True: está en el feed ahora. vigencia.plan_cancelaciones marca False las que dejen de aparecer.
    """
    ts_fuente = datetime.fromtimestamp(feed.header.timestamp, tz=UTC)  # epoch en SEGUNDOS
    fecha = dia_en_madrid(ts_fuente)
    canceladas = [
        e for e in feed.entity
        if e.trip_update and e.trip_update.trip.schedule_relationship == "CANCELED"
    ]

    def convertir(trip_id: str) -> Cancelacion:
        if segmento == "ld":
            partes = _TRIP_ID_LD.match(trip_id)
            if partes is None:
                raise ValueError(f"tripId LD con formato inesperado: {trip_id!r}")
            codigo: str | None = partes["codigo"]  # verificado: = trainCode de Radar en 98 de 98
        else:
            # Cercanías: el código se rellena después, al cruzar con el Tren de Radar por trip_id
            # (exacto; deducirlo del tripId solo acierta en ~96 %).
            codigo = None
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

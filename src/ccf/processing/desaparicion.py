"""¿Cuándo damos por desaparecido un tren que ha dejado de salir en Radar?

El problema (medido en 2 capturas simultáneas de 20 min, 2026-12-02)
-------------------------------------------------------------------
Radar "parpadea": en 20 min unos 160 trenes dejaron de salir y ~50 VOLVIERON más tarde (la mitad
a los 30 s; alguno a los 9 min). Si cada ausencia se tomara como "desaparece", el histórico se
llenaría de eventos falsos desaparece/aparece.

La regla (regla D, elegida tras simular 4 reglas con los datos reales)
--------------------------------------------------------------------
Mientras falta en Radar, el tren se sigue mostrando con su último dato, marcado obsoleto. Se da
por desaparecido cuando:
- Ninguna fuente lo tiene ahora (ni Trenalia en tiempo real, ni su viaje en servicio en Renfe), Y
- o llevaba como próxima parada su destino Y hay un feed de Renfe reciente que confirma que su
  viaje ya no está (ha terminado el trayecto) -> se cierra ya,
- o hace 5 min o más que ninguna fuente lo tenía.

Simulación con datos reales (notebooks/02 §8b): los trayectos terminados se cierran en menos de
1 min en vez de 5. El cierre por destino SIN Renfe que lo confirme daba 13 de 49 falsos (frente a
4 de 49 esperando 5 min): por eso exige Renfe disponible.

`desaparece` sigue siendo solo un hecho observado: NUNCA implica cancelación (ADR 0007).

Contexto para las alertas (fase 3)
----------------------------------
Un tren EN MARCHA que deja de dar señal A MITAD DE TRAYECTO debe poder generar una alerta de
pérdida de seguimiento. Como con datos públicos casi siempre falla el dato y no el tren, el evento
`desaparece` guarda el contexto que permitirá distinguirlo: motivo, si iba en marcha, última
velocidad, cuándo se le vio y cuántos trenes cayeron a la vez (muchos = fallo de la fuente).
Las reglas y la gravedad de la alerta se construyen en la fase 3 sobre estos datos.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timedelta

from ccf.ingestion.modelos_fuente import FeedTripUpdates
from ccf.processing.modelos import EventoRetraso, Segmento, Tren
from ccf.processing.normalizacion import distancia_m

MARGEN_DESAPARICION = timedelta(minutes=5)  # medido: cubre ~90 % de las reapariciones
VELOCIDAD_MARCHA_KMH = 5  # por debajo, maniobra o parado
# Desplazamiento mínimo entre dos actualizaciones para decir que se mueve cuando no hay velocidad.
# Por encima del baile de una posición quieta (medido: hasta 80 m en trenes congelados).
DESPLAZAMIENTO_MARCHA_M = 150.0


def viajes_en_servicio(feed: FeedTripUpdates, segmento: Segmento) -> set[str]:
    """Claves de los viajes NO cancelados de un feed de trip updates de Renfe.

    Se comparan con `clave_renfe(tren)`:
    - LD: los 5 primeros dígitos del tripId ("00190" + "1" + fecha) = codigo_tren de Radar.
    - Cercanías: el tripId completo ("3035X35713C5") = trip_id del tren de Radar.
    """
    claves: set[str] = set()
    for entidad in feed.entity:
        if entidad.trip_update is None:
            continue
        viaje = entidad.trip_update.trip
        if viaje.schedule_relationship == "CANCELED":
            continue  # un viaje cancelado no prueba que el tren siga circulando
        claves.add(viaje.trip_id[:5] if segmento == "ld" else viaje.trip_id)
    return claves


def clave_renfe(tren: Tren) -> str | None:
    """Con qué clave buscar este tren en `viajes_en_servicio`.

    None si no se puede (Cercanías sin trip_id): entonces Renfe no aporta y decide el resto de la regla.
    """
    return tren.codigo_tren if tren.segmento == "ld" else tren.trip_id


def llegaba_a_destino(tren: Tren) -> bool:
    """¿Su próxima parada era el destino? Si desaparece así, lo normal es que haya terminado."""
    return tren.destino_codigo is not None and tren.proxima_estacion_codigo == tren.destino_codigo


def en_destino(tren: Tren) -> bool:
    """¿Parado YA en su destino (última = próxima = destino)? Ha llegado: el sondeo lo cierra en esa vuelta (T2).

    Medido desde el 2026-12-02 (1157 Cercanías desaparecidos así): la mitad se iba de Radar a los 2 min, pero el 3 %
    seguía más de 30 min y alguno 24 h, y el agente lo contaba entre los que "llegan" a la estación.
    """
    return llegaba_a_destino(tren) and tren.ultima_estacion_codigo == tren.destino_codigo


def ha_desaparecido(
    tren: Tren,
    *,
    ahora: datetime,
    cubierto_ahora: bool,
    renfe_disponible: bool,
    margen: timedelta = MARGEN_DESAPARICION,
) -> bool:
    """Regla D para un tren que en esta instantánea NO está en Radar.

    - cubierto_ahora: Trenalia lo tiene en tiempo real o su viaje sigue en servicio en Renfe.
      Si es True, quien llama debe actualizar `tren.visto_por_ultima_vez = ahora`.
    - renfe_disponible: hay un feed de trip updates de Renfe reciente para su segmento. Solo
      entonces "no está en Renfe" confirma que el viaje terminó.
    - Usa `tren.visto_por_ultima_vez` (o, si no hay, `ts_fuente`) como última evidencia.
    """
    if cubierto_ahora:
        return False  # alguna fuente dice que sigue circulando
    if llegaba_a_destino(tren) and renfe_disponible:
        return True  # terminó su trayecto y Renfe lo confirma: no hace falta esperar
    ultima_evidencia = tren.visto_por_ultima_vez or tren.ts_fuente
    return ahora - ultima_evidencia >= margen


# =====================================================================================
# Contexto de la desaparición (para las alertas de la fase 3)
# =====================================================================================


def esta_en_marcha(anterior: Tren | None, nuevo: Tren) -> bool | None:
    """¿Se mueve el tren? Se calcula en cada actualización y se guarda en `Tren.en_marcha`.

    1. Si la fuente da velocidad (algunos LD de Radar, Trenalia): en marcha si ≥ 5 km/h.
    2. Si no, se compara con la posición anterior: en marcha si se ha desplazado > 150 m.
    3. Si la posición está congelada (`obsoleto`) o no hay con qué comparar: None (no se sabe).
    """
    if nuevo.obsoleto:
        return None  # posición congelada: decir "parado" sería falso
    if nuevo.velocidad_kmh is not None:
        return nuevo.velocidad_kmh >= VELOCIDAD_MARCHA_KMH
    if anterior is None or anterior.ts_posicion == nuevo.ts_posicion:
        return None
    return distancia_m(anterior.lat, anterior.lon, nuevo.lat, nuevo.lon) > DESPLAZAMIENTO_MARCHA_M


def contar_simultaneos(perdidos: Iterable[Tren]) -> dict[str, int]:
    """Para los trenes que dejaron de salir en la MISMA instantánea: cuántos por segmento y núcleo.

    Devuelve {tren.id: nº de trenes de su grupo}. Si caen 30 trenes de Cercanías Madrid a la vez,
    es la fuente; si cae uno solo, es más sospechoso.
    """
    perdidos = list(perdidos)
    grupos = Counter((t.segmento, t.nucleo) for t in perdidos)
    return {t.id: grupos[(t.segmento, t.nucleo)] for t in perdidos}


def evento_desaparece(tren: Tren, *, ahora: datetime, simultaneos: int) -> EventoRetraso:
    """Evento `desaparece` con su contexto. Se llama cuando `ha_desaparecido` devuelve True."""
    return EventoRetraso(
        tren_id=tren.id,
        codigo_tren=tren.codigo_tren,
        segmento=tren.segmento,
        producto=tren.producto,
        linea=tren.linea,
        tipo="desaparece",
        ts=ahora,
        retraso_anterior_min=tren.retraso_min,
        ultima_estacion_codigo=tren.ultima_estacion_codigo,
        proxima_estacion_codigo=tren.proxima_estacion_codigo,
        lat=tren.lat,
        lon=tren.lon,
        motivo="llego_a_destino" if llegaba_a_destino(tren) else "sin_senal",
        en_marcha=tren.en_marcha,
        velocidad_kmh=tren.velocidad_kmh,
        visto_por_ultima_vez=tren.visto_por_ultima_vez or tren.ts_fuente,
        simultaneos=simultaneos,
    )

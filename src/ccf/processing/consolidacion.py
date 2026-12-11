"""Consolidación: de las observaciones de varias fuentes sale UN Tren (el que ve la UI).

Reglas (2026-12-02, revisadas con la captura simultánea data/raw/2026-12-02_1159_comparacion):

"Radar al día" = instantánea con menos de 60 s Y tren NO marcado `stale` (en el Tren: `obsoleto`).
No basta con la hora de la instantánea (`updatedAt`), que se renueva cada 20 s aunque un tren
lleve horas con la posición congelada.

"Trenalia sirve de respaldo" = dato con menos de 60 s Y en tiempo real (no `posicion_horario`).
Medido: la posición de horario está a una mediana de 49 km de la real (la de tiempo real, a 0,5 km).

1. Radar al día                          -> manda Radar. Si Trenalia sirve, ENRIQUECE con lo que
                                            Radar no tiene (operador, rumbo, retraso proyectado,
                                            precisión; velocidad solo si Radar no la da).
2. Radar no al día y Trenalia sirve      -> RESPALDO: lo estable del Tren de Radar (producto, línea,
                                            origen/destino...) + los campos "vivos" de Trenalia.
   Excepción: si Radar marca el tren congelado y Trenalia lo da en la MISMA posición, no hay
   respaldo. Medido: los 4 trenes congelados vistos salían en Trenalia "en vivo" a 0-80 m de la
   posición congelada (las dos fuentes beben de Renfe; Radar detecta el congelado y Trenalia no).
   Solo hay respaldo si Trenalia lo ha visto moverse (más de UMBRAL_MOVIMIENTO_M).
   Medido también: cubre 10 de cada 12 huecos en que Radar pierde un tren LD unos segundos.
3. Solo existe Trenalia (p. ej. Ouigo)   -> el Tren de Trenalia tal cual (también si es de horario:
                                            la UI lo marca con su icono).
4. Nada mejor                            -> el último dato que haya, marcado `obsoleto`.

Unión entre fuentes (`emparejar`): mismo codigo_tren Y mismo origen y destino. El código solo no
basta: medido en notebooks/02 §4b, en LD coinciden origen y destino en 198 de 199 parejas, pero
entre segmentos distintos (Cercanías en Radar, MD en Trenalia) 12 de 32 parejas eran trenes
DISTINTOS que comparten número (p. ej. 18093: 55 min de retraso en uno, -5 en el otro, a 12,7 km).
Segmento, fecha de salida e id salen de Radar si existe.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta

from ccf.processing.modelos import Tren, copiar_validado
from ccf.processing.normalizacion import distancia_m

log = logging.getLogger(__name__)

UMBRAL_RECIENTE = timedelta(seconds=60)  # = 3 publicaciones de Radar (cada 20 s)
# Margen para no confundir el baile de una posición congelada con un movimiento real del tren.
# Medido (2 capturas, 99 casos): Trenalia situaba los trenes congelados a 0-80 m de la posición
# congelada. 250 m = 3 veces lo observado; un tren en marcha recorre más en 30 s desde 30 km/h.
UMBRAL_MOVIMIENTO_M = 250.0

# Campos que Trenalia sobrescribe en modo respaldo (regla 2): lo que cambia de un sondeo a otro.
CAMPOS_VIVOS = (
    "lat", "lon", "retraso_min", "velocidad_kmh", "posicion_estimada", "posicion_horario",
    "ts_posicion", "ts_fuente", "ts_ingesta",
)
# Campos que solo da Trenalia: se copian siempre que Trenalia sirva (reglas 1 y 2).
CAMPOS_SOLO_TRENALIA = ("operador", "rumbo", "retraso_proyectado_min", "precision_m")


def es_reciente(tren: Tren | None, ahora: datetime, umbral: timedelta = UMBRAL_RECIENTE) -> bool:
    """¿El dato de la fuente tiene menos de `umbral` de antigüedad?"""
    return tren is not None and ahora - tren.ts_fuente <= umbral


def se_ha_movido(congelado: Tren, otro: Tren, umbral_m: float = UMBRAL_MOVIMIENTO_M) -> bool:
    """¿La otra fuente sitúa el tren en un sitio distinto de la posición congelada?"""
    return distancia_m(congelado.lat, congelado.lon, otro.lat, otro.lon) > umbral_m


def es_el_mismo_tren(radar: Tren, trenalia: Tren) -> bool:
    """¿Son el mismo tren? Mismo código y misma estación de origen.

    El destino no se exige (2026-12-11): Radar puede dar solo el tramo de Cercanías de un regional (15856 R2N →
    79100) y Trenalia el trayecto entero (→ 71801). Medido en las capturas del 02-12 (scripts/medir_emparejamiento.py):
    13 trenes con mismo código y origen pero otro destino; de los 12 con Trenalia en vivo, 9 a ≤ 10 km (3 a 22-53
    km, la posición de Trenalia también falla). Radar sigue mandando: Trenalia solo completa o hace de respaldo. Con otro
    origen sí son trenes distintos que comparten número (18093 R16: 55 min de retraso en uno y -5 en el otro).
    """
    return radar.codigo_tren == trenalia.codigo_tren and radar.origen_codigo == trenalia.origen_codigo


def fusionar_segmentos(radar: list[Tren]) -> list[Tren]:
    """Un tren que Radar da en sus DOS flotas (LD y Cercanías) es uno solo: se queda la ficha LD.

    Revisión del 2026-12-11 (T6): regionales de Rodalies, Galicia, Cantabria o Valencia salen en las dos flotas con el
    mismo código y el mismo origen (24 a las 09:39; la de Cercanías a veces solo con su tramo, así que el destino no
    se exige). Como dos trenes, el agente daba dos respuestas para un código y las listas y alertas los duplicaban.
    Se queda la LD porque tiene recorrido (/stops); se le copian el núcleo y la línea de la de Cercanías, para que
    siga saliendo al filtrar por núcleo. Mismo código con otro origen: dos trenes, como hasta ahora.
    """
    cercanias = {(t.codigo_tren, t.origen_codigo): t for t in radar if t.segmento == "cercanias"}
    en_ld = {(t.codigo_tren, t.origen_codigo) for t in radar if t.segmento == "ld"} & cercanias.keys()
    fusionados = []
    for t in radar:
        clave = (t.codigo_tren, t.origen_codigo)
        if clave not in en_ld:
            fusionados.append(t)
        elif t.segmento == "ld":  # la copia de Cercanías no se añade: solo presta su núcleo y su línea
            c = cercanias[clave]
            fusionados.append(copiar_validado(t, {"nucleo": t.nucleo or c.nucleo, "linea": t.linea or c.linea}))
    return fusionados


def emparejar(radar: Iterable[Tren], trenalia: Iterable[Tren]) -> list[tuple[Tren | None, Tren | None]]:
    """Empareja los trenes de las dos fuentes para pasarlos a `consolidar`.

    - Mismo tren (código + origen + destino) -> (radar, trenalia).
    - Solo en una fuente, o mismo código pero otro trayecto -> (radar, None) y (None, trenalia).
    - Excepción: si el de Trenalia acabaría con el MISMO id que uno de Radar (mismo segmento, código
      y fecha) siendo otro tren, se descarta el de Trenalia con un aviso: Radar es la fuente de la
      verdad y dos filas no pueden compartir id. Medido: 1 caso de 199 en LD.
    """
    # Lista por código, no un solo tren: el mismo número circula a la vez en LD (MD) y en Cercanías
    # (medido: en 120 de 120 rondas). Con un dict {código: tren} uno de los dos se perdía sin aviso.
    por_codigo: dict[str, list[Tren]] = defaultdict(list)
    for r in radar:
        por_codigo[r.codigo_tren].append(r)
    ids_radar = {r.id for lista in por_codigo.values() for r in lista}
    pares: list[tuple[Tren | None, Tren | None]] = []
    usados: set[str] = set()  # ids de Radar ya emparejados
    for t in trenalia:
        # El tren de Radar con ese código y el mismo trayecto que aún no tenga pareja.
        r = next((r for r in por_codigo.get(t.codigo_tren, []) if r.id not in usados and es_el_mismo_tren(r, t)), None)
        if r is not None:
            pares.append((r, t))
            usados.add(r.id)
        elif t.id in ids_radar:
            log.warning(
                "tren de Trenalia descartado: comparte id con otro tren de Radar (%s)",
                t.id,
                extra={"evento": "colision_codigo", "tren_id": t.id},
            )
        else:
            pares.append((None, t))
    pares.extend((r, None) for lista in por_codigo.values() for r in lista if r.id not in usados)
    return pares


def _solo_trenalia(trenalia: Tren) -> dict:
    """Campos exclusivos de Trenalia que traen valor (no se pisa nada con None)."""
    return {c: getattr(trenalia, c) for c in CAMPOS_SOLO_TRENALIA if getattr(trenalia, c) is not None}


def consolidar(
    radar: Tren | None,
    trenalia: Tren | None,
    *,
    ahora: datetime,
    umbral: timedelta = UMBRAL_RECIENTE,
) -> Tren:
    """Devuelve el Tren consolidado de un mismo codigo_tren.

    - radar: último Tren construido desde Radar (puede ser de hace minutos, o no existir).
    - trenalia: Tren construido desde Trenalia en el último sondeo (o None).
    """
    if radar is None and trenalia is None:
        raise ValueError("no hay ninguna observación que consolidar")

    radar_ok = es_reciente(radar, ahora, umbral) and not radar.obsoleto
    trenalia_ok = es_reciente(trenalia, ahora, umbral)
    trenalia_sirve = trenalia_ok and not trenalia.posicion_horario

    # Regla 1: manda Radar; Trenalia solo completa. (radar_ok implica que radar no es None)
    if radar_ok:
        cambios: dict = {"fuente": "radar"}
        if trenalia_sirve:
            cambios |= _solo_trenalia(trenalia)  # |= une diccionarios (Python 3.9+)
            if radar.velocidad_kmh is None and trenalia.velocidad_kmh is not None:
                cambios["velocidad_kmh"] = trenalia.velocidad_kmh
        return copiar_validado(radar, cambios)

    # Regla 2: respaldo. Si Radar lo marca congelado, solo si Trenalia lo ha visto moverse.
    if radar is not None and trenalia_sirve and (not radar.obsoleto or se_ha_movido(radar, trenalia)):
        cambios = {c: getattr(trenalia, c) for c in CAMPOS_VIVOS}
        cambios |= _solo_trenalia(trenalia)
        cambios |= {"fuente": "trenalia", "obsoleto": False}
        return copiar_validado(radar, cambios)

    # Regla 3: solo Trenalia (en tiempo real o de horario).
    if radar is None and trenalia_ok:
        return copiar_validado(trenalia, {"obsoleto": False})

    # Regla 4: nada mejor. Se prefiere Radar como base (tiene más campos estables).
    base = radar if radar is not None else trenalia
    return copiar_validado(base, {"obsoleto": True})

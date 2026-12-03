"""Regla de SALTO DE POSICIÓN: dos posiciones consecutivas de un tren imposibles de recorrer.

Decisiones (notebook 02 §7d y fase 3):
- Imposible = más de VELOCIDAD_MAX_KMH entre dos posiciones con al menos DT_MIN_S entre ellas (con menos
  tiempo, el redondeo de la hora da velocidades falsas). Control visto en trenes.pro.
- Solo saltos de más de SALTO_MIN_KM: los de menos de 5 km son ruido de horas (414 de 793 en 1 h).
- Severidad info: falla el DATO (p. ej. dos trenes con el mismo número), no el tren. Una alerta por tren:
  si salta otra vez mientras está abierta, se actualiza la misma.
- Memoria: la alerta se mantiene MEMORIA desde el último salto (ejecución real del 2026-12-03: ~63 saltos/h
  y un mismo tren saltando 5 veces en 30 min; con solo la gracia de 2 min reabría una alerta cada vez).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from ccf.detection.modelos import Alerta, EvidenciaSaltoPosicion
from ccf.processing.modelos import Tren

VELOCIDAD_MAX_KMH = 420
SALTO_MIN_KM = 20
DT_MIN_S = 10
MEMORIA = timedelta(minutes=20)


def detectar_saltos(pares: Iterable[tuple[Tren, Tren]]) -> list[Alerta]:
    """`pares`: (posición anterior, posición actual) del mismo tren en la misma fuente."""
    alertas: list[Alerta] = []
    for antes, ahora in pares:
        if (ahora.ts_posicion - antes.ts_posicion).total_seconds() < DT_MIN_S:
            continue
        ev = EvidenciaSaltoPosicion(
            tren_id=ahora.id, fuente=ahora.fuente,
            ts_desde=antes.ts_posicion, lat_desde=antes.lat, lon_desde=antes.lon,
            ts_hasta=ahora.ts_posicion, lat_hasta=ahora.lat, lon_hasta=ahora.lon,
        )
        if ev.distancia_km <= SALTO_MIN_KM or ev.velocidad_aparente_kmh <= VELOCIDAD_MAX_KMH:
            continue
        alertas.append(Alerta(
            evidencia=ev, severidad="info", segmento=ahora.segmento, nucleo=ahora.nucleo,
            titulo=f"{ahora.producto} {ahora.codigo_tren}: salto de {ev.distancia_km:.0f} km "
                   f"({ev.velocidad_aparente_kmh} km/h aparentes)",
            trenes=[ahora.id], primera_vez=ahora.ts_posicion, ultima_vez=ahora.ts_posicion,
        ))
    return alertas


def saltos_que_siguen(activas: Iterable[Alerta], ahora: datetime) -> list[Alerta]:
    """Re-detecta las alertas de salto activas cuyo último salto fue hace menos de MEMORIA."""
    siguen = []
    for a in activas:
        ev = a.evidencia
        if isinstance(ev, EvidenciaSaltoPosicion) and ahora - ev.ts_hasta < MEMORIA:
            siguen.append(Alerta.model_validate({**a.model_dump(exclude_computed_fields=True), "ultima_vez": ahora}))
    return siguen


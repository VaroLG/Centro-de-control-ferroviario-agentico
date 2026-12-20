"""Por qué paradas ha pasado ya un tren LD y a qué hora aproximada (funciones puras, sin base ni red).

Lo usa la API: GET /trenes/{id}/recorrido (marcar_recorrido) y GET /estaciones/{codigo}/pasados (paso_por).

Reglas (decididas el 2026-12-10; esquema_datos §1c):
- PASADA = la parada va antes de la próxima estación del tren en su recorrido. No se usa la hora: hereda el error
  de la aproximación. Sin próxima estación, el tren terminó: todas pasadas. Si la próxima no está en el recorrido,
  no se sabe dónde va: ninguna pasada (mejor callar que inventar un "ya pasó").
- HORA APROXIMADA = salida prevista (la llegada en el destino, que no tiene salida) + retraso ACTUAL del tren.
  Falla si el retraso cambió desde que pasó; /stops trae la hora real, pero se pide una sola vez por tren.
- SIN RECORRIDO (Cercanías, LD solo de Trenalia o sin horas en /stops): solo se sabe su última estación, sin hora.
  Radar da última = próxima cuando el tren está en el andén: todavía no ha pasado por ella.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from ccf.processing.modelos import ParadaRecorrido, Tren


@dataclass(frozen=True)
class ParadaMarcada:
    """Una parada del recorrido con lo que se deduce del estado actual del tren."""

    parada: ParadaRecorrido
    pasada: bool
    hora_aprox: datetime | None  # de paso si `pasada`; si no, la estimada


def _hora_aprox(parada: ParadaRecorrido, retraso_min: int | None) -> datetime | None:
    prevista = parada.salida_prevista or parada.llegada_prevista
    if prevista is None:
        return None
    return prevista + timedelta(minutes=retraso_min or 0)  # retraso desconocido: la prevista tal cual


def marcar_recorrido(tren: Tren, recorrido: list[ParadaRecorrido]) -> list[ParadaMarcada]:
    """El recorrido (en orden) con cada parada marcada como pasada o no, y su hora aproximada."""
    if tren.proxima_estacion_codigo is None:
        limite = float("inf")  # terminó: todas pasadas
    else:
        # Limitación conocida: primera aparición de la próxima estación; un recorrido que repite estación (circular)
        # se marcaría mal. Si aparece alguno en los datos, usar también la última estación para desempatar.
        limite = next((p.orden for p in recorrido if p.estacion_codigo == tren.proxima_estacion_codigo), 0)
    return [ParadaMarcada(p, p.orden < limite, _hora_aprox(p, tren.retraso_min)) for p in recorrido]


def paso_por(tren: Tren, recorrido: list[ParadaRecorrido], codigo: str) -> tuple[bool, datetime | None]:
    """¿Ha pasado ya el tren por la estación `codigo`? Y, si se sabe, su hora aproximada en ella."""
    if not recorrido:
        return tren.ultima_estacion_codigo == codigo and tren.proxima_estacion_codigo != codigo, None
    marca = next((m for m in marcar_recorrido(tren, recorrido) if m.parada.estacion_codigo == codigo), None)
    return (marca.pasada, marca.hora_aprox) if marca else (False, None)

"""Ciclo de vida de las alertas: abrir, actualizar y cerrar (función pura, sin base).

Cada vuelta de `ccf-sondeo`, las reglas devuelven las alertas "detectadas ahora". Este módulo las cruza
con las alertas ACTIVAS guardadas, usando la clave (tipo, clave):
- detectada y ya activa  -> se ACTUALIZA la misma (severidad, evidencia, ultima_vez...). Conserva su id,
                            su primera_vez y la peor severidad que tuvo (severidad_max).
- detectada y no activa  -> se ABRE una nueva (id con su hora de inicio).
- activa y no detectada  -> se CIERRA si lleva GRACIA sin detectarse (desde su ultima_vez); si no,
                            se deja como está (sigue activa, esperando).

Gracia de 2 min (notebook 03 §4): absorbe caídas momentáneas del dato (un retraso que cae a 0 una
lectura y vuelve). Vale para todos los tipos de alerta.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from ccf.detection.modelos import ORDEN_SEVERIDAD, Alerta

GRACIA = timedelta(minutes=2)

Clave = tuple[str, str]  # (tipo, clave), p. ej. ("retraso", "ld-04086-2026-12-02")


@dataclass
class CambiosAlertas:
    """Resultado de una vuelta: qué guardar y cuántas se abrieron y cerraron (para el log)."""

    a_guardar: list[Alerta] = field(default_factory=list)
    nuevas: int = 0
    cerradas: int = 0
    activas: int = 0  # activas al terminar la vuelta


def _con_cambios(alerta: Alerta, **cambios: Any) -> Alerta:
    """Copia VALIDADA de la alerta con algunos campos cambiados.

    (`model_copy(update=...)` no valida: una severidad mal escrita pasaría sin aviso.)
    """
    return Alerta.model_validate({**alerta.model_dump(exclude_computed_fields=True), **cambios})


def ciclo_de_vida(activas: Mapping[Clave, Alerta], detectadas: Iterable[Alerta], ahora: datetime) -> CambiosAlertas:
    cambios = CambiosAlertas()
    vistas: set[Clave] = set()

    for d in detectadas:
        clave = (d.tipo, d.clave)
        if clave in vistas:
            raise ValueError(f"alerta detectada dos veces en la misma vuelta: {clave}")
        vistas.add(clave)
        previa = activas.get(clave)
        if previa is None:
            cambios.a_guardar.append(d)  # nueva: su severidad_max es su severidad
            cambios.nuevas += 1
            continue
        peor = max(previa.severidad_max, d.severidad, key=ORDEN_SEVERIDAD.__getitem__)
        cambios.a_guardar.append(
            _con_cambios(
                previa,
                severidad=d.severidad,
                severidad_max=peor,
                titulo=d.titulo,
                evidencia=d.evidencia,
                segmento=d.segmento,
                nucleo=d.nucleo,
                trenes=d.trenes,
                estaciones=d.estaciones,
                ultima_vez=max(previa.ultima_vez, d.ultima_vez),  # nunca hacia atrás
            )
        )

    for clave, alerta in activas.items():
        if clave in vistas:
            continue
        if ahora - alerta.ultima_vez >= GRACIA:
            cambios.a_guardar.append(_con_cambios(alerta, cerrada_en=max(ahora, alerta.ultima_vez)))
            cambios.cerradas += 1
        # si no, sigue activa sin cambios: no hace falta guardarla

    cambios.activas = len(activas) + cambios.nuevas - cambios.cerradas
    return cambios

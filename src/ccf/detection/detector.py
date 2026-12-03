"""Punto de entrada de la detección: aplica todas las reglas al estado de una vuelta.

`ccf-sondeo` lo llama al final de cada vuelta, dentro de la misma transacción (decisión de la fase 3):
las alertas nunca contradicen a los trenes guardados. Las reglas nuevas se añaden aquí.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime

from ccf.detection.ciclo import Clave
from ccf.detection.corredor import detectar_corredores
from ccf.detection.incidencia import detectar_por_incidencias
from ccf.detection.modelos import Alerta, UmbralesAlerta
from ccf.detection.referencia import Referencias
from ccf.detection.retraso import evaluar_retraso
from ccf.detection.salto import detectar_saltos, saltos_que_siguen
from ccf.detection.seguimiento import nuevas_desde_desapariciones, siguen_activas
from ccf.processing.modelos import EventoRetraso, Incidencia, Tren


def detectar_alertas(
    trenes: Sequence[Tren],
    umbrales: Mapping[str, UmbralesAlerta],
    referencias: Referencias,
    activas: Mapping[Clave, Alerta],
    *,
    ahora: datetime,
    eventos: Iterable[EventoRetraso] = (),
    anteriores: Mapping[str, Tren] | None = None,
    pares_radar: Iterable[tuple[Tren, Tren]] = (),
    incidencias: Iterable[Incidencia] = (),
) -> list[Alerta]:
    """Alertas detectadas AHORA (sin fusionar con las activas: eso lo hace ciclo.ciclo_de_vida).

    - trenes: estado tras la vuelta · eventos: los de esta vuelta · anteriores: trenes antes de la vuelta
    - pares_radar: (posición anterior, actual) de cada tren de Radar, para los saltos
    - incidencias: las activas tras la vuelta
    """
    detectadas: list[Alerta] = []

    # Retraso: cada tren en circulación (con histéresis si ya tiene alerta abierta).
    for tren in trenes:
        abierta = ("retraso", tren.id) in activas
        alerta = evaluar_retraso(tren, umbrales, referencias, abierta=abierta)
        if alerta is not None:
            detectadas.append(alerta)

    # Corredor: varios trenes retrasados a la vez en la misma línea (Cercanías) o trayecto (LD).
    detectadas += detectar_corredores(trenes, umbrales, ahora)

    # Incidencia oficial con trenes afectados retrasados (une la causa con el efecto).
    detectadas += detectar_por_incidencias(incidencias, trenes, umbrales, ahora)

    # Pérdida de seguimiento y fallo de fuente: las que abren los `desaparece` de esta vuelta, y las
    # activas que siguen vigentes (el desaparece no se repite: hay que "volver a detectarlas").
    nuevas = nuevas_desde_desapariciones(eventos, anteriores or {})
    claves_nuevas = {(a.tipo, a.clave) for a in nuevas}
    detectadas += nuevas
    detectadas += [a for a in siguen_activas(activas.values(), trenes, ahora) if (a.tipo, a.clave) not in claves_nuevas]

    # Salto de posición: los de esta vuelta y, si no han vuelto a saltar, los activos dentro de su memoria.
    saltos = detectar_saltos(pares_radar)
    claves_saltos = {a.clave for a in saltos}
    detectadas += saltos
    detectadas += [a for a in saltos_que_siguen(activas.values(), ahora) if a.clave not in claves_saltos]
    return detectadas

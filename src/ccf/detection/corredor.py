"""Regla de CORREDOR: varios trenes retrasados a la vez en el mismo corredor (notebook 03 §6).

Decisiones (2026-12-03):
- Corredor = línea dentro de su núcleo (Cercanías) o trayecto entre dos estaciones consecutivas, en los
  dos sentidos (LD). Se quiso la línea oficial del Catálogo RFIG, pero el WFS de ADIF no es accesible.
- "Retrasado" = supera el aviso de su segmento (umbrales configurables: UmbralesAlerta).
- Alerta con MIN_TRENES retrasados a la vez (LD 2, Cercanías 3); aviso, y grave con el doble.
- Se vuelve a detectar en cada vuelta mientras se cumpla; si no, la gracia del ciclo de vida la cierra.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime

from ccf.detection.modelos import UMBRALES_POR_DEFECTO, Alerta, EvidenciaCorredor, TrenRetrasado, UmbralesAlerta
from ccf.processing.modelos import Tren

# notebook 03 §6: LD ~1 corredor/h con 2; Cercanías ~2 a la vez y ~14/h con 3.
MIN_TRENES: dict[str, int] = {"ld": 2, "cercanias": 3}


def corredor_de(tren: Tren) -> tuple[str, ...] | None:
    """Clave del corredor de un tren (la misma que en el notebook), o None si no se puede saber."""
    if tren.segmento == "cercanias":
        return ("cercanias", tren.nucleo, tren.linea) if tren.nucleo and tren.linea else None
    a, b = tren.ultima_estacion_codigo, tren.proxima_estacion_codigo
    return ("ld", *sorted((a, b))) if a and b and a != b else None  # sorted: los dos sentidos, mismo trayecto


def detectar_corredores(
    trenes: Iterable[Tren],
    umbrales: Mapping[str, UmbralesAlerta],
    ahora: datetime,
) -> list[Alerta]:
    trenes = list(trenes)
    # Nombres de estación conocidos por los propios trenes (para el título de los trayectos LD).
    nombres = {t.proxima_estacion_codigo: t.proxima_estacion_nombre for t in trenes if t.proxima_estacion_nombre}

    por_corredor: dict[tuple[str, ...], list[Tren]] = defaultdict(list)
    for t in trenes:
        u = umbrales.get(t.segmento, UMBRALES_POR_DEFECTO[t.segmento])
        clave = corredor_de(t)
        if clave and not t.obsoleto and t.retraso_min is not None and t.retraso_min >= u.aviso_min:
            por_corredor[clave].append(t)

    alertas: list[Alerta] = []
    for clave, retrasados in por_corredor.items():
        segmento = clave[0]
        minimo = MIN_TRENES[segmento]
        if len(retrasados) < minimo:
            continue
        u = umbrales.get(segmento, UMBRALES_POR_DEFECTO[segmento])
        retrasados.sort(key=lambda t: -t.retraso_min)  # el peor primero
        if segmento == "cercanias":
            _, nucleo, linea = clave
            lugar = {"nucleo": nucleo, "linea": linea}
            donde = f"la {linea} ({nucleo})"
            estaciones: list[str] = []
        else:
            _, a, b = clave
            lugar = {"estacion_a": a, "estacion_b": b}
            donde = f"{nombres.get(a, a)} – {nombres.get(b, b)}"
            estaciones = [a, b]
        ev = EvidenciaCorredor(
            segmento=segmento, ts=ahora, minimo_trenes=minimo, aviso_min=u.aviso_min,
            trenes_retrasados=[TrenRetrasado(tren_id=t.id, retraso_min=t.retraso_min) for t in retrasados],
            **lugar,
        )
        alertas.append(Alerta(
            evidencia=ev, severidad="grave" if len(retrasados) >= 2 * minimo else "aviso",
            segmento=segmento, nucleo=retrasados[0].nucleo,
            titulo=f"{len(retrasados)} trenes retrasados (≥ {u.aviso_min} min) en {donde}",
            trenes=[t.id for t in retrasados], estaciones=estaciones, primera_vez=ahora, ultima_vez=ahora,
        ))
    return alertas

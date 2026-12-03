"""Regla de RETRASO: ¿abre alerta este tren, y con qué severidad? (función pura, sin base ni red).

Decisiones (notebook 03 §2-3):
- Los minutos MANDAN: retraso >= aviso_min -> "aviso"; >= grave_min -> "grave". Umbrales por segmento,
  configurables desde la UI (UmbralesAlerta).
- El percentil MATIZA: si el retraso es inusual para ese tren (> max(p95 + 5, 10) min), sube un nivel.
  Por debajo de aviso queda como "info" (p. ej. un tren puntualísimo que va 12 min tarde).
- Solo LD tiene referencia (el CSV de Trenalia no trae Cercanías): en Cercanías no hay "inusual".
- No se evalúa un tren `obsoleto`: su retraso es viejo y la alerta sería falsa.
- Histéresis (notebook 03 §4): si el tren YA tiene una alerta de retraso abierta, los umbrales bajan
  HISTERESIS_MIN para mantenerla (con aviso 30, sigue abierta con 28). Evita que un tren que oscila
  29-30-29 abra y cierre alertas sin parar. La evidencia guarda los umbrales configurados, no los bajados.

La regla devuelve una Alerta "recién detectada" (primera_vez = ultima_vez = hora del dato). Fusionarla
con una alerta activa del mismo tren (y cerrarla cuando baje) es el ciclo de vida, aparte.
"""

from __future__ import annotations

from collections.abc import Mapping

from ccf.detection.modelos import UMBRALES_POR_DEFECTO, Alerta, EvidenciaRetraso, Severidad, UmbralesAlerta
from ccf.detection.referencia import Referencias, umbral_inusual
from ccf.processing.modelos import Tren

HISTERESIS_MIN = 2

# Severidad como número para poder "subir un nivel" con una suma. 0 = sin alerta.
_NIVELES: tuple[Severidad | None, ...] = (None, "info", "aviso", "grave")


def severidad_retraso(retraso_min: int, umbrales: UmbralesAlerta, inusual: bool) -> Severidad | None:
    """Tabla de la regla. Con aviso 30 / grave 60:

    | retraso | normal | inusual |
    |---------|--------|---------|
    | 12      | —      | info    |
    | 35      | aviso  | grave   |
    | 70      | grave  | grave   |
    """
    if retraso_min >= umbrales.grave_min:
        nivel = 3
    elif retraso_min >= umbrales.aviso_min:
        nivel = 2
    else:
        nivel = 0
    if inusual:
        nivel = 1 if nivel == 0 else min(nivel + 1, 3)
    return _NIVELES[nivel]


def evaluar_retraso(
    tren: Tren,
    umbrales: Mapping[str, UmbralesAlerta],
    referencias: Referencias,
    *,
    abierta: bool = False,
) -> Alerta | None:
    """Alerta de retraso para `tren`, o None si no hay nada que avisar.

    `abierta`: el tren ya tiene una alerta de retraso activa (se aplica la histéresis).
    """
    if tren.retraso_min is None or tren.obsoleto:
        return None
    u = umbrales.get(tren.segmento, UMBRALES_POR_DEFECTO[tren.segmento])
    # Umbrales efectivos: con la alerta abierta, HISTERESIS_MIN más bajos (sin bajar de 1 min).
    efectivos = u
    if abierta:
        efectivos = UmbralesAlerta(
            segmento=u.segmento,
            aviso_min=max(u.aviso_min - HISTERESIS_MIN, 1),
            grave_min=max(u.grave_min - HISTERESIS_MIN, 2),
        )

    # Referencia "inusual": solo LD y solo si sabemos en qué estación está (la próxima).
    ref = None
    if tren.segmento == "ld" and tren.proxima_estacion_codigo is not None:
        ref = referencias.buscar(tren.codigo_tren, tren.producto, tren.proxima_estacion_codigo)
    inusual = ref is not None and tren.retraso_min > umbral_inusual(ref)

    severidad = severidad_retraso(tren.retraso_min, efectivos, inusual)
    if severidad is None:
        return None

    evidencia = EvidenciaRetraso(
        tren_id=tren.id,
        retraso_min=tren.retraso_min,
        proxima_estacion_codigo=tren.proxima_estacion_codigo,
        ts=tren.ts_fuente,
        aviso_min=u.aviso_min,
        grave_min=u.grave_min,
        inusual=inusual,
        referencia_nivel=ref.nivel if ref else None,
        referencia_p95_min=ref.p95_min if ref else None,
        referencia_mes=ref.mes if ref else None,
    )
    titulo = f"{tren.producto} {tren.codigo_tren}: {tren.retraso_min} min de retraso"
    if inusual:
        titulo += f" (inusual: suele ir con ≤ {ref.p95_min:.0f} min)"
    return Alerta(
        evidencia=evidencia,
        severidad=severidad,
        titulo=titulo,
        segmento=tren.segmento,
        nucleo=tren.nucleo,
        trenes=[tren.id],
        estaciones=[tren.proxima_estacion_codigo] if tren.proxima_estacion_codigo else [],
        primera_vez=tren.ts_fuente,
        ultima_vez=tren.ts_fuente,
    )

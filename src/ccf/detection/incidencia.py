"""Regla de INCIDENCIA: una incidencia oficial activa con trenes afectados que van retrasados.

Decisiones (fase 3, 2026-12-03):
- Solo incidencias activas de nivel "afecta" (los avisos se ven en su propia tabla; aquí interesa lo que
  está afectando al servicio AHORA). Las OBRAS de nivel "afecta" también cuentan (decidido tras ver la
  R7+R4 "sin servicio por obras" con trenes de la R4 a 37-38 min): el título dice que es una obra.
- Trenes afectados = los de sus líneas en su núcleo + los que nombre + los que van hacia sus
  estaciones. (Hoy Trenalia solo trae líneas; lo demás queda listo por si llega.)
- "Retrasado" = supera el umbral de aviso de su segmento (los mismos umbrales configurables: UmbralesAlerta).
- Basta con 1 tren retrasado. Severidad = la del peor: grave si alguno supera el umbral de grave.
- Se vuelve a detectar en cada vuelta mientras siga habiendo trenes retrasados; si no, la gracia la cierra.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime

from ccf.detection.modelos import UMBRALES_POR_DEFECTO, Alerta, EvidenciaIncidencia, TrenRetrasado, UmbralesAlerta
from ccf.processing.modelos import Incidencia, Tren


def _norm(texto: str | None) -> str | None:
    """Comparación sin mayúsculas ni espacios: Trenalia da 'barcelona' y Radar 'Barcelona'."""
    return texto.strip().lower() if texto else None


def trenes_afectados(incidencia: Incidencia, trenes: Iterable[Tren]) -> list[Tren]:
    lineas = {_norm(linea) for linea in incidencia.lineas}
    estaciones = {e.codigo for e in incidencia.estaciones if e.codigo}
    nucleo = _norm(incidencia.nucleo)
    afectados = []
    for t in trenes:
        if t.segmento != incidencia.segmento:
            continue
        # La línea solo vale DENTRO de su núcleo: hay una C1 en Madrid, en Málaga, en Asturias...
        por_linea = nucleo is not None and _norm(t.nucleo) == nucleo and _norm(t.linea) in lineas
        if por_linea or t.codigo_tren in incidencia.trenes or t.proxima_estacion_codigo in estaciones:
            afectados.append(t)
    return afectados


def detectar_por_incidencias(
    incidencias: Iterable[Incidencia],
    trenes: Iterable[Tren],
    umbrales: Mapping[str, UmbralesAlerta],
    ahora: datetime,
) -> list[Alerta]:
    trenes = list(trenes)
    alertas: list[Alerta] = []
    for inc in incidencias:
        if not inc.activa or inc.nivel != "afecta":
            continue
        u = umbrales.get(inc.segmento, UMBRALES_POR_DEFECTO[inc.segmento])
        retrasados = sorted(
            (t for t in trenes_afectados(inc, trenes)
             if not t.obsoleto and t.retraso_min is not None and t.retraso_min >= u.aviso_min),
            key=lambda t: -t.retraso_min,  # el peor primero
        )
        if not retrasados:
            continue
        peor = retrasados[0].retraso_min
        ev = EvidenciaIncidencia(
            incidencia_id=inc.id, fuente_original=inc.fuente_original, titulo_incidencia=inc.titulo,
            lineas=inc.lineas, ts=ahora, aviso_min=u.aviso_min, grave_min=u.grave_min,
            trenes_retrasados=[TrenRetrasado(tren_id=t.id, retraso_min=t.retraso_min) for t in retrasados],
        )
        lineas = ", ".join(inc.lineas) or "—"
        alertas.append(Alerta(
            evidencia=ev, severidad="grave" if peor >= u.grave_min else "aviso", segmento=inc.segmento,
            nucleo=retrasados[0].nucleo or inc.nucleo,
            titulo=f"{'Obra' if inc.es_obra else 'Incidencia'} ({inc.fuente_original}, {lineas}): {len(retrasados)} "
                   f"tren{'es' if len(retrasados) > 1 else ''} retrasado{'s' if len(retrasados) > 1 else ''}, "
                   f"hasta {peor} min",
            trenes=[t.id for t in retrasados],
            estaciones=sorted({e.codigo for e in inc.estaciones if e.codigo}),
            primera_vez=ahora, ultima_vez=ahora,
        ))
    return alertas

"""Reglas de PÉRDIDA DE SEGUIMIENTO y FALLO DE FUENTE, a partir de los `desaparece` de la vuelta.

Decisiones (fase 3; datos en notebook 02 §9 y notebook 03 §5):
- Pérdida de seguimiento (aviso): un `desaparece` sin señal, EN MARCHA y AISLADO (simultaneos = 1).
  Con datos públicos casi siempre falla el dato, no el tren: merece revisarse, no alarma.
- Fallo de fuente: si caen a la vez MIN_SIMULTANEOS_FALLO o más del mismo segmento y núcleo, una sola
  alerta (aviso) en vez de N pérdidas. Si el tren llevaba más de HUECO_MIN sin verse, el hueco es
  NUESTRO (sondeo parado): alerta info "hueco_sondeo" por segmento.
- Duración: un `desaparece` ocurre UNA vez, así que la alerta se "vuelve a detectar" en cada vuelta
  mientras el tren no reaparezca (o, en un fallo de fuente, mientras no haya vuelto la mayoría) y no
  pase VENTANA_MAX. Después deja de detectarse y el ciclo de vida la cierra tras la gracia.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta

from ccf.detection.modelos import Alerta, EvidenciaFalloFuente, EvidenciaPerdidaSeguimiento
from ccf.processing.modelos import EventoRetraso, Tren

HUECO_MIN = 10  # notebook 03 §5c: las desapariciones normales quedan por debajo; los huecos, muy por encima
# notebook 03 §5a: los trenes que vuelven lo hacen todos en menos de 17 min -> 20 min con margen.
VENTANA_MAX = timedelta(minutes=20)
# notebook 03 §5b: los grupos de 5 o más son raros y ninguno de sus trenes vuelve (caída de la fuente).
MIN_SIMULTANEOS_FALLO = 5


def _minutos_sin_ver(e: EventoRetraso) -> float:
    return (e.ts - e.visto_por_ultima_vez).total_seconds() / 60 if e.visto_por_ultima_vez else 0.0


def nuevas_desde_desapariciones(
    eventos: Iterable[EventoRetraso],
    anteriores: Mapping[str, Tren],
) -> list[Alerta]:
    """Alertas que abren los `desaparece` de ESTA vuelta. `anteriores`: trenes antes de la vuelta (núcleo)."""
    desapariciones = [e for e in eventos if e.tipo == "desaparece"]
    alertas: list[Alerta] = []

    # 1) Hueco del sondeo: cualquier motivo (también los que llegaron a destino sin que los viéramos).
    huecos = [e for e in desapariciones if _minutos_sin_ver(e) > HUECO_MIN]
    por_segmento: dict[str, list[EventoRetraso]] = defaultdict(list)
    for e in huecos:
        por_segmento[e.segmento].append(e)
    for segmento, grupo in por_segmento.items():
        minutos = max(_minutos_sin_ver(e) for e in grupo)
        alertas.append(_alerta_fallo("hueco_sondeo", segmento, None, grupo, severidad="info",
                                     titulo=f"Sondeo parado ~{minutos:.0f} min: {len(grupo)} trenes "
                                            f"de {segmento} terminaron sin verse", minutos=minutos))

    # 2) Sin señal (fuera del hueco): por segmento y núcleo, caída del núcleo o pérdida aislada.
    sin_senal = [e for e in desapariciones if e.motivo == "sin_senal" and e not in huecos]
    por_nucleo: dict[tuple[str, str | None], list[EventoRetraso]] = defaultdict(list)
    for e in sin_senal:
        nucleo = anteriores[e.tren_id].nucleo if e.tren_id in anteriores else None
        por_nucleo[(e.segmento, nucleo)].append(e)
    for (segmento, nucleo), grupo in por_nucleo.items():
        if max(e.simultaneos or 1 for e in grupo) >= MIN_SIMULTANEOS_FALLO:
            donde = f"{segmento}{f' {nucleo}' if nucleo else ''}"
            alertas.append(_alerta_fallo("caida_nucleo", segmento, nucleo, grupo, severidad="aviso",
                                         titulo=f"{len(grupo)} trenes de {donde} sin señal a la vez"))
            continue
        for e in grupo:
            if e.en_marcha and e.simultaneos == 1:
                alertas.append(_alerta_perdida(e, anteriores.get(e.tren_id)))
    return alertas


def siguen_activas(activas: Iterable[Alerta], trenes: Iterable[Tren], ahora: datetime) -> list[Alerta]:
    """Re-detecta las pérdidas y fallos de fuente activos que siguen vigentes (ultima_vez = ahora)."""
    presentes = {t.id for t in trenes}
    siguen: list[Alerta] = []
    for a in activas:
        ev = a.evidencia
        if isinstance(ev, EvidenciaPerdidaSeguimiento):
            vigente = ev.tren_id not in presentes and ahora - ev.visto_por_ultima_vez < VENTANA_MAX
        elif isinstance(ev, EvidenciaFalloFuente):
            vueltos = sum(t in presentes for t in ev.trenes_caidos)
            vigente = ahora - ev.ts < VENTANA_MAX and (
                ev.motivo == "hueco_sondeo" or vueltos * 2 < len(ev.trenes_caidos)  # aún no ha vuelto la mayoría
            )
        else:
            continue  # otros tipos: los vuelve a detectar su propia regla
        if vigente:
            siguen.append(Alerta.model_validate({**a.model_dump(exclude_computed_fields=True), "ultima_vez": ahora}))
    return siguen


def _alerta_perdida(e: EventoRetraso, tren: Tren | None) -> Alerta:
    ev = EvidenciaPerdidaSeguimiento(
        tren_id=e.tren_id, evento_id=e.id, visto_por_ultima_vez=e.visto_por_ultima_vez, en_marcha=e.en_marcha,
        velocidad_kmh=e.velocidad_kmh, simultaneos=e.simultaneos, ultima_estacion_codigo=e.ultima_estacion_codigo,
        proxima_estacion_codigo=e.proxima_estacion_codigo, lat=e.lat, lon=e.lon,
    )
    cerca = (tren.proxima_estacion_nombre if tren else None) or e.proxima_estacion_codigo or "?"
    return Alerta(
        evidencia=ev, severidad="aviso", segmento=e.segmento, nucleo=tren.nucleo if tren else None,
        titulo=f"{e.producto or 'Tren'} {e.codigo_tren}: sin señal en marcha (hacia {cerca})",
        trenes=[e.tren_id], estaciones=[c for c in (e.proxima_estacion_codigo,) if c],
        primera_vez=e.ts, ultima_vez=e.ts,
    )


def _alerta_fallo(motivo: str, segmento: str, nucleo: str | None, grupo: list[EventoRetraso], *,
                  severidad: str, titulo: str, minutos: float | None = None) -> Alerta:
    ts = max(e.ts for e in grupo)
    ev = EvidenciaFalloFuente(motivo=motivo, segmento=segmento, nucleo=nucleo, ts=ts,
                              trenes_caidos=sorted({e.tren_id for e in grupo}),
                              minutos_sin_mirar=round(minutos, 1) if minutos is not None else None)
    return Alerta(evidencia=ev, severidad=severidad, titulo=titulo, segmento=segmento, nucleo=nucleo,
                  trenes=ev.trenes_caidos, primera_vez=ts, ultima_vez=ts)

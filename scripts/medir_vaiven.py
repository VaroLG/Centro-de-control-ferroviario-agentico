"""¿Cuánto "vuelve atrás" un tren (última/próxima estación de antes) y de dónde viene? Vaivén de Cercanías (2026-12-11).

    uv run python scripts/medir_vaiven.py                                   # data/ccf.db (eventos de hoy)
    uv run python scripts/medir_vaiven.py --db otra.db --desde 2026-12-10
    uv run python scripts/medir_vaiven.py --desde "2026-12-11 16:12" --hasta "2026-12-12 15:40"   # un periodo (UTC)
    uv run python scripts/medir_vaiven.py --capturas data/raw/2026-12-02_1408_comparacion

Un salto atrás es volver a un par (última, próxima) que el tren ya había dejado atrás; se mide cuánto dura (segundos
hasta el siguiente cambio de par, casi siempre de vuelta hacia delante). En la base se mira `eventos_retraso` (solo
guarda el par cuando hay evento: cuenta de menos); en las capturas, Radar (`/fleet` commuter) y Renfe (GTFS-RT
vehicle positions, par = (stopId,)) cada 30 s: si salta en las dos, el vaivén viene de Renfe y no de nuestro código.

Resultado del 2026-12-11. Capturas del 02-12 (20 min, cada 30 s): Renfe 37 de 550 trenes con saltos (7 %), 63 saltos,
mediana 60 s; Radar 35 de 413 (8 %), 59, mediana 90 s → el vaivén ya viene de Renfe. Base, 11-12 (día entero):
Cercanías 326 de 1957 trenes (17 %), 526 saltos, mediana 40 s (63 % ≤ 60 s), ~1.050 de 27.443 cambio_retraso;
LD 18 de 805 (2 %). Casi siempre con la misma lat/lon y otro retraso (+2-3 min).

Con el filtro (normalizacion.sin_vaiven: se ignora el salto salvo que dure 5 min), 2026-12-13. OJO: el filtro entró
en el repo el 11 a las 16:11 UTC, pero el sondeo de entonces llevaba en marcha desde las 12:50 y no se reinició hasta
el 13 a las 16:20 (líneas "sondeo iniciado" de data/logs): hasta entonces NO se aplicó. Por tramos (UTC), Cercanías:
11 00:00-16:12 17 % (558 saltos, mediana 40 s) · 11 16:12-12 24:00 17-18 % (mediana 40 s, sondeo sin filtro) ·
13 desde 16:20 2 % (18 de 1.136 trenes), mediana 280 s. Los que quedan: unos 6 justo tras un reinicio (el filtro
recuerda en memoria y el primer dato vale) y el resto, correcciones de >= 5 min, que se aceptan a propósito. Algunas
parecen cortas (60-120 s) porque el evento se escribe al ACEPTARLAS, a los 5 min: la duración real es 5 min + lo
medido. LD sin cambios (2 %): el filtro es solo de Cercanías.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median

Serie = list[tuple[datetime, tuple]]  # (instante, par) de UN tren, en orden de tiempo


def saltos_atras(serie: Serie) -> list[float | None]:
    """Por cada salto atrás, segundos hasta el siguiente cambio de par (None si la serie acaba antes)."""
    orden: dict[tuple, int] = {}  # par → orden en que se vio por primera vez
    mas_adelante, anterior, abierto = -1, None, None
    saltos: list[float | None] = []
    for ts, par in serie:
        if None in par or par == anterior:
            continue
        anterior = par
        if abierto is not None:  # el salto anterior acaba aquí
            saltos[-1], abierto = (ts - abierto).total_seconds(), None
        # Volver al par más adelantado NO es salto atrás: es el regreso tras el salto.
        if par in orden and orden[par] < mas_adelante:
            saltos.append(None)
            abierto = ts
            continue
        orden.setdefault(par, len(orden))
        mas_adelante = max(mas_adelante, orden[par])
    return saltos


def series_base(con: sqlite3.Connection, segmento: str, desde: str, hasta: str | None = None) -> dict[str, Serie]:
    """Eventos de `segmento` con desde <= ts < hasta (UTC, como se guardan). Sin `hasta`, hasta el final."""
    series: dict[str, Serie] = defaultdict(list)
    for tren, ts, ultima, proxima in con.execute(
        "select tren_id, ts, ultima_estacion_codigo, proxima_estacion_codigo from eventos_retraso "
        # ts es texto ISO: comparar cadenas ordena igual que las fechas. "9999" = sin límite.
        "where segmento = ? and ts >= ? and ts < ? order by tren_id, ts", (segmento, desde, hasta or "9999"),
    ):
        series[tren].append((datetime.fromisoformat(ts), (ultima, proxima)))
    return series


def series_capturas(carpeta: Path, patron: str, par) -> dict[str, Serie]:
    """Una serie por tripId; el instante es el del nombre del archivo (…_20261202T131709Z.json)."""
    series: dict[str, Serie] = defaultdict(list)
    for archivo in sorted(carpeta.glob(patron)):
        ts = datetime.strptime(archivo.stem.rsplit("_", 1)[1], "%Y%m%dT%H%M%SZ")
        for trip, p in par(json.loads(archivo.read_text(encoding="utf-8"))):
            series[trip].append((ts, p))
    return series


def radar(datos: dict):
    return ((t["tripId"], (t.get("currentStationCode"), t.get("nextStationCode"))) for t in datos["trains"])


def renfe(datos: dict):
    return ((e["vehicle"]["trip"]["tripId"], (e["vehicle"].get("stopId"),)) for e in datos["entity"])


def informe(nombre: str, series: dict[str, Serie]) -> None:
    por_tren = {t: saltos_atras(s) for t, s in series.items()}
    saltos = [x for s in por_tren.values() for x in s]
    con_saltos = sum(bool(s) for s in por_tren.values())
    print(f"{nombre}: {len(series)} trenes, {con_saltos} con saltos atrás ({con_saltos / max(len(series), 1):.0%}), "
          f"{len(saltos)} saltos")
    duran = sorted(x for x in saltos if x is not None)
    if duran:
        print(f"  duración: mediana {median(duran):.0f} s; ≤ 30 s {sum(x <= 30 for x in duran) / len(duran):.0%}, "
              f"≤ 60 s {sum(x <= 60 for x in duran) / len(duran):.0%}, máx {duran[-1]:.0f} s")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--db", default="data/ccf.db")
    p.add_argument("--desde", default=f"{datetime.now():%Y-%m-%d}")
    p.add_argument("--hasta", help="Final del periodo (sin incluir), en UTC como --desde. Por defecto, hasta el final")
    p.add_argument("--capturas", type=Path, help="Carpeta de capturar_comparacion.py (Radar y Renfe cada 30 s)")
    args = p.parse_args(argv)
    if args.capturas:
        informe("Radar /fleet commuter", series_capturas(args.capturas, "radar_fleet_type-commuter_*.json", radar))
        informe("Renfe vehicle positions", series_capturas(args.capturas, "renfe_vehicle_positions_2*.json", renfe))
        return
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)  # solo lectura
    for segmento in ("cercanias", "ld"):
        periodo = f"desde {args.desde}" + (f" hasta {args.hasta}" if args.hasta else "")
        informe(f"Base {segmento} {periodo}", series_base(con, segmento, args.desde, args.hasta))
    total = con.execute(
        "select count(*) from eventos_retraso where segmento = 'cercanias' and tipo = 'cambio_retraso' "
        "and ts >= ? and ts < ?", (args.desde, args.hasta or "9999"),
    ).fetchone()[0]
    print(f"  (cambio_retraso de Cercanías en el periodo: {total}; cada salto deja ~2: ida y vuelta)")


if __name__ == "__main__":
    main()

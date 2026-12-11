"""¿Basta código + origen para unir un tren de Radar con el de Trenalia? Justifica `es_el_mismo_tren` (2026-12-11).

    uv run python scripts/medir_emparejamiento.py      # capturas data/raw/*_comparacion (fuera de git)

Para cada pareja Radar–Trenalia con el mismo código cuenta si coinciden origen y destino, y para las de mismo origen
con OTRO destino da la distancia entre las dos posiciones (solo Trenalia en vivo) y los dos retrasos. El notebook 02
(§4b) los miraba juntos ("origen y destino"); aquí se separan.

Resultado (3 capturas del 02-12, una muestra cada ~2 min): Cercanías 114 observaciones de 13 trenes con mismo
código y origen pero otro destino (Radar da el tramo de Cercanías, Trenalia el regional entero); de los 12 con
Trenalia en vivo, 9 a ≤ 10 km (mediana) y 3 a 22-53 km -> se tratan como el mismo tren. Con otro origen, trenes
distintos (notebook 02).
"""

from __future__ import annotations

import glob
import json
from collections import Counter

from ccf.processing.normalizacion import distancia_m


def comparar(radar: list[dict], trenalia: dict[str, dict], tipo: str) -> list[dict]:
    """Una fila por tren de Radar que Trenalia también da (mismo código)."""
    filas = []
    for t in radar:
        o = trenalia.get(t["trainCode"])
        if o is None:
            continue
        filas.append({
            "tipo": tipo,
            "codigo": t["trainCode"],
            "mismo_origen": t["originCode"] == str(o["origin"]["code"]).zfill(5),
            "mismo_destino": t["destinationCode"] == str(o["dest"]["code"]).zfill(5),
            "km": distancia_m(t["latitude"], t["longitude"], o["lat"], o["lon"]) / 1000 if o["live"] else None,
            "retrasos": (t["delayMinutes"], o["delay"]),
        })
    return filas


def _leer(ruta: str) -> dict:
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


def main() -> None:
    filas = []
    for cap in sorted(glob.glob("data/raw/*_comparacion")):
        for tf in sorted(glob.glob(f"{cap}/trenalia_trains_*.json"))[::4]:  # ~1 cada 2 min: no contar 40 veces lo mismo
            hora = int(tf.split("_")[-1][9:15])
            trenalia = {t["id"]: t for t in _leer(tf)["trains"]}
            for tipo in ("ld", "commuter"):
                # La flota de Radar más cercana en el tiempo a esa respuesta de Trenalia.
                rf = min(glob.glob(f"{cap}/radar_fleet_type-{tipo}_*.json"), key=lambda f: abs(int(f.split("_")[-1][9:15]) - hora))
                filas += comparar(_leer(rf)["trains"], trenalia, tipo)
    if not filas:
        print("Sin capturas en data/raw/*_comparacion.")
        return
    cuenta = Counter((f["tipo"], f["mismo_origen"], f["mismo_destino"]) for f in filas)
    print("(tipo, mismo origen, mismo destino): observaciones")
    for k, n in sorted(cuenta.items()):
        print(f"  {k}: {n}")
    print("Mismo origen, otro destino (por tren): observaciones · km en vivo (mediana) · retrasos Radar/Trenalia")
    por_tren: dict[tuple[str, str], list[dict]] = {}
    for f in filas:
        if f["mismo_origen"] and not f["mismo_destino"]:
            por_tren.setdefault((f["tipo"], f["codigo"]), []).append(f)
    for (tipo, codigo), fs in por_tren.items():
        kms = sorted(f["km"] for f in fs if f["km"] is not None)
        mediana = f"{kms[len(kms) // 2]:.0f}" if kms else "-"
        print(f"  {tipo} {codigo}: {len(fs)} · {mediana} km · {fs[-1]['retrasos']}")


if __name__ == "__main__":
    main()

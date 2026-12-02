"""Analiza una captura de scripts/capturar_comparacion.py y responde a tres preguntas con datos.

1. TRENES CONGELADOS en Radar (stale): cuántos, cuánto tiempo, y si Trenalia los tiene en vivo.
   -> decide si el respaldo con Trenalia sirve para esos trenes.
2. POSICIÓN DE HORARIO de Trenalia (live: false) frente a la posición real de Radar.
   -> decide si una posición de horario es mejor o peor que una posición real antigua.
3. DESAPARICIONES de Radar: trenes que dejan de salir. ¿Siguen en Trenalia? ¿Vuelven?
   -> decide qué hacer cuando ninguna fuente está al día (regla 4).

Cómo leer la pregunta 2: las dos fuentes no publican en el mismo segundo (hasta ~30 s de desfase;
a 120 km/h son 1 km). Por eso se compara contra un GRUPO DE CONTROL: los trenes que Trenalia tiene
en vivo. Su distancia a Radar es el "ruido" del desfase. Lo que la posición de horario se aleje
por encima de ese ruido es el error de usar el horario.

Uso:  uv run python scripts/analizar_comparacion.py data/raw/<carpeta>_comparacion
Escribe el informe en pantalla y en <carpeta>/resumen_analisis.md.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

from ccf.ingestion.modelos_fuente import FeedTripUpdates, FlotaRadar, TrenesTrenalia, TrenRadar, TrenTrenalia
from ccf.processing.normalizacion import distancia_m
from ccf.processing.validacion import validar_respuesta

# -------------------------------------------------------------------------------------
# Carga
# -------------------------------------------------------------------------------------


def cargar(carpeta: Path) -> tuple[list[FlotaRadar], list[TrenesTrenalia], dict[str, list[FeedTripUpdates]], int]:
    """Lee todas las instantáneas, validando elemento a elemento (uno roto no tumba el análisis).

    Renfe se separa por feed: "long_distance" (trip_updates_LD) y "commuter" (trip_updates),
    con las mismas claves que el campo `type` de Radar para cruzarlos fácilmente.
    """
    radar, trenalia, descartados = [], [], 0
    renfe: dict[str, list[FeedTripUpdates]] = defaultdict(list)
    for archivo in sorted(carpeta.glob("*.json")):
        datos = json.loads(archivo.read_text(encoding="utf-8"))
        if archivo.name.startswith("radar_fleet"):
            flota, d = validar_respuesta(datos, FlotaRadar, "trains")
            radar.append(flota)
        elif archivo.name.startswith("trenalia_trains"):
            flota, d = validar_respuesta(datos, TrenesTrenalia, "trains", "id")
            trenalia.append(flota)
        elif archivo.name.startswith("renfe_trip_updates"):
            feed, d = validar_respuesta(datos, FeedTripUpdates, "entity", None)
            renfe["long_distance" if "_LD_" in archivo.name else "commuter"].append(feed)
        else:
            continue
        descartados += len(d)
    return radar, trenalia, renfe, descartados


def viajes_en_servicio(feed: FeedTripUpdates, tipo: str) -> set[str]:
    """Claves de los viajes NO cancelados de un feed de Renfe, comparables con un tren de Radar.

    - LD: los 5 primeros dígitos del tripId = trainCode de Radar ("00190" + "1" + fecha).
    - Cercanías: el tripId completo = tripId de Radar.
    """
    claves = set()
    for e in feed.entity:
        if e.trip_update is None or e.trip_update.trip.schedule_relationship == "CANCELED":
            continue
        trip_id = e.trip_update.trip.trip_id
        claves.add(trip_id[:5] if tipo == "long_distance" else trip_id)
    return claves


def clave_renfe(tr: TrenRadar) -> str | None:
    """Clave de un tren de Radar para buscarlo en Renfe (ver viajes_en_servicio)."""
    return tr.train_code if tr.type == "long_distance" else tr.trip_id


def emparejar(r: FlotaRadar, trenalia: list[TrenesTrenalia], max_desfase: timedelta) -> TrenesTrenalia | None:
    """La instantánea de Trenalia más cercana en el tiempo a la de Radar (si está dentro del margen)."""
    if not trenalia:
        return None
    cercana = min(trenalia, key=lambda t: abs(t.generated_at - r.updated_at))
    return cercana if abs(cercana.generated_at - r.updated_at) <= max_desfase else None


# -------------------------------------------------------------------------------------
# Utilidades de estadística (sin dependencias)
# -------------------------------------------------------------------------------------


def percentil(valores: list[float], p: float) -> float:
    """Percentil p (0-100) por el método del vecino más cercano. Lista no vacía."""
    ordenados = sorted(valores)
    return ordenados[min(len(ordenados) - 1, round(p / 100 * (len(ordenados) - 1)))]


def describir_km(valores_m: list[float]) -> str:
    if not valores_m:
        return "sin datos"
    km = [v / 1000 for v in valores_m]
    return f"n={len(km)} · mediana {percentil(km, 50):.2f} km · p90 {percentil(km, 90):.2f} km · máx {max(km):.2f} km"


def estado_en_trenalia(t: TrenTrenalia | None) -> str:
    if t is None:
        return "ausente"
    return "en vivo" if t.live else "de horario"


def fmt(td: timedelta) -> str:
    minutos = int(td.total_seconds() // 60)
    return f"{minutos // 60} h {minutos % 60:02d} min" if minutos >= 60 else f"{minutos} min"


# -------------------------------------------------------------------------------------
# Análisis
# -------------------------------------------------------------------------------------


def analizar(carpeta: Path, max_desfase: timedelta) -> list[str]:
    radar, trenalia, renfe, descartados = cargar(carpeta)
    lineas: list[str] = []
    out = lineas.append

    if not radar or not trenalia:
        return [f"Faltan datos: {len(radar)} instantáneas de Radar y {len(trenalia)} de Trenalia."]

    inicio = min(r.updated_at for r in radar)
    fin = max(r.updated_at for r in radar)
    out(f"# Comparación Radar vs Trenalia — {carpeta.name}")
    out(f"Periodo: {inicio:%Y-%m-%d %H:%M} a {fin:%H:%M} UTC · {len(radar)} instantáneas de Radar, "
        f"{len(trenalia)} de Trenalia · trenes descartados al validar: {descartados}")

    pares = [(r, emparejar(r, trenalia, max_desfase)) for r in radar]
    pares_ok = [(r, t) for r, t in pares if t is not None]
    desfases = [abs(t.generated_at - r.updated_at).total_seconds() for r, t in pares_ok]
    out(f"Instantáneas emparejadas (desfase ≤ {max_desfase.total_seconds():.0f} s): {len(pares_ok)} de {len(pares)}"
        + (f" · desfase mediano {percentil(desfases, 50):.0f} s" if desfases else ""))

    # ---- 1. Congelados -----------------------------------------------------------------
    out("\n## 1. Trenes congelados en Radar (stale)")
    congelados: dict[str, dict] = {}
    estado_trenalia: Counter[str] = Counter()
    movido_m: list[float] = []  # cuánto se ha movido de verdad el tren respecto a su posición congelada
    todos_codigos = set()
    for r, t in pares:
        en_trenalia = {x.id: x for x in t.trains} if t else {}
        for tr in r.trains:
            todos_codigos.add(tr.train_code)
            if not tr.stale:
                continue
            duracion = r.updated_at - tr.stale_since if tr.stale_since else timedelta(0)
            info = congelados.setdefault(tr.train_code, {"tren": tr, "max": duracion, "veces": 0})
            info["max"] = max(info["max"], duracion)
            info["veces"] += 1
            if t is not None:
                otro = en_trenalia.get(tr.train_code)
                estado_trenalia[estado_en_trenalia(otro)] += 1
                if otro is not None and otro.live:
                    movido_m.append(distancia_m(tr.latitude, tr.longitude, otro.lat, otro.lon))

    out(f"Trenes distintos congelados: {len(congelados)} de {len(todos_codigos)} "
        f"({100 * len(congelados) / max(1, len(todos_codigos)):.1f} %)")
    if congelados:
        duraciones = [c["max"].total_seconds() / 60 for c in congelados.values()]
        out(f"Tiempo congelado (máximo visto por tren): mediana {percentil(duraciones, 50):.0f} min · máx {max(duraciones):.0f} min")
        out(f"En esas instantáneas, Trenalia los tenía: {dict(estado_trenalia)}")
        out(f"Distancia entre la posición congelada de Radar y la viva de Trenalia: {describir_km(movido_m)}")
        out("Los más largos:")
        for c in sorted(congelados.values(), key=lambda c: c["max"], reverse=True)[:10]:
            tr: TrenRadar = c["tren"]
            linea = (f"- {tr.train_code} {tr.product_name} {tr.origin_name or tr.origin_code} → "
                     f"{tr.destination_name or tr.destination_code or '?'} · congelado {fmt(c['max'])}")
            if tr.next_station_arrival:  # hora local de Madrid, tal cual la da Radar
                linea += f" · próxima: {tr.next_station_name} (prevista {tr.next_station_arrival:%H:%M})"
            out(linea)

    # ---- 2. Posición de horario vs real -------------------------------------------------
    out("\n## 2. Posición de Trenalia frente a la real de Radar (trenes NO congelados en ambas)")
    dist: dict[str, list[float]] = defaultdict(list)
    dif_retraso: list[int] = []
    retraso_nulo: Counter[str] = Counter()
    for r, t in pares_ok:
        en_trenalia = {x.id: x for x in t.trains}
        for tr in r.trains:
            otro = en_trenalia.get(tr.train_code)
            if otro is None or tr.stale:
                continue
            grupo = estado_en_trenalia(otro)
            dist[grupo].append(distancia_m(tr.latitude, tr.longitude, otro.lat, otro.lon))
            if otro.delay is None:
                retraso_nulo[grupo] += 1
            elif otro.live and tr.delay_minutes is not None:
                dif_retraso.append(abs(otro.delay - tr.delay_minutes))
    out(f"Control — Trenalia en vivo: {describir_km(dist['en vivo'])}")
    out(f"Trenalia de horario:        {describir_km(dist['de horario'])}")
    if dif_retraso:
        iguales = sum(d == 0 for d in dif_retraso)
        out(f"Retraso (en vivo): igual en {100 * iguales / len(dif_retraso):.0f} % · "
            f"diferencia mediana {percentil(dif_retraso, 50)} min · p90 {percentil(dif_retraso, 90)} min")
    out(f"Trenes sin retraso en Trenalia (delay nulo), por grupo: {dict(retraso_nulo)}")

    # ---- 3. Desapariciones ------------------------------------------------------------
    out("\n## 3. Trenes que desaparecen de Radar entre una instantánea y la siguiente")
    out("Hueco = rondas seguidas en que el tren falta en Radar. 'Cubierto' = la fuente lo tenía en TODAS esas rondas.")
    por_tipo: dict[str, list[tuple[FlotaRadar, TrenesTrenalia | None]]] = defaultdict(list)
    for r, t in pares:
        if r.trains:
            por_tipo[r.trains[0].type].append((r, t))

    def renfe_cercano(tipo: str, instante) -> FeedTripUpdates | None:
        feeds = renfe.get(tipo, [])
        if not feeds:
            return None
        f = min(feeds, key=lambda f: abs(f.header.timestamp - instante.timestamp()))
        return f if abs(f.header.timestamp - instante.timestamp()) <= max_desfase.total_seconds() else None

    for tipo, serie in sorted(por_tipo.items()):
        serie.sort(key=lambda par: par[0].updated_at)
        trenes = [{tr.train_code: tr for tr in r.trains} for r, _ in serie]
        huecos: Counter[int] = Counter()
        cubre_trenalia: Counter[str] = Counter()
        cubre_renfe: Counter[str] = Counter()
        definitivas: Counter[str] = Counter()
        renfe_tras_definitiva: Counter[str] = Counter()
        for i in range(len(serie) - 1):
            for codigo in set(trenes[i]) - set(trenes[i + 1]):
                ultimo = trenes[i][codigo]
                vuelta = next((k for k in range(i + 2, len(serie)) if codigo in trenes[k]), None)
                if vuelta is None:  # no vuelve en lo que queda de captura
                    fin_trayecto = ultimo.next_station_code and ultimo.next_station_code == ultimo.destination_code
                    definitivas["próxima parada = destino" if fin_trayecto else "a mitad de trayecto"] += 1
                    f = renfe_cercano(tipo, serie[i + 1][0].updated_at)
                    if f is not None:
                        sigue = clave_renfe(ultimo) in viajes_en_servicio(f, tipo)
                        renfe_tras_definitiva["sigue en Renfe" if sigue else "no está en Renfe"] += 1
                    continue
                rondas = range(i + 1, vuelta)
                huecos[len(rondas)] += 1
                # Trenalia: ¿en vivo en todas las rondas del hueco?
                en_vivo = [
                    (t := serie[k][1]) is not None and any(x.id == codigo and x.live for x in t.trains)
                    for k in rondas
                ]
                cubre_trenalia["todo" if all(en_vivo) else ("parte" if any(en_vivo) else "nada")] += 1
                # Renfe: ¿seguía el viaje en servicio en todas las rondas del hueco?
                feeds = [renfe_cercano(tipo, serie[k][0].updated_at) for k in rondas]
                if any(f is None for f in feeds):
                    cubre_renfe["sin datos de Renfe"] += 1
                else:
                    en_renfe = [clave_renfe(ultimo) in viajes_en_servicio(f, tipo) for f in feeds]
                    cubre_renfe["todo" if all(en_renfe) else ("parte" if any(en_renfe) else "nada")] += 1

        total_vuelven = sum(huecos.values())
        out(f"\n### {tipo}")
        out(f"Desaparecen y vuelven: {total_vuelven} · duración del hueco en rondas: {dict(sorted(huecos.items()))}")
        if total_vuelven:
            # Duración media de una ronda (≈ 30 s). Media y no mediana: Radar publica cada 20 s y
            # pedimos cada 30 s, así que el salto entre instantáneas alterna entre 20 y 40 s.
            span = (serie[-1][0].updated_at - serie[0][0].updated_at).total_seconds()
            ronda_s = span / (len(serie) - 1) if len(serie) > 1 else 30.0
            for minutos in (2, 5):
                rondas_max = minutos * 60 / ronda_s
                cubiertas = sum(n for r, n in huecos.items() if r <= rondas_max)
                out(f"- Un margen de {minutos} min cubre {100 * cubiertas / total_vuelven:.0f} % de esos huecos")
            out(f"- Hueco cubierto por Trenalia en vivo: {dict(cubre_trenalia)}")
            out(f"- Hueco cubierto por Renfe (viaje en servicio): {dict(cubre_renfe)}")
        out(f"Desaparecen y no vuelven: {sum(definitivas.values())} · {dict(definitivas)}")
        if renfe_tras_definitiva:
            out(f"- Justo después, en Renfe: {dict(renfe_tras_definitiva)}")
    return lineas


def main() -> None:
    parser = argparse.ArgumentParser(description="Compara Radar y Trenalia en una captura simultánea.")
    parser.add_argument("carpeta", type=Path)
    parser.add_argument("--max-desfase", type=float, default=30, help="segundos para emparejar instantáneas")
    args = parser.parse_args()
    lineas = analizar(args.carpeta, timedelta(seconds=args.max_desfase))
    informe = "\n".join(lineas)
    print(informe)
    (args.carpeta / "resumen_analisis.md").write_text(informe + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

"""Captura SIMULTÁNEA de RadarDeTrenes y Trenalia durante unos minutos, para comparar fuentes.

Para qué
--------
Decidir con datos dos reglas de la consolidación (processing/consolidacion.py):
- ¿Cuántos trenes se "congelan" en Radar (stale), cuánto tiempo, y los tiene Trenalia en vivo?
- ¿Cuánto se equivoca la posición "de horario" de Trenalia (live: false) frente a la real de Radar?
- Cuando Radar pierde un tren unos segundos, ¿sigue su viaje en los trip updates de Renfe Data?
- Las posiciones de Renfe Data: ¿hora por tren, estado parado/en marcha, menos huecos que Radar?
Para eso hacen falta las dos fuentes capturadas a la vez y varias veces seguidas: las capturas
de la fase 1 eran de momentos distintos.

Uso (desde la raíz del repo; lo ejecuta Álvaro, el entorno de Claude no llega a estas APIs):

    uv run python scripts/capturar_comparacion.py              # 20 minutos, cada 30 s
    uv run python scripts/capturar_comparacion.py --minutos 30

Se para solo al acabar, o antes con Ctrl+C (lo ya guardado se conserva).
Después: uv run python scripts/analizar_comparacion.py data/raw/<carpeta>_comparacion

Uso responsable (ADR 0007): 7 peticiones cada 30 s, a 3 servidores distintos (Radar publica cada
20 s; Trenalia cachea 15 s; Renfe publica cada 15-30 s; a Renfe van 4, una cada ~7 s),
ETag/If-None-Match (304 = sin cambios, no se guarda), User-Agent con el repo y espera ante 429.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parents[1]
RADAR = "https://radardetrenes.com/api/v1"
TRENALIA = "https://trenalia.org/api/v1"
RENFE = "https://gtfsrt.renfe.com"
CABECERAS = {"User-Agent": "ccf-master-ia/0.1 (+https://github.com/VaroLG/Centro-de-control-ferroviario-agentico)"}

# (nombre del archivo, URL base, ruta, parámetros). El nombre sigue el formato de data/raw/.
ENDPOINTS = [
    ("radar_fleet_type-ld", RADAR, "/fleet", {"type": "ld"}),
    ("radar_fleet_type-commuter", RADAR, "/fleet", {"type": "commuter"}),
    ("trenalia_trains", TRENALIA, "/trains", {"limit": 500}),
    # Renfe Data (fuente original): ¿sigue un viaje en servicio cuando Radar lo pierde un momento?
    # Publican cada 30 s (LD) y 20 s (Cercanías): nuestras rondas de 30 s respetan su ritmo.
    ("renfe_trip_updates_LD", RENFE, "/trip_updates_LD.json", {}),
    ("renfe_trip_updates", RENFE, "/trip_updates.json", {}),
    # Posiciones de Renfe Data (CC BY 4.0): ¿da hora por tren y estado parado/en marcha? ¿parpadea
    # menos que Radar? Publican cada 15 s (LD) y 20 s (Cercanías).
    ("renfe_vehicle_positions_LD", RENFE, "/vehicle_positions_LD.json", {}),
    ("renfe_vehicle_positions", RENFE, "/vehicle_positions.json", {}),
]


def pedir(cliente: httpx.Client, base: str, ruta: str, params: dict, etag: str | None) -> httpx.Response:
    """GET condicional. Si el servidor responde 429 (demasiadas peticiones), espera y reintenta una vez."""
    cabeceras = {"If-None-Match": etag} if etag else {}
    r = cliente.get(f"{base}{ruta}", params=params, headers=cabeceras)
    if r.status_code == 429:
        espera = int(r.headers.get("Retry-After", "30"))
        print(f"  429 en {ruta}: espero {espera} s como pide el servidor")
        time.sleep(espera)
        r = cliente.get(f"{base}{ruta}", params=params, headers=cabeceras)
    return r


def resumen(nombre: str, datos: dict) -> str:
    """Una cifra rápida por respuesta, para ver en pantalla que todo va bien."""
    if nombre.startswith("renfe"):
        return f"{len(datos.get('entity', []))} viajes"
    trenes = datos.get("trains", [])
    if nombre.startswith("radar"):
        return f"{len(trenes)} trenes ({sum(bool(t.get('stale')) for t in trenes)} congelados)"
    return f"{len(trenes)} trenes ({sum(bool(t.get('live')) for t in trenes)} en vivo)"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--minutos", type=float, default=20, help="duración total (por defecto 20)")
    parser.add_argument("--intervalo", type=float, default=30, help="segundos entre rondas (mínimo 20)")
    args = parser.parse_args()
    intervalo = max(args.intervalo, 20)  # nunca más rápido de lo que Radar publica

    carpeta = RAIZ / "data" / "raw" / (datetime.now().strftime("%Y-%m-%d_%H%M") + "_comparacion")
    carpeta.mkdir(parents=True, exist_ok=True)
    print(f"Guardando en {carpeta.relative_to(RAIZ)} durante {args.minutos:g} min, cada {intervalo:g} s. Ctrl+C para parar.")

    etags: dict[str, str] = {}
    fin = time.monotonic() + args.minutos * 60  # reloj monotónico: no le afectan cambios de hora
    ronda = 0
    with httpx.Client(headers=CABECERAS, timeout=20, follow_redirects=True) as cliente:
        try:
            while time.monotonic() < fin:
                inicio_ronda = time.monotonic()
                ronda += 1
                sello = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
                print(f"[{datetime.now():%H:%M:%S}] ronda {ronda}")
                for nombre, base, ruta, params in ENDPOINTS:
                    try:
                        r = pedir(cliente, base, ruta, params, etags.get(nombre))
                    except httpx.HTTPError as error:  # red caída, timeout...: se anota y se sigue
                        print(f"  {nombre}: error de red ({error.__class__.__name__}), sigo")
                        continue
                    if r.status_code == 304:
                        print(f"  {nombre}: sin cambios (304)")
                        continue
                    if r.status_code != 200:
                        print(f"  {nombre}: HTTP {r.status_code}, sigo")
                        continue
                    if "ETag" in r.headers:
                        etags[nombre] = r.headers["ETag"]
                    datos = r.json()
                    (carpeta / f"{nombre}_{sello}.json").write_text(
                        json.dumps(datos, ensure_ascii=False), encoding="utf-8"
                    )
                    print(f"  {nombre}: {resumen(nombre, datos)}")
                # Espera hasta completar el intervalo (descontando lo que tardaron las peticiones).
                time.sleep(max(0.0, intervalo - (time.monotonic() - inicio_ronda)))
        except KeyboardInterrupt:
            print("\nParado a mano.")

    n = len(list(carpeta.glob("*.json")))
    print(f"Hecho: {ronda} rondas, {n} archivos en {carpeta.relative_to(RAIZ)}")
    print(f"Siguiente: uv run python scripts/analizar_comparacion.py {carpeta.relative_to(RAIZ).as_posix()}")


if __name__ == "__main__":
    main()

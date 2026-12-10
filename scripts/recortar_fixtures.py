"""Recorta respuestas reales de data/raw/ y las guarda como fixtures de test en tests/fixtures/.

Por qué existe este script
--------------------------
- data/raw/ está en .gitignore (pesa megas y crece en cada captura), así que GitHub Actions no lo ve.
- Los tests necesitan respuestas REALES (no inventadas) para comprobar que los modelos aguantan
  lo que de verdad mandan las APIs.
- Solución: guardar en git una muestra pequeña de cada respuesta, elegida a propósito para que
  incluya los "casos raros" (campos que faltan, valores nulos, mayúsculas distintas...).

Es reproducible: si mañana capturamos datos nuevos con otro caso raro, se añade aquí una regla
y se vuelve a ejecutar:

    uv run python scripts/recortar_fixtures.py

Solo usa la librería estándar (json, pathlib): no depende del paquete ccf.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
RAW = RAIZ / "data" / "raw"
DESTINO = RAIZ / "tests" / "fixtures"

# Un "caso" es una función que recibe un elemento (un tren, una estación...) y dice si es del tipo
# que queremos asegurar en la muestra. Ej.: lambda t: "originName" not in t  -> tren sin nombre de origen.
Caso = Callable[[dict], bool]


def muestra(elementos: list[dict], casos: list[Caso], n_normales: int = 8) -> list[dict]:
    """Elige una muestra pequeña que garantiza al menos un ejemplo de cada caso raro.

    1. Para cada caso, coge el PRIMER elemento que lo cumple (si existe alguno).
    2. Completa con los primeros `n_normales` elementos que aún no se hayan elegido.
    Se conserva el orden original y no se repiten elementos.
    """
    elegidos: list[int] = []  # guardamos índices para no duplicar y mantener el orden
    for caso in casos:
        for i, e in enumerate(elementos):
            if caso(e):
                if i not in elegidos:
                    elegidos.append(i)
                break  # basta con un ejemplo de cada caso
    for i in range(len(elementos)):
        if len(elegidos) >= len(casos) + n_normales:
            break
        if i not in elegidos:
            elegidos.append(i)
    return [elementos[i] for i in sorted(elegidos)]


def leer(ruta_relativa: str) -> dict:
    """Lee un JSON de data/raw/ admitiendo un comodín (*) en el nombre (el sello de hora cambia)."""
    coincidencias = sorted(RAW.glob(ruta_relativa))
    if not coincidencias:
        raise FileNotFoundError(f"No hay ningún archivo que encaje con data/raw/{ruta_relativa}")
    return json.loads(coincidencias[0].read_text(encoding="utf-8"))


def recortar(origen: str, destino: str, clave_lista: str, casos: list[Caso], n_normales: int = 8) -> None:
    """Recorta la lista `clave_lista` de una respuesta y guarda el resultado con el MISMO sobre.

    El "sobre" (envelope) son los campos que rodean a la lista: count, updatedAt, generatedAt...
    Se mantienen porque los modelos también los validan (p. ej. updatedAt es la versión de la flota).
    """
    datos = leer(origen)
    original = datos[clave_lista]
    datos[clave_lista] = muestra(original, casos, n_normales)
    # Ojo: dejamos `count` tal cual venía (el total real) -> el test no debe exigir count == len(lista).
    ruta = DESTINO / destino
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{destino:42s} {len(original):4d} -> {len(datos[clave_lista]):3d} elementos")


def main() -> None:
    DESTINO.mkdir(parents=True, exist_ok=True)

    # --- RadarDeTrenes: flota de larga/media distancia -------------------------------------
    recortar(
        "2026-12-02_1040/radar_fleet_type-ld_*.json", "radar_flota_ld.json", "trains",
        casos=[
            lambda t: t.get("stale") is True,          # posición sin actualizar (marca 'obsoleto')
            lambda t: "speedKmh" in t,                 # con velocidad...
            lambda t: "speedKmh" not in t,             # ...y sin ella (solo 80 de 131 la traen)
            lambda t: t.get("productCategory") == "AV",
        ],
    )
    # --- RadarDeTrenes: flota de Cercanías ----------------------------------------------
    recortar(
        "2026-12-02_1040/radar_fleet_type-commuter_*.json", "radar_flota_cercanias.json", "trains",
        casos=[
            lambda t: "originName" not in t,           # falta el nombre de origen (8 de 279)
            lambda t: "destinationName" not in t,      # falta el nombre de destino (1 de 279)
            lambda t: "nextPlatform" in t,
            lambda t: "progress" not in t,
        ],
    )
    # --- RadarDeTrenes: catálogo de estaciones --------------------------------------------
    recortar(
        "2026-12-02_punta/radar_stations_2*.json", "radar_estaciones.json", "stations",
        casos=[
            lambda e: e["code"] < 10000,               # código de 4 cifras -> hay que rellenar a "04040"
            lambda e: "serviceLevel" not in e,
            lambda e: "province" not in e,
            lambda e: e.get("isCommuter") is True,
        ],
    )
    # --- RadarDeTrenes: paradas de un tren (de aquí salen fecha_salida y el recorrido) --------
    # Son pequeñas (≤ 20 paradas): se copian enteras, sin recortar.
    # 2026-12-10: Radar dejó de dar la llegada del origen y la salida del destino ("normal"), y hay
    # trenes sin ninguna hora prevista ("origen_sin_horas"). La captura del 2026-12-02 las tenía todas.
    for origen, destino in [
        ("2026-12-02_punta/radar_trains_*_stops_*.json", "radar_paradas_tren.json"),
        ("2026-12-10_stops/radar_stops_normal_*.json", "radar_paradas_tren_2026-12-10.json"),
        ("2026-12-10_stops/radar_stops_origen_sin_horas_*.json", "radar_paradas_origen_sin_horas.json"),
    ]:
        (DESTINO / destino).write_text(
            json.dumps(leer(origen), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"{destino:42s} copiado entero")

    # --- Trenalia: trenes ----------------------------------------------------------------
    recortar(
        "2026-12-02_punta/trenalia_trains_*.json", "trenalia_trenes.json", "trains",
        casos=[
            lambda t: t.get("delay") is None,          # sin retraso conocido (100 de 246)
            lambda t: t.get("company") == "RENFE",     # mayúsculas -> normalizar a "Renfe"
            lambda t: t.get("company") == "Ouigo",     # operador que Radar no tiene
            lambda t: t.get("speedKmh") is None,
            lambda t: "advisory" in t,                 # campo extra: debe ignorarse sin romper
        ],
    )
    # --- Trenalia: incidencias -------------------------------------------------------------
    recortar(
        "2026-12-02_punta/trenalia_incidents_2*.json", "trenalia_incidencias.json", "incidents",
        casos=[
            lambda i: "start" not in i,                # sin inicio (avisos con pubDate)
            lambda i: "line" in i,
            lambda i: i.get("level") == "afecta",
            lambda i: i.get("level") == "aviso",
        ],
    )
    # --- Trenalia: avisos de servicio ------------------------------------------------------
    recortar(
        "2026-12-02_punta/trenalia_service-alerts_*.json", "trenalia_avisos_servicio.json", "alerts",
        casos=[
            lambda a: bool(a.get("stations")),         # estaciones afectadas (vienen como objetos)
            lambda a: bool(a.get("trains")),           # trenes afectados (con código 'matched')
            lambda a: a.get("url") is not None,
            lambda a: a.get("severity") == 3,
            lambda a: "fromDay" in (a.get("period") or {}),
        ],
    )

    # --- Renfe Data: trip updates (cancelaciones) ------------------------------------------
    def estado(e: dict) -> str | None:
        return e.get("tripUpdate", {}).get("trip", {}).get("scheduleRelationship")

    recortar(
        "*_renfe/renfe_trip_updates_LD_*.json", "renfe_trip_updates_ld.json", "entity",
        casos=[
            estado_es("CANCELED", estado),
            lambda e: estado(e) == "ADDED",            # tripId especial sin guiones en la fecha
        ],
        n_normales=5,
    )
    # Para LD guardamos TODAS las cancelaciones (son pocas y son justo lo que probamos).
    _anadir_todas("renfe_trip_updates_ld.json", "*_renfe/renfe_trip_updates_LD_*.json", estado)

    recortar(
        "*_renfe/renfe_trip_updates_2*.json", "renfe_trip_updates_cercanias.json", "entity",
        casos=[
            lambda e: "vehicle" in e.get("tripUpdate", {}),
            lambda e: "vehicle" not in e.get("tripUpdate", {}),
        ],
        n_normales=5,
    )
    _anadir_todas("renfe_trip_updates_cercanias.json", "*_renfe/renfe_trip_updates_2*.json", estado)


def estado_es(valor: str, estado: Callable[[dict], str | None]) -> Caso:
    """Fábrica de casos: devuelve una función que comprueba el scheduleRelationship."""
    return lambda e: estado(e) == valor


def _anadir_todas(destino: str, origen: str, estado: Callable[[dict], str | None]) -> None:
    """Añade al fixture todas las entidades CANCELED del original que aún no estén."""
    ruta = DESTINO / destino
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    ids = {e["id"] for e in datos["entity"]}
    canceladas = [e for e in leer(origen)["entity"] if estado(e) == "CANCELED" and e["id"] not in ids]
    datos["entity"].extend(canceladas)
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    total = sum(estado(e) == "CANCELED" for e in datos["entity"])
    print(f"{'':42s} + todas las cancelaciones -> {total} CANCELED en {destino}")


if __name__ == "__main__":
    main()

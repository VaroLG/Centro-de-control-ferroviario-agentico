"""¿Cuánto tarda Radar en soltar un Cercanías que ya está parado en su destino? Justifica T2 (2026-12-11).

    uv run python scripts/medir_en_destino.py                 # data/ccf.db
    uv run python scripts/medir_en_destino.py --db otra.db

Mira los `desaparece` de Cercanías del histórico (eventos_retraso) que ocurrieron parados en una estación
(última = próxima) y mide desde el PRIMER evento del tren en esa estación hasta que desaparece. Es una cota
inferior del tiempo parado (solo hay eventos al aparecer o al cambiar el retraso).

Resultado del 2026-12-11 (histórico desde el 02-12, 1157 casos): mediana 2 min, p90 10 min, p95 21 min, p99 9 h;
el 3 % pasaba más de 30 min. Esa cola es la que el agente contaba entre los que "llegan" a la estación. De ahí
la regla: en cuanto Radar lo da en su destino, se cierra (desaparicion.en_destino).
"""

from __future__ import annotations

import argparse
import sqlite3
from datetime import datetime

# Para cada desaparece "parado en una estación", el primer evento del mismo tren en esa misma estación.
CONSULTA = """
select d.ts, (select min(e.ts) from eventos_retraso e
              where e.tren_id = d.tren_id and e.ultima_estacion_codigo = d.ultima_estacion_codigo
                and e.proxima_estacion_codigo = d.proxima_estacion_codigo)
from eventos_retraso d
where d.tipo = 'desaparece' and d.segmento = 'cercanias' and d.ultima_estacion_codigo = d.proxima_estacion_codigo
"""


def minutos_parados(con: sqlite3.Connection) -> list[float]:
    """Minutos (ordenados) entre llegar a la estación y desaparecer, uno por tren."""
    filas = con.execute(CONSULTA).fetchall()
    return sorted(
        (datetime.fromisoformat(fin) - datetime.fromisoformat(inicio)).total_seconds() / 60
        for fin, inicio in filas
        if inicio is not None
    )


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--db", default="data/ccf.db")
    args = p.parse_args(argv)
    # Solo lectura: el sondeo puede estar escribiendo a la vez.
    m = minutos_parados(sqlite3.connect(f"file:{args.db}?mode=ro", uri=True))
    if not m:
        print("Sin casos en el histórico.")
        return
    n = len(m)
    print(f"{n} Cercanías desaparecidos parados en una estación")
    for p_ in (50, 75, 90, 95, 99):
        print(f"  p{p_}: {m[min(n - 1, n * p_ // 100)]:.1f} min")
    for u in (10, 30, 60):
        k = sum(x > u for x in m)
        print(f"  > {u} min: {k} ({k / n:.0%})")


if __name__ == "__main__":
    main()

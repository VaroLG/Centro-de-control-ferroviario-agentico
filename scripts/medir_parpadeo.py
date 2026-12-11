"""¿Cuántos cierres "llegó a destino" son falsos (el tren vuelve)? Justifica el margen de la regla D (2026-12-11).

    uv run python scripts/medir_parpadeo.py                 # data/ccf.db
    uv run python scripts/medir_parpadeo.py --db otra.db

Para cada `desaparece` con motivo llego_a_destino del histórico, mira si el MISMO tren (mismo id) vuelve a aparecer
y cuánto tarda. Uno que vuelve era un parpadeo de la fuente: el cierre fue falso y dejó un desaparece/aparece.

Resultado del 2026-12-11 (histórico desde el 02-12): 5951 cierres; volvieron 696 (12 %): la mitad en ≤ 18 s;
en ≤ 1 min 448, ≤ 2 min 516, ≤ 5 min 598. Decisión (Álvaro): esperar los 5 min de la regla general también a
los que llegaban a destino (desaparicion.ha_desaparecido).
"""

from __future__ import annotations

import argparse
import sqlite3
from datetime import datetime

# Para cada cierre por destino, la primera reaparición posterior del mismo tren (NULL si no volvió).
CONSULTA = """
select d.ts, (select min(a.ts) from eventos_retraso a where a.tren_id = d.tren_id and a.tipo = 'aparece' and a.ts > d.ts)
from eventos_retraso d
where d.tipo = 'desaparece' and d.motivo = 'llego_a_destino'
"""


def reapariciones(con: sqlite3.Connection) -> tuple[int, list[float]]:
    """(cierres por destino, segundos hasta volver de los que volvieron, ordenados)."""
    filas = con.execute(CONSULTA).fetchall()
    vuelven = sorted(
        (datetime.fromisoformat(a) - datetime.fromisoformat(d)).total_seconds() for d, a in filas if a is not None
    )
    return len(filas), vuelven


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--db", default="data/ccf.db")
    args = p.parse_args(argv)
    cierres, vuelven = reapariciones(sqlite3.connect(f"file:{args.db}?mode=ro", uri=True))  # solo lectura
    if not vuelven:
        print(f"{cierres} cierres por destino; ninguno volvió.")
        return
    print(f"{cierres} cierres por destino; volvieron {len(vuelven)} ({len(vuelven) / cierres:.0%})")
    print(f"  mediana hasta volver: {vuelven[len(vuelven) // 2]:.0f} s")
    for u in (30, 60, 120, 300):
        k = sum(x <= u for x in vuelven)
        print(f"  vuelven en ≤ {u} s: {k} ({k / len(vuelven):.0%} de los que vuelven)")


if __name__ == "__main__":
    main()

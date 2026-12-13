"""Test de scripts/medir_vaiven.py: la medición del vaivén de última/próxima estación (2026-12-11)."""

import importlib.util
from datetime import datetime, timedelta
from pathlib import Path

spec = importlib.util.spec_from_file_location("medir_vaiven", Path("scripts/medir_vaiven.py"))
medir = importlib.util.module_from_spec(spec)
spec.loader.exec_module(medir)

T0 = datetime(2026, 12, 11, 13, 49)


def serie(*pares):
    """Un par cada 20 s (lo que tarda una vuelta del sondeo)."""
    return [(T0 + timedelta(seconds=20 * i), p) for i, p in enumerate(pares)]


def test_cuenta_el_salto_atras_y_cuanto_dura():
    # 75329 a las 13:49 UTC: última Príncipe Pío → vuelve a Aravaca → otra vez Príncipe Pío a los 20 s. El regreso no es otro salto.
    adelante, atras = ("10000", "18005"), ("10001", "10000")
    assert medir.saltos_atras(serie(atras, adelante, atras, adelante)) == [20.0]


def test_avanzar_repetir_o_faltar_el_par_no_es_salto():
    assert medir.saltos_atras(serie(("A", "B"), ("A", "B"), ("B", "C"), (None, None), ("C", "D"))) == []


def test_salto_sin_regreso_queda_sin_duracion():
    assert medir.saltos_atras(serie(("A", "B"), ("B", "C"), ("A", "B"))) == [None]


def test_series_de_la_base_entre_desde_y_hasta():
    """--hasta (2026-12-13): para comparar periodos. El filtro entró en el repo el 11 a las 16:11 UTC, pero el sondeo
    de entonces llevaba en marcha desde las 12:50 y no lo cargó hasta reiniciarse el 13: sin poner un final al
    periodo, "desde el 11" mezclaba días sin filtro y días con filtro."""
    import sqlite3

    con = sqlite3.connect(":memory:")
    con.execute("create table eventos_retraso (tren_id, ts, segmento, ultima_estacion_codigo, proxima_estacion_codigo)")
    con.executemany("insert into eventos_retraso values (?, ?, ?, 'A', 'B')", [
        ("c1", "2026-12-12 10:00:00", "cercanias"),
        ("c1", "2026-12-13 10:00:00", "cercanias"),  # == hasta: fuera (intervalo [desde, hasta), como los días)
        ("c2", "2026-12-12 11:00:00", "cercanias"),
        ("l1", "2026-12-12 10:00:00", "ld"),  # otro segmento: fuera
    ])
    series = medir.series_base(con, "cercanias", "2026-12-12", "2026-12-13")
    assert {tren: [str(ts) for ts, _ in s] for tren, s in series.items()} == {
        "c1": ["2026-12-12 10:00:00"], "c2": ["2026-12-12 11:00:00"],
    }
    assert len(medir.series_base(con, "cercanias", "2026-12-12")["c1"]) == 2  # sin hasta: hasta el final

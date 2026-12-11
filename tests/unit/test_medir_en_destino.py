"""Test de scripts/medir_en_destino.py: la medición que justifica T2 (Cercanías parados en su destino)."""

import importlib.util
import sqlite3
from pathlib import Path

spec = importlib.util.spec_from_file_location("medir_en_destino", Path("scripts/medir_en_destino.py"))
medir = importlib.util.module_from_spec(spec)
spec.loader.exec_module(medir)


def test_mide_desde_el_primer_evento_en_la_estacion_hasta_desaparecer():
    con = sqlite3.connect(":memory:")
    con.execute(
        "create table eventos_retraso (tren_id, segmento, tipo, ts, ultima_estacion_codigo, proxima_estacion_codigo)"
    )
    con.executemany(
        "insert into eventos_retraso values (?, ?, ?, ?, ?, ?)",
        [
            # A: llega a 71801 a las 10:00, sube el retraso a las 10:20, desaparece a las 10:30 -> 30 min
            ("A", "cercanias", "cambio_retraso", "2026-12-11 09:50:00", "70100", "71801"),
            ("A", "cercanias", "cambio_retraso", "2026-12-11 10:00:00", "71801", "71801"),
            ("A", "cercanias", "cambio_retraso", "2026-12-11 10:20:00", "71801", "71801"),
            ("A", "cercanias", "desaparece", "2026-12-11 10:30:00", "71801", "71801"),
            # B: desaparece a mitad de trayecto (última != próxima) -> no cuenta
            ("B", "cercanias", "desaparece", "2026-12-11 10:30:00", "70100", "71801"),
            # C: LD -> no cuenta (T2 es solo Cercanías)
            ("C", "ld", "desaparece", "2026-12-11 10:30:00", "71801", "71801"),
        ],
    )
    assert medir.minutos_parados(con) == [30.0]

"""Test de scripts/medir_parpadeo.py: la medición que justifica esperar 5 min también a los que llegan a destino."""

import importlib.util
import sqlite3
from pathlib import Path

spec = importlib.util.spec_from_file_location("medir_parpadeo", Path("scripts/medir_parpadeo.py"))
medir = importlib.util.module_from_spec(spec)
spec.loader.exec_module(medir)


def test_cuenta_los_cierres_por_destino_y_cuanto_tardan_en_volver():
    con = sqlite3.connect(":memory:")
    con.execute("create table eventos_retraso (tren_id, tipo, motivo, ts)")
    con.executemany(
        "insert into eventos_retraso values (?, ?, ?, ?)",
        [
            ("A", "desaparece", "llego_a_destino", "2026-12-11 10:00:00"),  # parpadeo: vuelve a los 18 s
            ("A", "aparece", None, "2026-12-11 10:00:18"),
            ("B", "desaparece", "llego_a_destino", "2026-12-11 10:00:00"),  # llegó de verdad: no vuelve
            ("C", "desaparece", "sin_senal", "2026-12-11 10:00:00"),  # otro motivo: no cuenta
            ("C", "aparece", None, "2026-12-11 10:00:05"),
        ],
    )
    assert medir.reapariciones(con) == (2, [18.0])

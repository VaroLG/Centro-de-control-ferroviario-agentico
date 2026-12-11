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

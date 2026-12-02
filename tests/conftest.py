"""Utilidades compartidas por todos los tests (pytest carga este archivo automáticamente).

Una "fixture" de pytest es una función que prepara algo que los tests piden por nombre en sus
argumentos. Aquí, `cargar_fixture` devuelve una función que lee un JSON de tests/fixtures/.
"""

import json
from collections.abc import Callable
from pathlib import Path

import pytest

CARPETA_FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def cargar_fixture() -> Callable[[str], dict]:
    """Uso en un test: `def test_x(cargar_fixture): datos = cargar_fixture("radar_flota_ld.json")`."""

    def _cargar(nombre: str) -> dict:
        return json.loads((CARPETA_FIXTURES / nombre).read_text(encoding="utf-8"))

    return _cargar

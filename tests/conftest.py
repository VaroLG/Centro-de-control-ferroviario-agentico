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


@pytest.fixture
def motor_memoria():
    """Motor SQLAlchemy sobre una base SQLite EN MEMORIA, vacía y nueva para cada test.

    "sqlite://" (sin ruta) = base en memoria: rapidísima y desaparece al cerrar, así cada test empieza
    limpio. Se crea con `crear_motor` para tener los mismos ajustes que en producción (claves foráneas).
    `yield` entrega el motor al test y, cuando el test termina, sigue con la limpieza (dispose).
    """
    from ccf.storage.conexion import (
        crear_motor,  # import aquí: solo lo pagan los tests que lo usan
    )

    motor = crear_motor("sqlite://")
    yield motor
    motor.dispose()

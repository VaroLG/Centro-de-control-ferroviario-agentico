"""Tests de las migraciones de Alembic (migraciones/), con SQLite en memoria.

El test clave: aplicar TODAS las migraciones a una base vacía debe dejarla exactamente como describe
storage/tablas.py. Si alguien cambia una tabla y olvida generar la migración, este test falla.
"""

from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect

from ccf.storage.tablas import metadata

RAIZ = Path(__file__).resolve().parents[2]


@pytest.fixture
def config_alembic() -> Config:
    """Configuración de Alembic sin leer alembic.ini (así no toca el logging de pytest)."""
    config = Config()
    config.set_main_option("script_location", str(RAIZ / "migraciones"))
    return config


def _migrar(config, conexion, destino: str, accion=command.upgrade) -> None:
    # env.py usa esta conexión en vez de abrir otra: así migramos la MISMA base en memoria del test.
    config.attributes["connection"] = conexion
    accion(config, destino)


def test_migraciones_dejan_la_base_igual_que_tablas(config_alembic, motor_memoria):
    with motor_memoria.begin() as con:
        _migrar(config_alembic, con, "head")
        # compare_metadata hace lo mismo que --autogenerate: lista las diferencias base <-> tablas.py.
        diferencias = compare_metadata(MigrationContext.configure(con), metadata)
    assert diferencias == []


def test_downgrade_deja_la_base_vacia(config_alembic, motor_memoria):
    with motor_memoria.begin() as con:
        _migrar(config_alembic, con, "head")
        _migrar(config_alembic, con, "base", accion=command.downgrade)
        # Solo queda la tabla interna donde Alembic anota en qué versión está la base.
        assert inspect(con).get_table_names() == ["alembic_version"]


def test_una_sola_cabeza(config_alembic):
    """Dos migraciones que parten de la misma (p. ej. de dos ramas de git) crean dos "cabezas":
    `upgrade head` dejaría de funcionar hasta fusionarlas (`alembic merge`)."""
    assert len(ScriptDirectory.from_config(config_alembic).get_heads()) == 1

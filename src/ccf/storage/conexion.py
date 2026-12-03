"""Creación del motor (engine) de SQLAlchemy.

El "motor" es el objeto que sabe conectarse a la base (URL, controlador, pool de conexiones).
Se crea UNA vez por proceso y se reutiliza; cada operación pide una conexión al motor.

SQLite necesita dos ajustes que no vienen activados por defecto y que se aplican POR CONEXIÓN
(por eso se hacen con un evento "connect", que se ejecuta cada vez que se abre una conexión nueva):
- `PRAGMA foreign_keys = ON`: sin esto, SQLite IGNORA las claves foráneas (y el ON DELETE CASCADE de
  observaciones_fuente no funcionaría). Es una peculiaridad histórica de SQLite.
- `PRAGMA journal_mode = WAL` (ADR 0006): un escritor (el bucle de sondeo) y varios lectores (API, UI)
  a la vez sin bloquearse. En una base en memoria no aplica y SQLite lo ignora sin error.
"""

from __future__ import annotations

from typing import Any

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, event

from ccf.config import url_base_datos


def _activar_ajustes_sqlite(conexion_dbapi: Any, _registro: Any) -> None:
    """Se ejecuta al abrir cada conexión SQLite (evento 'connect')."""
    cursor = conexion_dbapi.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute("PRAGMA journal_mode = WAL")
    cursor.close()


def crear_motor(url: str | None = None, **opciones: Any) -> Engine:
    """Crea el motor para `url` (por defecto, DATABASE_URL o la base local de data/).

    `opciones` se pasan tal cual a `create_engine` (p. ej. echo=True para ver el SQL generado).
    """
    motor = create_engine(url or url_base_datos(), **opciones)
    if motor.dialect.name == "sqlite":
        # event.listen(objeto, "evento", función): engancha la función al evento del motor.
        event.listen(motor, "connect", _activar_ajustes_sqlite)
    return motor


def comprobar_esquema(motor: Engine) -> None:
    """Falla con un mensaje claro si la base no está en la última migración (no migra por su cuenta).

    La usan los comandos que abren la base al arrancar (`ccf-sondeo`, `ccf-api`): mejor un error claro
    al principio que un "no such column" a mitad de una petición. Ejecutar desde la raíz del repo.
    """
    config = Config()
    config.set_main_option("script_location", "migraciones")
    cabeza = ScriptDirectory.from_config(config).get_current_head()
    with motor.connect() as con:
        actual = MigrationContext.configure(con).get_current_revision()
    if actual != cabeza:
        raise SystemExit(
            f"La base está en la migración {actual!r} y el código espera {cabeza!r}. "
            "Ejecuta primero: uv run alembic upgrade head"
        )

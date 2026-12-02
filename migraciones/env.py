"""Entorno de Alembic: se ejecuta en cada comando (`alembic upgrade`, `alembic revision`...).

Qué hace:
1. Le da a Alembic el esquema OBJETIVO (`target_metadata` = las tablas de ccf.storage.tablas).
   `--autogenerate` compara ese esquema con la base real y escribe la diferencia como migración.
2. Decide a qué base conectarse:
   - si quien llama ya trae una conexión abierta (los tests, en `config.attributes["connection"]`), esa;
   - si no, la URL de `sqlalchemy.url` (si se fijó a mano) o DATABASE_URL (ccf.config).
3. Activa el modo "batch" en SQLite: SQLite apenas sabe hacer ALTER TABLE (no puede, p. ej., cambiar
   el tipo de una columna ni añadir un CHECK). En modo batch Alembic crea una tabla nueva, copia los
   datos y renombra. En PostgreSQL no hace falta y se usan ALTER normales.
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection

from ccf.config import url_base_datos
from ccf.storage.conexion import crear_motor
from ccf.storage.tablas import metadata

config = context.config

# Logging según alembic.ini (solo si se llama desde la línea de comandos, que trae el fichero).
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = metadata


def _url() -> str:
    return config.get_main_option("sqlalchemy.url") or url_base_datos()


def _configurar(conexion: Connection) -> None:
    context.configure(
        connection=conexion,
        target_metadata=target_metadata,
        render_as_batch=conexion.dialect.name == "sqlite",
        compare_type=True,  # detecta también cambios de TIPO de columna, no solo columnas nuevas
    )


def ejecutar_offline() -> None:
    """Modo `--sql`: no se conecta; escribe el SQL por pantalla (para revisarlo o dárselo a un DBA)."""
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=_url().startswith("sqlite"),
    )
    with context.begin_transaction():
        context.run_migrations()


def ejecutar_online() -> None:
    """Modo normal: se conecta a la base y aplica las migraciones dentro de una transacción."""
    conexion_dada = config.attributes.get("connection")
    if conexion_dada is not None:
        _configurar(conexion_dada)
        with context.begin_transaction():
            context.run_migrations()
        return

    # crear_motor activa las claves foráneas y el WAL en SQLite (ver storage/conexion.py).
    motor = crear_motor(_url())
    with motor.connect() as conexion:
        _configurar(conexion)
        with context.begin_transaction():
            context.run_migrations()
    motor.dispose()


if context.is_offline_mode():
    ejecutar_offline()
else:
    ejecutar_online()

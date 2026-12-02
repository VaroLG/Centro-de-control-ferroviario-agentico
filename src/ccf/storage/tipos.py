"""Tipos de columna propios para SQLAlchemy.

Problema que resuelve `HoraUTCSQL`:
SQLite no tiene tipo fecha-hora: guarda texto. Con `DateTime(timezone=True)`, SQLAlchemy escribe
"2026-12-02 09:07:00" y al leer devuelve una hora SIN zona (naive). Nuestro dominio exige horas con
zona (`HoraUTC` en processing/modelos.py rechaza las naive), así que leer de la base rompería los modelos.
PostgreSQL sí tiene `timestamptz`, pero devuelve las horas en la zona de la sesión (no siempre UTC).

Solución: un TypeDecorator, un "adaptador" que envuelve un tipo existente y transforma el valor
al escribir (process_bind_param) y al leer (process_result_value). Así la regla "siempre UTC y con zona"
se cumple igual en SQLite y en PostgreSQL, y el resto del código no tiene que acordarse.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import DateTime
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator


class HoraUTCSQL(TypeDecorator[datetime]):
    """Columna de fecha-hora que guarda y devuelve SIEMPRE horas UTC con zona."""

    # Tipo real de la columna en la base. timezone=True -> `timestamptz` en PostgreSQL.
    impl = DateTime(timezone=True)
    # Le dice a SQLAlchemy que puede cachear las sentencias que usan este tipo (no depende de estado).
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        """Python -> base. Rechaza horas sin zona: guardarlas sería adivinar si eran de Madrid o UTC."""
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError(
                f"hora sin zona: {value!r}. Todas las horas deben llevar zona (UTC)."
            )
        utc = value.astimezone(UTC)
        if dialect.name == "sqlite":
            # SQLite guarda texto: le damos la hora UTC sin zona (el tipo ya "sabe" que es UTC).
            return utc.replace(tzinfo=None)
        return utc

    def process_result_value(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        """Base -> Python. Devuelve siempre una hora UTC con zona."""
        if value is None:
            return None
        if value.tzinfo is None:
            # Caso SQLite: lo que se guardó era UTC (ver arriba); solo le volvemos a poner la etiqueta.
            return value.replace(tzinfo=UTC)
        # Caso PostgreSQL: llega con la zona de la sesión; la pasamos a UTC (mismo instante).
        return value.astimezone(UTC)

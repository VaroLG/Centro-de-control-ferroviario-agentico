"""Persistencia: estado actual e histórico de la red (ADR 0006: SQLAlchemy Core + SQLite, PostgreSQL más adelante).

- tipos.py    -> tipos de columna propios (hora UTC que no pierde la zona en SQLite).
- tablas.py   -> definición de las tablas (SQLAlchemy Core), una por modelo de dominio.
- conexion.py -> creación del motor (engine) con los ajustes de SQLite (claves foráneas, WAL).
- repositorio.py -> modelo <-> fila, upsert genérico, leer trenes y aplicar el plan de un sondeo.
Migraciones del esquema: Alembic, en migraciones/ (raíz del repo).
"""

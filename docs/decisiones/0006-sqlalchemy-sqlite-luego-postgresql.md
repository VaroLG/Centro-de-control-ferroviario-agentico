# 0006 — Almacenamiento: SQLAlchemy + SQLite, PostgreSQL más adelante
Fecha: 2026-12-02 · Estado: aceptada · Modificada por: ADR 0014 (PostgreSQL descartado)

## Contexto
A futuro habrá varios procesos usando la base a la vez (ingesta, API, detección), Docker (fase 9) y
Grafana (fase 8), donde PostgreSQL encaja mejor. En la fase 2 prima la simplicidad.

## Decisión
SQLAlchemy como capa de acceso; SQLite en desarrollo y tests; PostgreSQL al contenerizar (fase 9),
cambiando `DATABASE_URL`. Migraciones de esquema con Alembic.

> **2026-12-14 · PostgreSQL descartado (ADR 0014).** En la fase 9 la base sigue siendo SQLite, en un volumen de
> Docker: con un solo escritor y una sola máquina con disco, PostgreSQL no aporta nada. Haría falta en plataformas
> sin disco persistente o con varias réplicas de la API. El resto de esta decisión sigue vigente.

## Consecuencias
- No usar funciones exclusivas de SQLite; percentiles y agregados en pandas.
- SQLite en modo WAL (un escritor, varios lectores).
- Histórico ligero: guardar cambios y retrasos por estación, no cada instantánea.
- PostgreSQL es software libre (licencia PostgreSQL): sin coste.

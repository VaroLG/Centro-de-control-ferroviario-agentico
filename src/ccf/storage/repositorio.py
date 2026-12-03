"""Lectura y escritura de la base. Solo SQL: las reglas (qué escribir) viven en processing/.

Un "repositorio" es la única puerta a la base: el resto del programa le pasa modelos de dominio
y recibe modelos de dominio, sin ver filas ni SQL.

Transacciones (decidido 2026-12-02: UNA por sondeo)
---------------------------------------------------
Estas funciones reciben una `Connection` y NO abren ni confirman transacciones: lo hace quien
llama, una vez por sondeo, así:

    with motor.begin() as con:          # empieza la transacción
        anteriores = leer_trenes(con)
        plan = calcular_cambios(anteriores, presentes, ahora=...)
        aplicar_plan(con, plan)
                                         # al salir sin error: COMMIT (todo queda guardado)
                                         # si hay una excepción: ROLLBACK (no queda nada a medias)

Así nunca queda un tren actualizado sin su evento, y la API o la UI (otros procesos, modo WAL)
ven siempre un sondeo completo.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, TypeVar

from pydantic import BaseModel
from sqlalchemy import Connection, Table, delete, insert, or_, select
from sqlalchemy.dialects import postgresql, sqlite

from ccf.detection.modelos import UMBRALES_POR_DEFECTO, Alerta, ReferenciaRetraso, UmbralesAlerta
from ccf.detection.referencia import Referencias
from ccf.processing.eventos import PlanCambios
from ccf.processing.modelos import Cancelacion, Incidencia, Tren
from ccf.storage import tablas

M = TypeVar("M", bound=BaseModel)

# =====================================================================================
# Modelo <-> fila
# =====================================================================================


def a_fila(modelo: BaseModel) -> dict[str, Any]:
    """Modelo -> dict listo para insertar (incluye los campos calculados, como `Tren.id`).

    Un `id` vacío (None) NO se manda: es el autoincremental de eventos_retraso y lo pone la base.
    (En SQLite mandar NULL funcionaría, pero en PostgreSQL un NULL explícito en la clave falla.)
    """
    fila = modelo.model_dump()
    if fila.get("id", "") is None:
        del fila["id"]
    return fila


def de_fila(clase: type[M], fila: Any) -> M:
    """Fila leída -> modelo validado. Los campos calculados no se pasan: el modelo los recalcula
    (y con extra="forbid" pasarlos sería un error)."""
    datos = {
        k: v for k, v in fila._mapping.items() if k not in clase.model_computed_fields
    }
    return clase.model_validate(datos)


# =====================================================================================
# Upsert genérico
# =====================================================================================


def _insert_del_dialecto(con: Connection, tabla: Table) -> Any:
    """INSERT con soporte de ON CONFLICT. Existe en SQLite y en PostgreSQL con la MISMA forma,
    pero cada uno en su módulo: elegimos según la base a la que estamos conectados."""
    if con.dialect.name == "sqlite":
        return sqlite.insert(tabla)
    if con.dialect.name == "postgresql":
        return postgresql.insert(tabla)
    raise NotImplementedError(f"upsert no soportado en {con.dialect.name}")


def upsert(
    con: Connection,
    tabla: Table,
    modelos: Iterable[BaseModel],
    *,
    no_actualizar: Sequence[str] = (),
) -> int:
    """Inserta cada fila o, si su clave primaria ya existe, la actualiza. Devuelve cuántas filas.

    SQL generado (SQLite y PostgreSQL):
        INSERT INTO trenes (...) VALUES (...)
        ON CONFLICT (id) DO UPDATE SET retraso_min = excluded.retraso_min, ...
    `excluded` es la fila que se intentaba insertar. `no_actualizar`: columnas que se quedan con el
    valor ya guardado (p. ej. `primera_vez_vista` de una cancelación).
    """
    filas = [a_fila(m) for m in modelos]
    if not filas:
        return 0  # un INSERT sin filas es un error en SQL
    clave = [c.name for c in tabla.primary_key.columns]
    stmt = _insert_del_dialecto(con, tabla)
    actualizar = {
        c.name: stmt.excluded[c.name]
        for c in tabla.columns
        if c.name not in clave and c.name not in no_actualizar
    }
    stmt = stmt.on_conflict_do_update(index_elements=clave, set_=actualizar)
    # Pasar una LISTA de filas = "executemany": SQLAlchemy las agrupa en lotes eficientes
    # (y respeta el límite de parámetros por sentencia de SQLite).
    con.execute(stmt, filas)
    return len(filas)


# =====================================================================================
# Trenes y eventos
# =====================================================================================


def leer_trenes(con: Connection) -> dict[str, Tren]:
    """Estado actual guardado: {id: Tren}. Es el `anteriores` de processing.eventos.calcular_cambios."""
    return {
        t.id: t for t in (de_fila(Tren, f) for f in con.execute(select(tablas.trenes)))
    }


def aplicar_plan(con: Connection, plan: PlanCambios) -> None:
    """Escribe el plan de un sondeo. Debe llamarse dentro de una transacción (ver docstring del módulo)."""
    upsert(con, tablas.trenes, plan.trenes)
    if plan.ids_a_borrar:
        # Las observaciones de esos trenes se borran solas (ON DELETE CASCADE); sus eventos se quedan.
        con.execute(
            delete(tablas.trenes).where(tablas.trenes.c.id.in_(plan.ids_a_borrar))
        )
    if plan.eventos:
        con.execute(insert(tablas.eventos_retraso), [a_fila(e) for e in plan.eventos])


# =====================================================================================
# Cancelaciones e incidencias (processing/vigencia.py decide qué escribir)
# =====================================================================================


def leer_cancelaciones(
    con: Connection, ids_actuales: Iterable[str] = ()
) -> dict[str, Cancelacion]:
    """Las vigentes + las de `ids_actuales` (las que salen en el feed de esta ronda), por id.

    Las segundas hacen falta aunque ya no estén vigentes: si una vuelve a salir, hay que conservar
    su `primera_vez_vista` y su `tren_id`. No se lee todo el histórico (crece cada día).
    """
    c = tablas.cancelaciones.c
    ids = list(ids_actuales)
    condicion = or_(c.vigente.is_(True), c.id.in_(ids)) if ids else c.vigente.is_(True)
    filas = con.execute(select(tablas.cancelaciones).where(condicion))
    return {x.id: x for x in (de_fila(Cancelacion, f) for f in filas)}


def leer_incidencias_activas(con: Connection) -> dict[str, Incidencia]:
    """Incidencias con `activa = True`, por id (las candidatas a dejar de estar activas)."""
    filas = con.execute(
        select(tablas.incidencias).where(tablas.incidencias.c.activa.is_(True))
    )
    return {x.id: x for x in (de_fila(Incidencia, f) for f in filas)}


# =====================================================================================
# Detección: referencia de retrasos y umbrales (fase 3)
# =====================================================================================


def reemplazar_referencia(con: Connection, filas: Iterable[ReferenciaRetraso]) -> int:
    """Sustituye la tabla de referencia entera (borra y vuelve a llenar). Devuelve las filas nuevas.

    Va en la transacción de quien llama: si la inserción falla, el borrado se deshace y la tabla
    anterior sigue intacta.
    """
    con.execute(delete(tablas.referencia_retraso))
    return upsert(con, tablas.referencia_retraso, filas)


def leer_referencias(con: Connection) -> Referencias:
    filas = con.execute(select(tablas.referencia_retraso))
    return Referencias(de_fila(ReferenciaRetraso, f) for f in filas)


def leer_umbrales(con: Connection) -> dict[str, UmbralesAlerta]:
    """Umbrales vigentes por segmento: los guardados y, para los que falten, los de por defecto."""
    guardados = {
        u.segmento: u
        for u in (de_fila(UmbralesAlerta, f) for f in con.execute(select(tablas.umbrales_alerta)))
    }
    return {**UMBRALES_POR_DEFECTO, **guardados}  # lo guardado pisa a lo de por defecto


def guardar_umbrales(con: Connection, umbrales: UmbralesAlerta) -> None:
    """Lo usará la API (fase 4) cuando el operador cambie los umbrales en la UI."""
    upsert(con, tablas.umbrales_alerta, [umbrales])


def leer_alertas_activas(con: Connection) -> dict[tuple[str, str], Alerta]:
    """Alertas activas por (tipo, clave): lo que el ciclo de vida necesita para fusionar."""
    filas = con.execute(select(tablas.alertas).where(tablas.alertas.c.activa))
    return {(a.tipo, a.clave): a for a in (de_fila(Alerta, f) for f in filas)}


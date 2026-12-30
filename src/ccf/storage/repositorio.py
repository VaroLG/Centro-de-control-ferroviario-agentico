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

import re
import unicodedata
from collections.abc import Iterable
from datetime import datetime
from typing import Any, Literal, TypeVar

from pydantic import BaseModel
from sqlalchemy import ColumnElement, Connection, Table, delete, func, insert, or_, select
from sqlalchemy.dialects import postgresql, sqlite

from ccf.detection.modelos import (
    ORDEN_SEVERIDAD,
    UMBRALES_POR_DEFECTO,
    Alerta,
    ReferenciaRetraso,
    Severidad,
    UmbralesAlerta,
)
from ccf.detection.referencia import Referencias
from ccf.processing.eventos import PlanCambios
from ccf.processing.modelos import (
    Cancelacion,
    Estacion,
    EstadoFuente,
    EventoRetraso,
    Incidencia,
    ObservacionFuente,
    ParadaRecorrido,
    Segmento,
    Tren,
)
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


def upsert(con: Connection, tabla: Table, modelos: Iterable[BaseModel]) -> int:
    """Inserta cada fila o, si su clave primaria ya existe, la actualiza. Devuelve cuántas filas.

    SQL generado (SQLite y PostgreSQL):
        INSERT INTO trenes (...) VALUES (...)
        ON CONFLICT (id) DO UPDATE SET retraso_min = excluded.retraso_min, ...
    `excluded` es la fila que se intentaba insertar. Se actualizan todas las columnas salvo la clave:
    lo que deba conservarse (p. ej. `primera_vez_vista`) lo decide el plan antes (processing/vigencia.py).
    """
    filas = [a_fila(m) for m in modelos]
    if not filas:
        return 0  # un INSERT sin filas es un error en SQL
    clave = [c.name for c in tabla.primary_key.columns]
    stmt = _insert_del_dialecto(con, tabla)
    actualizar = {c.name: stmt.excluded[c.name] for c in tabla.columns if c.name not in clave}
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


def borrar_historico(con: Connection, limite: datetime) -> tuple[int, int]:
    """Borra los eventos y las alertas cerradas anteriores a `limite`. Devuelve cuántos de cada.

    El archivo no encoge (haría falta VACUUM, que copia la base entera), pero SQLite reutiliza el hueco para las filas
    nuevas: por eso la base deja de crecer cuando se borra cada día lo mismo que entra.
    """
    eventos, alertas = tablas.eventos_retraso, tablas.alertas
    return (
        con.execute(delete(eventos).where(eventos.c.ts < limite)).rowcount,
        # Una alerta abierta tiene `cerrada_en` a NULL, y NULL < límite nunca se cumple: no se borra.
        con.execute(delete(alertas).where(alertas.c.cerrada_en < limite)).rowcount,
    )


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
    """Lo usa la API (`PUT /umbrales/{segmento}`) cuando el operador cambia los umbrales en la UI."""
    upsert(con, tablas.umbrales_alerta, [umbrales])


def leer_alertas_activas(con: Connection) -> dict[tuple[str, str], Alerta]:
    """Alertas activas por (tipo, clave): lo que el ciclo de vida necesita para fusionar."""
    filas = con.execute(select(tablas.alertas).where(tablas.alertas.c.activa))
    return {(a.tipo, a.clave): a for a in (de_fila(Alerta, f) for f in filas)}



# =====================================================================================
# Consultas para la API (fase 4): solo LECTURA, con filtros
# =====================================================================================
# Patrón común: se parte de un `select(tabla)` y se le van añadiendo `.where(...)` SOLO para los
# filtros que llegan. Cada `.where` encadenado se une con AND en el SQL. Así una sola función sirve
# para "todos los trenes" y para "trenes LD del núcleo 10 con ≥ 15 min".

# Estado por el que se filtran alertas e incidencias (mismo vocabulario en toda la API).
EstadoFiltro = Literal["activas", "cerradas", "todas"]


def buscar_trenes(
    con: Connection,
    *,
    segmento: Segmento | None = None,
    nucleo: str | None = None,
    retraso_min: int | None = None,
    codigo: str | None = None,
    estacion: str | None = None,
) -> list[Tren]:
    """Trenes en circulación, ordenados por id. `retraso_min`: solo los que llevan AL MENOS ese retraso.

    Es un filtro de VISTA (plan_fases §5): no tiene nada que ver con los umbrales de alerta.
    `codigo` devuelve el tren de TODAS sus fechas en circulación (el de anoche y el de hoy): elige quien pregunta.
    `estacion` = código ya normalizado (5 dígitos) de la PRÓXIMA estación (los que ya pasaron: trenes_que_pasaron_por).
    """
    c = tablas.trenes.c
    consulta = select(tablas.trenes).order_by(c.id)
    if segmento is not None:
        consulta = consulta.where(c.segmento == segmento)
    if nucleo is not None:
        consulta = consulta.where(c.nucleo == nucleo)
    if retraso_min is not None:
        # Un tren sin dato de retraso (NULL) no cumple "≥ X": en SQL, NULL >= 15 no es verdadero.
        consulta = consulta.where(c.retraso_min >= retraso_min)
    if codigo is not None:
        # Los códigos LD se guardan con ceros a la izquierda ("00622"), pero una persona dice "622".
        # zfill(5) no toca los de 5 o más cifras, así que Cercanías (siempre 5) y los LD largos quedan igual.
        consulta = consulta.where(c.codigo_tren == (codigo.zfill(5) if codigo.isdigit() else codigo))
    if estacion is not None:
        consulta = consulta.where(c.proxima_estacion_codigo == estacion)
    return [de_fila(Tren, f) for f in con.execute(consulta)]


def leer_recorrido(con: Connection, tren_id: str) -> list[ParadaRecorrido]:
    """Paradas del recorrido de un tren en orden; [] si no tiene (Cercanías, LD solo de Trenalia...)."""
    c = tablas.paradas_recorrido.c
    filas = con.execute(select(tablas.paradas_recorrido).where(c.tren_id == tren_id).order_by(c.orden))
    return [de_fila(ParadaRecorrido, f) for f in filas]


def trenes_que_pasaron_por(con: Connection, codigo: str) -> list[tuple[Tren, list[ParadaRecorrido]]]:
    """CANDIDATOS a haber pasado por la estación `codigo`, cada uno con su recorrido en orden ([] si no tiene).

    Con recorrido, si la estación está en él; sin recorrido, si es su última estación. Quién ha pasado de verdad y
    a qué hora lo decide processing/recorrido.paso_por (aquí solo se acota la búsqueda).
    """
    p, t = tablas.paradas_recorrido.c, tablas.trenes.c
    con_recorrido = select(p.tren_id).distinct()
    consulta = select(tablas.trenes).where(
        or_(
            t.id.in_(select(p.tren_id).where(p.estacion_codigo == codigo)),
            (t.ultima_estacion_codigo == codigo) & t.id.not_in(con_recorrido),
        )
    ).order_by(t.id)
    trenes = [de_fila(Tren, f) for f in con.execute(consulta)]
    recorridos: dict[str, list[ParadaRecorrido]] = {tren.id: [] for tren in trenes}
    filas = con.execute(select(tablas.paradas_recorrido).where(p.tren_id.in_(recorridos)).order_by(p.tren_id, p.orden))
    for f in filas:
        recorridos[f.tren_id].append(de_fila(ParadaRecorrido, f))
    return [(tren, recorridos[tren.id]) for tren in trenes]


def leer_tren(con: Connection, tren_id: str) -> Tren | None:
    """Un tren por su id, o None si no está en circulación."""
    fila = con.execute(select(tablas.trenes).where(tablas.trenes.c.id == tren_id)).first()
    return de_fila(Tren, fila) if fila is not None else None


def leer_observaciones(con: Connection, tren_id: str) -> list[ObservacionFuente]:
    """Lo último que dijo cada fuente sobre un tren (para comparar fuentes en el detalle)."""
    c = tablas.observaciones_fuente.c
    filas = con.execute(select(tablas.observaciones_fuente).where(c.tren_id == tren_id).order_by(c.fuente))
    return [de_fila(ObservacionFuente, f) for f in filas]


def leer_eventos(con: Connection, tren_id: str, desde: datetime | None = None) -> list[EventoRetraso]:
    """Historial de un tren (aparece, cambios de retraso, desaparece) por orden de hora; `desde` incluida.

    Sale de `eventos_retraso`, que guarda también los trenes que ya terminaron: sirve aunque el tren ya no
    esté en circulación. Un tren tiene pocas decenas de eventos (máx. medido: 35), así que no se pagina.
    """
    c = tablas.eventos_retraso.c
    consulta = select(tablas.eventos_retraso).where(c.tren_id == tren_id).order_by(c.ts, c.id)
    if desde is not None:
        consulta = consulta.where(c.ts >= desde)
    return [de_fila(EventoRetraso, f) for f in con.execute(consulta)]


def retraso_al_desaparecer(con: Connection, tren_ids: Iterable[str]) -> dict[str, int | None]:
    """{id: retraso de su ÚLTIMO `desaparece`} de los trenes dados que ya han desaparecido alguna vez.

    Lo usa el sondeo con los trenes que vuelven a aparecer, para ver si vuelven con un salto de retraso imposible
    (eventos.reaparicion_dudosa). Los ids llevan la fecha del tren, así que solo cuenta lo de ese día.
    """
    ids = list(tren_ids)
    if not ids:
        return {}
    c = tablas.eventos_retraso.c
    consulta = (
        select(c.tren_id, c.retraso_anterior_min)
        .where(c.tipo == "desaparece", c.tren_id.in_(ids))
        .order_by(c.ts, c.id)
    )
    # En orden de hora: si un tren desapareció varias veces, el diccionario se queda con la última.
    return dict(con.execute(consulta).all())


def leer_eventos_de_trenes(con: Connection, tren_ids: Iterable[str]) -> list[EventoRetraso]:
    """El historial de varios trenes, en orden de hora. Lo usa el sondeo al arrancar para recuperar lo que su memoria
    perdió al reiniciarse: reapariciones dudosas (eventos.dudosos_desde_eventos) y quietudes
    (normalizacion.quietud_desde_eventos). Son los trenes en circulación: unas pocas decenas de eventos cada uno."""
    ids = list(tren_ids)
    if not ids:
        return []
    c = tablas.eventos_retraso.c
    consulta = select(tablas.eventos_retraso).where(c.tren_id.in_(ids)).order_by(c.ts, c.id)
    return [de_fila(EventoRetraso, f) for f in con.execute(consulta)]


def _sin_tildes(texto: str) -> str:
    """'Zaragoza-Delicias' -> 'zaragoza-delicias'; 'Ávila' -> 'avila'.

    NFD separa cada letra de su tilde ("á" = "a" + tilde combinable) y luego se descartan las marcas
    (categoría Unicode "Mn"). casefold() es un lower() pensado para comparar (también "ß" -> "ss").
    """
    descompuesto = unicodedata.normalize("NFD", texto)
    return "".join(ch for ch in descompuesto if unicodedata.category(ch) != "Mn").casefold()


def _palabras(texto: str) -> list[str]:
    r"""'Madrid Pta.Atocha - Almudena' -> ['madrid', 'pta', 'atocha', 'almudena']: sin tildes, sin mayúsculas, sin signos.

    `\w+` son tramos de letras o números (en Unicode): guiones, puntos, comas y espacios solo separan palabras.
    """
    return re.findall(r"\w+", _sin_tildes(texto))


def leer_estaciones(con: Connection, *, cercanias: bool | None = None, q: str | None = None) -> list[Estacion]:
    """Catálogo de estaciones ordenado por nombre.

    `cercanias`: True/False filtra por `es_cercanias` (no por segmento: una estación puede servir a los dos).
    `q`: búsqueda por nombre o ciudad SIN distinguir tildes, mayúsculas ni signos, y con las palabras en cualquier
    orden: cada palabra de `q` debe aparecer (también a medias: "chamart") en el nombre o la ciudad. Así
    "zaragoza-delicias" o "delicias zaragoza" encuentran "Zaragoza - Delicias", y "avila" encuentra "Ávila".
    La búsqueda se hace en Python y no en SQL porque el LOWER() de SQLite solo entiende ASCII (no pasa
    "Á" a "á") y el catálogo es pequeño (unos miles de filas, ya leídas de todos modos).
    """
    c = tablas.estaciones.c
    consulta = select(tablas.estaciones).order_by(c.nombre)
    if cercanias is not None:
        consulta = consulta.where(c.es_cercanias.is_(cercanias))
    estaciones = [de_fila(Estacion, f) for f in con.execute(consulta)]
    if q:
        buscadas = _palabras(q)

        def coincide(e: Estacion) -> bool:
            texto = " ".join(_palabras(f"{e.nombre} {e.ciudad or ''}"))
            return all(p in texto for p in buscadas)

        estaciones = [e for e in estaciones if coincide(e)]
    return estaciones


def buscar_cancelaciones(con: Connection, *, codigo: str | None = None, solo_vigentes: bool = True) -> list[Cancelacion]:
    """Cancelaciones de Renfe por código de tren (con los ceros rellenados, como `buscar_trenes`), las más
    recientes primero dentro de cada código. Las de Cercanías sin cruce con Radar no tienen código: solo salen
    sin filtro de código."""
    c = tablas.cancelaciones.c
    consulta = select(tablas.cancelaciones).order_by(c.codigo_tren, c.primera_vez_vista.desc())
    if solo_vigentes:
        consulta = consulta.where(c.vigente.is_(True))
    if codigo is not None:
        consulta = consulta.where(c.codigo_tren == (codigo.zfill(5) if codigo.isdigit() else codigo))
    return [de_fila(Cancelacion, f) for f in con.execute(consulta)]


def leer_incidencias(
    con: Connection,
    *,
    estado: EstadoFiltro = "activas",
    segmento: Segmento | None = None,
    nucleo: str | None = None,
) -> list[Incidencia]:
    """Incidencias filtradas, las más recientes primero (por `primera_vez_vista`)."""
    c = tablas.incidencias.c
    consulta = select(tablas.incidencias).order_by(c.primera_vez_vista.desc(), c.id)
    if estado != "todas":
        consulta = consulta.where(c.activa.is_(estado == "activas"))
    if segmento is not None:
        consulta = consulta.where(c.segmento == segmento)
    if nucleo is not None:
        consulta = consulta.where(c.nucleo == nucleo)
    return [de_fila(Incidencia, f) for f in con.execute(consulta)]


def severidades_desde(minima: Severidad) -> list[str]:
    """'aviso' -> ['aviso', 'grave']: las severidades iguales o peores que `minima`.

    Se filtra con IN (...) porque en la base la severidad es texto: "grave" > "aviso" alfabéticamente
    sería verdad por casualidad, pero "info" > "grave" también, así que no se puede comparar texto.
    """
    return [s for s, orden in ORDEN_SEVERIDAD.items() if orden >= ORDEN_SEVERIDAD[minima]]


def buscar_alertas(
    con: Connection,
    *,
    estado: EstadoFiltro = "activas",
    segmento: Segmento | None = None,
    nucleo: str | None = None,
    tipo: str | None = None,
    severidad_min: Severidad | None = None,
    desde: datetime | None = None,
    hasta: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[Alerta]]:
    """Alertas filtradas y paginadas, las más recientes primero. Devuelve (total, página).

    - `total` cuenta TODAS las que cumplen los filtros (no solo las de la página): la UI lo necesita
      para saber cuántas páginas hay (sobre de paginación, ADR 0008).
    - `severidad_min` mira la severidad ACTUAL (la que se ve en la UI; en una cerrada, la que tenía al
      cerrarse). `severidad_max` va en la respuesta para quien quiera "la peor que llegó a tener".
    - `desde`/`hasta`: alertas que estuvieron activas en algún momento de ese intervalo (se SOLAPAN con
      él), no solo las que empezaron dentro: [primera_vez, ultima_vez] ∩ [desde, hasta] no vacío.
    - Orden: `primera_vez` descendente y, a igualdad, por id (orden total: sin él, dos páginas
      seguidas podrían repetir o saltarse filas empatadas).
    """
    c = tablas.alertas.c
    filtros = []
    if estado != "todas":
        filtros.append(c.activa.is_(estado == "activas"))
    if segmento is not None:
        filtros.append(c.segmento == segmento)
    if nucleo is not None:
        filtros.append(c.nucleo == nucleo)
    if tipo is not None:
        filtros.append(c.tipo == tipo)
    if severidad_min is not None:
        filtros.append(c.severidad.in_(severidades_desde(severidad_min)))
    if desde is not None:
        filtros.append(c.ultima_vez >= desde)
    if hasta is not None:
        filtros.append(c.primera_vez <= hasta)

    # Dos consultas con los MISMOS filtros: una cuenta y otra trae la página. Van en la misma conexión;
    # en modo WAL (y en PostgreSQL) ambas leen la misma foto si quien llama abre una transacción.
    total = con.execute(select(func.count()).select_from(tablas.alertas).where(*filtros)).scalar_one()
    pagina = con.execute(
        select(tablas.alertas)
        .where(*filtros)
        .order_by(c.primera_vez.desc(), c.id)
        .limit(limit)
        .offset(offset)
    )
    return total, [de_fila(Alerta, f) for f in pagina]


def leer_alerta(con: Connection, alerta_id: str) -> Alerta | None:
    fila = con.execute(select(tablas.alertas).where(tablas.alertas.c.id == alerta_id)).first()
    return de_fila(Alerta, fila) if fila is not None else None


def ultima_actualizacion(con: Connection) -> datetime | None:
    """Última vez que alguna fuente respondió bien (`estado_fuentes.ultimo_ok`): ¿está vivo el sondeo?

    None si nunca ha respondido ninguna (base recién creada o `ccf-sondeo` sin arrancar).
    """
    return con.execute(select(func.max(tablas.estado_fuentes.c.ultimo_ok))).scalar_one()


# --- Lecturas para las métricas del dato (fase 8, ADR 0013) -------------------------------------


def leer_estado_fuentes(con: Connection) -> list[EstadoFuente]:
    """Una fila por endpoint: su último OK, su último error, el código HTTP y la latencia."""
    return [de_fila(EstadoFuente, f) for f in con.execute(select(tablas.estado_fuentes))]


def contar_por(
    con: Connection, tabla: Table, *columnas: str, donde: ColumnElement[bool] | None = None
) -> dict[tuple[Any, ...], int]:
    """Filas de `tabla` por cada combinación de `columnas` (un GROUP BY): {(valor, ...): nº de filas}.

    El recuento lo hace la base: se trae una fila por grupo, no una por tren o por alerta.
    """
    grupos = [tabla.c[nombre] for nombre in columnas]
    consulta = select(*grupos, func.count()).group_by(*grupos)
    if donde is not None:
        consulta = consulta.where(donde)
    return {tuple(fila[:-1]): fila[-1] for fila in con.execute(consulta)}

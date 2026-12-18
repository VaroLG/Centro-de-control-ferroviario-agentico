"""Tablas de la base, definidas con SQLAlchemy Core a partir de los modelos de dominio.

Referencia campo a campo: docs/esquema_datos.md · modelos: processing/modelos.py.

Por qué Core (Table + MetaData) y no el ORM (decidido 2026-12-02):
- El "objeto" del proyecto ya existe: el modelo Pydantic, que valida. Aquí solo describimos la FORMA
  de cada tabla (columnas, claves, restricciones); no hace falta una segunda clase por entidad.
- Guardar será `insert(tabla).values([modelo.model_dump() ...])`, con upsert
  (`on_conflict_do_update`), que existe con la misma forma en SQLite y en PostgreSQL.

Regla de sincronía: cada tabla tiene EXACTAMENTE las columnas de su modelo (campos + campos
calculados como `id`). Lo comprueba un test (tests/unit/test_tablas.py): si añades un campo al
modelo y no a la tabla, falla. Después, `alembic revision --autogenerate` genera la migración.

Otras decisiones (2026-12-02):
- Listas (material, lineas, estaciones, trenes) -> columna JSON: se leen siempre con su fila.
- Valores cerrados (segmento, fuente, nivel, tipo, motivo) -> CHECK en la base, además de Pydantic:
  la base rechaza un valor erróneo aunque alguien escriba sin pasar por los modelos.
- Claves foráneas solo en observaciones_fuente -> trenes (ON DELETE CASCADE). eventos_retraso y
  cancelaciones NO la llevan: el histórico debe sobrevivir a la purga de trenes viejos y una
  cancelación puede llegar antes que su tren.
"""

from __future__ import annotations

import types
from typing import Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
)

from ccf.detection import modelos as modelos_deteccion
from ccf.processing import modelos
from ccf.storage.tipos import HoraUTCSQL

# =====================================================================================
# MetaData: el "catálogo" de todas las tablas. Alembic lo compara con la base para generar migraciones.
# =====================================================================================
# Convención de nombres para índices y restricciones. Sin ella, SQLite y PostgreSQL inventan nombres
# distintos y Alembic no puede borrar o modificar una restricción en una migración futura
# (necesita saber cómo se llama). %(...)s son huecos que SQLAlchemy rellena.
CONVENCION_NOMBRES = {
    "ix": "ix_%(column_0_label)s",  # índice:  ix_trenes_codigo_tren
    "uq": "uq_%(table_name)s_%(column_0_name)s",  # único
    "ck": "ck_%(table_name)s_%(constraint_name)s",  # CHECK:   ck_trenes_segmento
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",  # clave foránea
    "pk": "pk_%(table_name)s",  # clave primaria
}
metadata = MetaData(naming_convention=CONVENCION_NOMBRES)


# =====================================================================================
# Ayudantes: CHECK construidos desde los Literal de los modelos (una sola fuente de la verdad)
# =====================================================================================


def valores_literal(anotacion: Any) -> tuple[str, ...]:
    """Valores admitidos por un Literal, también dentro de un opcional.

    Literal["ld", "cercanias"]            -> ("ld", "cercanias")
    Literal["a", "b"] | None              -> ("a", "b")   (el None lo controla nullable=)
    """
    origen = get_origin(anotacion)
    if origen is Literal:
        return tuple(get_args(anotacion))
    if origen in (
        Union,
        types.UnionType,
    ):  # `X | None` es una unión: buscamos el Literal dentro
        valores: tuple[str, ...] = ()
        for parte in get_args(anotacion):
            if parte is not type(None):
                valores += valores_literal(parte)
        return valores
    raise TypeError(f"{anotacion!r} no es un Literal")


def _valores_campo(modelo: type[BaseModel], campo: str) -> tuple[str, ...]:
    """Valores del Literal declarado en `modelo.campo` (se leen del modelo, no se copian a mano)."""
    return valores_literal(modelo.model_fields[campo].annotation)


def check_valores(columna: str, valores: tuple[str, ...]) -> CheckConstraint:
    """CHECK `columna IN ('a', 'b')`, con nombre `ck_<tabla>_<columna>` por la convención.

    Un NULL pasa el CHECK (en SQL, NULL IN (...) no es falso): los opcionales siguen admitiendo None.
    Ojo: Alembic NO detecta cambios en un CHECK. Al añadir un valor a un Literal (p. ej. una fuente
    nueva), hay que escribir la migración a mano (borrar y recrear el CHECK).
    """
    lista = ", ".join(
        f"'{v}'" for v in valores
    )  # valores propios, nunca datos externos
    return CheckConstraint(f"{columna} IN ({lista})", name=columna)


# Abreviaturas para que las tablas se lean como el esquema: obligatoria (NOT NULL) u opcional.
# *extra recoge argumentos posicionales adicionales de Column, como un ForeignKey.
def _obl(nombre: str, tipo: Any, *extra: Any, **kw: Any) -> Column[Any]:
    return Column(nombre, tipo, *extra, nullable=False, **kw)


def _opc(nombre: str, tipo: Any, *extra: Any, **kw: Any) -> Column[Any]:
    return Column(nombre, tipo, *extra, nullable=True, **kw)


# =====================================================================================
# 1 · trenes — estado actual, una fila por tren (se sobrescribe en cada sondeo)
# =====================================================================================
trenes = Table(
    "trenes",
    metadata,
    _obl(
        "id", String, primary_key=True
    ),  # calculado: "{segmento}-{codigo_tren}-{fecha_salida}"
    _obl("codigo_tren", String),
    _obl("segmento", String),
    _obl("fecha_salida", Date),
    _opc("trip_id", String),
    _opc("operador", String),
    _obl("producto", String),
    _opc("categoria", String),
    _opc("linea", String),
    _opc("nucleo", String),
    _obl("origen_codigo", String),
    _opc("origen_nombre", String),
    _opc("destino_codigo", String),
    _opc("destino_nombre", String),
    _opc("ultima_estacion_codigo", String),
    _opc("proxima_estacion_codigo", String),
    _opc("proxima_estacion_nombre", String),
    _opc("proxima_llegada", HoraUTCSQL),
    _opc("anden_proximo", String),
    _obl("lat", Float),
    _obl("lon", Float),
    _opc("velocidad_kmh", Integer),
    _opc("rumbo", Integer),
    _obl("posicion_estimada", Boolean),
    _obl("posicion_horario", Boolean),
    _opc("precision_m", Integer),
    _opc("retraso_min", Integer),
    _opc("retraso_registrado_min", Integer),  # referencia de la histéresis (eventos.py)
    _opc("retraso_proyectado_min", Integer),
    _opc("accesible", Boolean),
    _obl("material", JSON),  # lista de str; [] si no hay dato
    _obl("obsoleto", Boolean),
    _obl("dato_incompleto", Boolean),
    _opc("visto_por_ultima_vez", HoraUTCSQL),
    _opc("en_marcha", Boolean),
    _obl("ts_posicion", HoraUTCSQL),
    _obl("ts_fuente", HoraUTCSQL),
    _obl("ts_ingesta", HoraUTCSQL),
    _obl("fuente", String),
    check_valores("segmento", get_args(modelos.Segmento)),
    check_valores("fuente", get_args(modelos.Fuente)),
    # Índices: aceleran las búsquedas por esa columna (a cambio de algo más de espacio y escritura).
    # codigo_tren: incidencias y cancelaciones LD enlazan por código. trip_id: cancelaciones de Cercanías.
    Index(None, "codigo_tren"),
    Index(None, "trip_id"),
)

# =====================================================================================
# 1b · observaciones_fuente — último dato de cada fuente para cada tren
# =====================================================================================
observaciones_fuente = Table(
    "observaciones_fuente",
    metadata,
    # Clave primaria compuesta (tren_id, fuente): dos columnas con primary_key=True.
    # ondelete="CASCADE": al borrar un tren, la base borra sola sus observaciones.
    _obl(
        "tren_id", String, ForeignKey("trenes.id", ondelete="CASCADE"), primary_key=True
    ),
    _obl("fuente", String, primary_key=True),
    _opc("retraso_min", Integer),
    _opc("lat", Float),
    _opc("lon", Float),
    _opc("posicion_estimada", Boolean),
    _obl("ts_fuente", HoraUTCSQL),
    _obl("ts_ingesta", HoraUTCSQL),
    check_valores("fuente", get_args(modelos.Fuente)),
)

# =====================================================================================
# 1c · paradas_recorrido — recorrido de cada tren LD (se escribe una vez, al conocer su fecha_salida)
# =====================================================================================
paradas_recorrido = Table(
    "paradas_recorrido",
    metadata,
    # Como observaciones_fuente: clave (tren_id, orden) y CASCADE, el recorrido se borra con su tren.
    _obl("tren_id", String, ForeignKey("trenes.id", ondelete="CASCADE"), primary_key=True),
    _obl("orden", Integer, primary_key=True),
    _obl("estacion_codigo", String),
    _obl("estacion_nombre", String),
    _opc("tipo_parada", String),
    _opc("llegada_prevista", HoraUTCSQL),
    _opc("salida_prevista", HoraUTCSQL),
)

# =====================================================================================
# 2 · estaciones — catálogo
# =====================================================================================
estaciones = Table(
    "estaciones",
    metadata,
    _obl("codigo", String, primary_key=True),  # 5 dígitos, "04040"
    _obl("nombre", String),
    _obl("lat", Float),
    _obl("lon", Float),
    _opc("ciudad", String),
    _opc("provincia", String),
    _obl("es_cercanias", Boolean),
    _opc("tipo", String),
    _opc("nivel_servicio", Integer),
    _opc("accesibilidad", Integer),
)

# =====================================================================================
# 3 · incidencias — avisos e incidencias activas o programadas
# =====================================================================================
incidencias = Table(
    "incidencias",
    metadata,
    _obl("id", String, primary_key=True),
    _obl("fuente_original", String),
    _obl("titulo", String),
    _obl(
        "texto", Text
    ),  # Text: texto largo sin límite (en PostgreSQL, VARCHAR y TEXT rinden igual)
    _obl("nivel", String),
    _opc("severidad", Integer),
    _opc("es_obra", Boolean),
    _obl("segmento", String),
    _opc("nucleo", String),
    _obl("lineas", JSON),  # lista de str
    _obl("estaciones", JSON),  # lista de {nombre, lat, lon, codigo}
    _obl("trenes", JSON),  # lista de codigo_tren
    _opc("inicio", HoraUTCSQL),
    _opc("fin", HoraUTCSQL),
    _obl("primera_vez_vista", HoraUTCSQL),
    _obl("activa", Boolean),
    _opc("causa", String),
    _opc("efecto", String),
    _opc("url", String),
    _obl("ts_fuente", HoraUTCSQL),
    _obl("ts_ingesta", HoraUTCSQL),
    check_valores("nivel", _valores_campo(modelos.Incidencia, "nivel")),
    check_valores("segmento", get_args(modelos.Segmento)),
)

# =====================================================================================
# 4 · eventos_retraso — histórico, solo se añaden filas
# =====================================================================================
eventos_retraso = Table(
    "eventos_retraso",
    metadata,
    # Integer + primary_key -> autoincremental (INTEGER PRIMARY KEY en SQLite, SERIAL en PostgreSQL).
    # Entero de 32 bits: ~2 100 millones de filas; a ~200 000 eventos/día da para décadas.
    _obl("id", Integer, primary_key=True, autoincrement=True),
    _obl("tren_id", String),  # sin clave foránea a propósito (ver docstring del módulo)
    _obl("codigo_tren", String),
    _obl("segmento", String),
    _opc("producto", String),
    _opc("linea", String),
    _obl("tipo", String),
    _obl("ts", HoraUTCSQL),
    _opc("retraso_anterior_min", Integer),
    _opc("retraso_min", Integer),
    _opc("ultima_estacion_codigo", String),
    _opc("proxima_estacion_codigo", String),
    _opc("lat", Float),
    _opc("lon", Float),
    # Contexto de un "desaparece" (alertas de pérdida de seguimiento, fase 3)
    _opc("motivo", String),
    _opc("en_marcha", Boolean),
    _opc("velocidad_kmh", Integer),
    _opc("visto_por_ultima_vez", HoraUTCSQL),
    _opc("simultaneos", Integer),
    check_valores("segmento", get_args(modelos.Segmento)),
    check_valores("tipo", _valores_campo(modelos.EventoRetraso, "tipo")),
    check_valores("motivo", _valores_campo(modelos.EventoRetraso, "motivo")),
    # Las consultas de histórico serán "eventos de este tren" y "eventos entre estas horas".
    Index(None, "tren_id"),
    Index(None, "ts"),
)

# =====================================================================================
# 4b · cancelaciones — dato explícito de Renfe Data
# =====================================================================================
cancelaciones = Table(
    "cancelaciones",
    metadata,
    _obl("id", String, primary_key=True),  # calculado: "{trip_id}-{fecha_salida}"
    _obl("trip_id", String),
    _obl("segmento", String),
    _obl("fecha_salida", Date),
    _opc("codigo_tren", String),
    _opc(
        "tren_id", String
    ),  # sin clave foránea: la cancelación puede llegar antes que el tren
    _obl("primera_vez_vista", HoraUTCSQL),
    _obl("ts_fuente", HoraUTCSQL),
    _obl("vigente", Boolean),
    check_valores("segmento", get_args(modelos.Segmento)),
)

# =====================================================================================
# 5 · estado_fuentes — salud de cada endpoint
# =====================================================================================
estado_fuentes = Table(
    "estado_fuentes",
    metadata,
    _obl(
        "fuente", String, primary_key=True
    ),  # str libre: aquí también entra "renfe" (sin CHECK)
    _obl("endpoint", String, primary_key=True),
    _opc("ultimo_ok", HoraUTCSQL),
    _opc("ultimo_error", HoraUTCSQL),
    _opc("error", Text),
    _opc("http_status", Integer),
    _opc("latencia_ms", Integer),
    _opc("desfase_s", Float),
    _opc("n_registros", Integer),
    _opc("n_descartados", Integer),
    _opc("etag", String),
    _opc("version_api", String),
    _obl("aviso_deprecacion", Boolean),
)

# =====================================================================================
# 6 · referencia_retraso — "lo normal" de cada tren/producto en cada estación (fase 3)
# =====================================================================================
# La rellena `uv run ccf-referencia` (detection/referencia.py), que la SUSTITUYE entera con cada mes.
referencia_retraso = Table(
    "referencia_retraso",
    metadata,
    _obl("nivel", String, primary_key=True),  # "tren" | "producto"
    _obl("clave", String, primary_key=True),  # código del tren o producto (nombre de Trenalia)
    _obl("estacion_codigo", String, primary_key=True),
    _obl("p95_min", Float),
    _obl("n", Integer),
    _obl("mes", String),
    check_valores("nivel", _valores_campo(modelos_deteccion.ReferenciaRetraso, "nivel")),
)

# =====================================================================================
# 7 · umbrales_alerta — minutos de aviso/grave por segmento, editables por la API, PUT /umbrales (fase 3)
# =====================================================================================
# Sin fila para un segmento = se usan los valores por defecto del código (UMBRALES_POR_DEFECTO).
umbrales_alerta = Table(
    "umbrales_alerta",
    metadata,
    _obl("segmento", String, primary_key=True),
    _obl("aviso_min", Integer),
    _obl("grave_min", Integer),
    _opc("actualizado", HoraUTCSQL),
    check_valores("segmento", get_args(modelos.Segmento)),
    # La base también garantiza el orden de los umbrales, aunque alguien escriba sin el modelo.
    CheckConstraint("grave_min > aviso_min", name="grave_mayor_que_aviso"),
)

# =====================================================================================
# 8 · alertas — una fila por alerta; mientras está activa se actualiza la misma (fase 3)
# =====================================================================================
# Las cerradas se quedan (histórico). `activa`, `tipo` y `clave` son campos calculados del modelo que se
# guardan para poder filtrar en SQL (la detección lee solo las activas en cada vuelta).
# `tipo` SIN CHECK a propósito: se añadirán tipos de alerta en esta fase y Alembic no detecta cambios
# en un CHECK (habría que migrar a mano cada vez). Lo valida Pydantic al leer.
alertas = Table(
    "alertas",
    metadata,
    _obl("id", String, primary_key=True),  # calculado: "{tipo}-{clave}-{inicio}"
    _obl("tipo", String),
    _obl("clave", String),
    _obl("activa", Boolean),
    _obl("severidad", String),
    _obl("severidad_max", String),
    _obl("titulo", Text),
    _opc("segmento", String),
    _opc("nucleo", String),
    _obl("trenes", JSON),
    _obl("estaciones", JSON),
    _obl("evidencia", JSON),  # la evidencia tipada, en JSON (el modelo la vuelca lista para esto)
    _obl("primera_vez", HoraUTCSQL),
    _obl("ultima_vez", HoraUTCSQL),
    _opc("cerrada_en", HoraUTCSQL),
    check_valores("severidad", get_args(modelos_deteccion.Severidad)),
    check_valores("severidad_max", get_args(modelos_deteccion.Severidad)),
    check_valores("segmento", get_args(modelos.Segmento)),
    Index(None, "activa"),  # la consulta de cada vuelta: WHERE activa
)

# Qué tabla guarda cada modelo. La usan el test de sincronía y, más adelante, los upserts.
TABLA_DE_MODELO: dict[type[BaseModel], Table] = {
    modelos.Tren: trenes,
    modelos.ObservacionFuente: observaciones_fuente,
    modelos.ParadaRecorrido: paradas_recorrido,
    modelos.Estacion: estaciones,
    modelos.Incidencia: incidencias,
    modelos.EventoRetraso: eventos_retraso,
    modelos.Cancelacion: cancelaciones,
    modelos.EstadoFuente: estado_fuentes,
    modelos_deteccion.ReferenciaRetraso: referencia_retraso,
    modelos_deteccion.UmbralesAlerta: umbrales_alerta,
    modelos_deteccion.Alerta: alertas,
}

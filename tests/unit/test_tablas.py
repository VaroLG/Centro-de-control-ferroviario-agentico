"""Tests de storage/: tablas, tipos y conexión, con SQLite en memoria.

Qué protegen:
- Sincronía: cada tabla tiene exactamente las columnas de su modelo, con el mismo "admite vacío".
- Ida y vuelta: un modelo guardado y leído vuelve IGUAL (horas UTC con zona, fechas, listas JSON).
- Restricciones de la base: CHECK de valores cerrados y clave foránea con borrado en cascada.
"""

import types
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Union, get_args, get_origin

import pytest
from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.exc import IntegrityError, StatementError

from ccf.config import URL_BASE_DATOS_POR_DEFECTO, url_base_datos
from ccf.detection.modelos import Alerta, EvidenciaRetraso, ReferenciaRetraso, UmbralesAlerta
from ccf.processing.modelos import (
    Cancelacion,
    Estacion,
    EstacionAfectada,
    EstadoFuente,
    EventoRetraso,
    Incidencia,
    ObservacionFuente,
    ParadaRecorrido,
    Tren,
)
from ccf.storage import tablas
from ccf.storage.repositorio import a_fila, de_fila
from ccf.storage.tablas import TABLA_DE_MODELO, metadata

AHORA = datetime(2026, 12, 2, 9, 40, tzinfo=UTC)
MADRID_INVIERNO = timezone(timedelta(hours=1))

# Un ejemplo válido de cada modelo, con listas y opcionales rellenos para que la ida y vuelta pruebe algo.
TREN = Tren(
    codigo_tren="13946",
    segmento="ld",
    fecha_salida=date(2026, 12, 2),
    producto="AVE",
    operador="RENFE",
    origen_codigo="60000",
    destino_codigo="71801",
    lat=40.4,
    lon=-3.7,
    posicion_estimada=False,
    obsoleto=False,
    material=["S-112", "S-112"],
    proxima_llegada=datetime(2026, 12, 2, 10, 7, tzinfo=MADRID_INVIERNO),
    ts_posicion=AHORA,
    ts_fuente=AHORA,
    ts_ingesta=AHORA,
    fuente="radar",
)
MUESTRAS = {
    Tren: TREN,
    ObservacionFuente: ObservacionFuente(
        tren_id=TREN.id,
        fuente="trenalia",
        retraso_min=4,
        lat=40.4,
        lon=-3.7,
        ts_fuente=AHORA,
        ts_ingesta=AHORA,
    ),
    ParadaRecorrido: ParadaRecorrido(
        tren_id=TREN.id,
        orden=1,
        estacion_codigo="60000",
        estacion_nombre="Madrid - Puerta de Atocha",
        tipo_parada="COMMERCIAL_STOP",
        llegada_prevista=AHORA,
        salida_prevista=AHORA + timedelta(minutes=2),
    ),
    Estacion: Estacion(
        codigo=4040, nombre="Zaragoza Delicias", lat=41.65, lon=-0.91, es_cercanias=True
    ),
    Incidencia: Incidencia(
        id="AVISO_529806",
        fuente_original="Renfe Cercanías",
        titulo="Obras",
        texto="Texto largo",
        nivel="aviso",
        segmento="cercanias",
        lineas=["C1", "C8a"],
        trenes=["23713"],
        estaciones=[
            EstacionAfectada(nombre="Atocha", lat=40.406, lon=-3.69, codigo="18000")
        ],
        primera_vez_vista=AHORA,
        activa=True,
        ts_fuente=AHORA,
        ts_ingesta=AHORA,
    ),
    EventoRetraso: EventoRetraso(
        tren_id=TREN.id,
        codigo_tren="13946",
        segmento="ld",
        tipo="desaparece",
        ts=AHORA,
        motivo="sin_senal",
        en_marcha=True,
        velocidad_kmh=180,
        visto_por_ultima_vez=AHORA,
        simultaneos=1,
    ),
    Cancelacion: Cancelacion(
        trip_id="0019412026-12-01",
        segmento="ld",
        fecha_salida=date(2026, 12, 2),
        codigo_tren="00194",
        primera_vez_vista=AHORA,
        ts_fuente=AHORA,
        vigente=True,
    ),
    EstadoFuente: EstadoFuente(
        fuente="renfe",
        endpoint="/trip_updates_LD.json",
        http_status=304,
        ultimo_ok=AHORA,
    ),
    ReferenciaRetraso: ReferenciaRetraso(
        nivel="tren", clave="04086", estacion_codigo=4040, p95_min=12.5, n=28, mes="2026-11"
    ),
    UmbralesAlerta: UmbralesAlerta(segmento="ld", aviso_min=20, grave_min=45, actualizado=AHORA),
    # Con evidencia (JSON con horas dentro), referencia y cerrada: la ida y vuelta prueba todo eso.
    Alerta: Alerta(
        evidencia=EvidenciaRetraso(
            tren_id=TREN.id, retraso_min=35, proxima_estacion_codigo="04040", ts=AHORA,
            aviso_min=30, grave_min=60, inusual=True, referencia_nivel="tren", referencia_p95_min=8.0,
            referencia_mes="2026-11",
        ),
        severidad="aviso", severidad_max="grave", titulo="AVE 13946: 35 min de retraso", segmento="ld",
        trenes=[TREN.id], estaciones=["04040"], primera_vez=AHORA, ultima_vez=AHORA + timedelta(minutes=5),
        cerrada_en=AHORA + timedelta(minutes=8),
    ),
}


@pytest.fixture
def motor(motor_memoria):
    """Base en memoria con todas las tablas creadas directamente desde el metadata."""
    metadata.create_all(motor_memoria)
    return motor_memoria


def _admite_none(anotacion) -> bool:
    """¿El tipo del campo admite None? (`int | None`, `Optional[...]`)."""
    return get_origin(anotacion) in (Union, types.UnionType) and type(None) in get_args(
        anotacion
    )


# -------------------------------------------------------------------------------------
# Sincronía tabla <-> modelo
# -------------------------------------------------------------------------------------


@pytest.mark.parametrize("clase", list(TABLA_DE_MODELO), ids=lambda c: c.__name__)
def test_tabla_tiene_las_columnas_de_su_modelo(clase):
    tabla = TABLA_DE_MODELO[clase]
    esperadas = set(clase.model_fields) | set(clase.model_computed_fields)
    assert set(tabla.c.keys()) == esperadas


@pytest.mark.parametrize("clase", list(TABLA_DE_MODELO), ids=lambda c: c.__name__)
def test_admite_vacio_igual_en_tabla_y_modelo(clase):
    """Columna NULL <=> el campo admite None. Así la base no rechaza un modelo válido ni acepta huecos
    que el modelo no permitiría. Excepción: el id autoincremental (None en Python hasta que lo pone la base)."""
    tabla = TABLA_DE_MODELO[clase]
    for nombre, campo in clase.model_fields.items():
        columna = tabla.c[nombre]
        if columna.primary_key and columna.autoincrement is True:
            continue
        assert columna.nullable == _admite_none(campo.annotation), (
            f"{tabla.name}.{nombre}"
        )


def test_todos_los_modelos_tienen_muestra():
    assert set(MUESTRAS) == set(TABLA_DE_MODELO)


# -------------------------------------------------------------------------------------
# Ida y vuelta
# -------------------------------------------------------------------------------------


@pytest.mark.parametrize("clase", list(MUESTRAS), ids=lambda c: c.__name__)
def test_ida_y_vuelta_devuelve_el_mismo_modelo(motor, clase):
    original = MUESTRAS[clase]
    tabla = TABLA_DE_MODELO[clase]
    with (
        motor.begin() as con
    ):  # begin(): transacción que se confirma (commit) al salir del bloque
        if clase in (ObservacionFuente, ParadaRecorrido):  # necesitan su tren (clave foránea)
            con.execute(insert(tablas.trenes).values(a_fila(TREN)))
        con.execute(insert(tabla).values(a_fila(original)))
        leido = de_fila(clase, con.execute(select(tabla)).one())
    if clase is EventoRetraso:
        assert leido.id == 1  # lo asignó la base
        leido = leido.model_copy(update={"id": None})
    assert leido == original


def test_horas_vuelven_en_utc_con_zona(motor):
    with motor.begin() as con:
        con.execute(insert(tablas.trenes).values(a_fila(TREN)))
        llegada = con.execute(select(tablas.trenes.c.proxima_llegada)).scalar_one()
    assert llegada.tzinfo is UTC
    assert llegada == datetime(
        2026, 12, 2, 9, 7, tzinfo=UTC
    )  # 10:07 en Madrid (invierno) = 09:07 UTC


def test_hora_sin_zona_no_se_puede_guardar(motor):
    """Aunque alguien escriba sin pasar por el modelo, la columna rechaza una hora naive."""
    fila = a_fila(TREN) | {
        "ts_ingesta": datetime(2026, 12, 2, 9, 40)
    }  # | une dicts (gana el de la derecha)
    with pytest.raises(StatementError, match="sin zona"), motor.begin() as con:
        con.execute(insert(tablas.trenes).values(fila))


# -------------------------------------------------------------------------------------
# Restricciones de la base
# -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("clase", "campo", "valor"),
    [
        (Tren, "segmento", "cercania"),
        (Tren, "fuente", "renfe"),
        (Incidencia, "nivel", "grave"),
        (EventoRetraso, "tipo", "otro"),
        (EventoRetraso, "motivo", "averia"),
        (Cancelacion, "segmento", "md"),
        (ReferenciaRetraso, "nivel", "linea"),
        (UmbralesAlerta, "segmento", "md"),
    ],
)
def test_check_rechaza_valores_fuera_de_lista(motor, clase, campo, valor):
    fila = a_fila(MUESTRAS[clase]) | {campo: valor}  # saltándonos Pydantic a propósito
    with pytest.raises(IntegrityError, match="CHECK"), motor.begin() as con:
        con.execute(insert(TABLA_DE_MODELO[clase]).values(fila))


def test_check_admite_vacio_en_opcional(motor):
    """motivo es NULL en un 'aparece': el CHECK no debe impedirlo."""
    evento = EventoRetraso(
        tren_id=TREN.id, codigo_tren="13946", segmento="ld", tipo="aparece", ts=AHORA
    )
    with motor.begin() as con:
        con.execute(insert(tablas.eventos_retraso).values(a_fila(evento)))


def test_observacion_de_tren_inexistente_falla(motor):
    with pytest.raises(IntegrityError, match="FOREIGN KEY"), motor.begin() as con:
        con.execute(
            insert(tablas.observaciones_fuente).values(
                a_fila(MUESTRAS[ObservacionFuente])
            )
        )


def test_borrar_un_tren_borra_sus_observaciones_y_su_recorrido_pero_no_su_historico(motor):
    with motor.begin() as con:
        con.execute(insert(tablas.trenes).values(a_fila(TREN)))
        con.execute(
            insert(tablas.observaciones_fuente).values(
                a_fila(MUESTRAS[ObservacionFuente])
            )
        )
        con.execute(
            insert(tablas.eventos_retraso).values(a_fila(MUESTRAS[EventoRetraso]))
        )
        con.execute(insert(tablas.paradas_recorrido).values(a_fila(MUESTRAS[ParadaRecorrido])))
        con.execute(delete(tablas.trenes).where(tablas.trenes.c.id == TREN.id))

        def contar(tabla):
            return con.execute(select(func.count()).select_from(tabla)).scalar_one()

        assert contar(tablas.observaciones_fuente) == 0  # ON DELETE CASCADE
        assert contar(tablas.paradas_recorrido) == 0  # también en cascada: el recorrido vive lo que vive el tren
        assert (
            contar(tablas.eventos_retraso) == 1
        )  # sin clave foránea: el histórico se conserva


def test_cancelacion_se_guarda_aunque_su_tren_no_este(motor):
    """Sin clave foránea: una cancelación puede apuntar a un tren que aún no hemos visto."""
    fila = a_fila(MUESTRAS[Cancelacion]) | {"tren_id": "ld-00194-2026-12-02"}
    with motor.begin() as con:
        con.execute(insert(tablas.cancelaciones).values(fila))


# -------------------------------------------------------------------------------------
# Conexión y configuración
# -------------------------------------------------------------------------------------


def test_sqlite_tiene_claves_foraneas_activadas(motor_memoria):
    with motor_memoria.connect() as con:
        assert con.execute(text("PRAGMA foreign_keys")).scalar_one() == 1


def test_url_por_defecto_si_falta_o_esta_vacia(monkeypatch):
    # monkeypatch cambia variables de entorno solo durante este test y luego las restaura.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert url_base_datos() == URL_BASE_DATOS_POR_DEFECTO
    monkeypatch.setenv("DATABASE_URL", "")
    assert url_base_datos() == URL_BASE_DATOS_POR_DEFECTO


def test_url_desde_el_entorno(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost/ccf")
    assert url_base_datos() == "postgresql+psycopg://u:p@localhost/ccf"


def test_check_umbral_grave_mayor_que_aviso(motor):
    fila = a_fila(MUESTRAS[UmbralesAlerta]) | {"grave_min": 20}  # igual que aviso: no vale
    with pytest.raises(IntegrityError, match="CHECK"), motor.begin() as con:
        con.execute(insert(tablas.umbrales_alerta).values(fila))

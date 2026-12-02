"""Tests de storage/repositorio.py con SQLite en memoria: upsert, plan de un sondeo y transacción."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select

from ccf.processing.eventos import calcular_cambios
from ccf.processing.modelos import (
    Cancelacion,
    EstacionAfectada,
    Incidencia,
    ObservacionFuente,
    Tren,
)
from ccf.storage import tablas
from ccf.storage.repositorio import (
    aplicar_plan,
    leer_cancelaciones,
    leer_incidencias_activas,
    leer_trenes,
    upsert,
)

T0 = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def tren(instante: datetime, codigo: str = "13946", **cambios) -> Tren:
    datos = {
        "codigo_tren": codigo,
        "segmento": "ld",
        "fecha_salida": date(2026, 12, 2),
        "producto": "AVE",
        "origen_codigo": "60000",
        "destino_codigo": "71801",
        "proxima_estacion_codigo": "04040",
        "lat": 40.4,
        "lon": -3.7,
        "posicion_estimada": False,
        "obsoleto": False,
        "retraso_min": 5,
        "material": ["S-112"],
        "ts_posicion": instante,
        "ts_fuente": instante,
        "ts_ingesta": instante,
        "fuente": "radar",
    }
    datos.update(cambios)
    return Tren(**datos)


@pytest.fixture
def motor(motor_memoria):
    tablas.metadata.create_all(motor_memoria)
    return motor_memoria


def contar(con, tabla) -> int:
    return con.execute(select(func.count()).select_from(tabla)).scalar_one()


def sondeo(motor, presentes, ahora, **opciones) -> None:
    """Lo que hará el bucle en cada sondeo: leer, calcular y aplicar, en UNA transacción."""
    with motor.begin() as con:
        plan = calcular_cambios(leer_trenes(con), presentes, ahora=ahora, **opciones)
        aplicar_plan(con, plan)


def test_upsert_inserta_y_luego_actualiza(motor):
    with motor.begin() as con:
        upsert(con, tablas.trenes, [tren(T0)])
        upsert(con, tablas.trenes, [tren(T0, retraso_min=9)])
        assert contar(con, tablas.trenes) == 1
        assert leer_trenes(con)[tren(T0).id].retraso_min == 9


def test_upsert_respeta_no_actualizar(motor):
    with motor.begin() as con:
        upsert(con, tablas.trenes, [tren(T0)])
        upsert(
            con,
            tablas.trenes,
            [tren(T0, retraso_min=9, producto="Alvia")],
            no_actualizar=["producto"],
        )
        guardado = leer_trenes(con)[tren(T0).id]
    assert (guardado.retraso_min, guardado.producto) == (9, "AVE")


def test_upsert_sin_filas_no_hace_nada(motor):
    with motor.begin() as con:
        assert upsert(con, tablas.trenes, []) == 0


def test_tres_sondeos_aparece_cambio_y_desaparece(motor):
    sondeo(motor, [tren(T0)], T0)
    sondeo(
        motor,
        [tren(T0 + timedelta(seconds=10), retraso_min=8)],
        T0 + timedelta(seconds=10),
    )
    sondeo(
        motor, [], T0 + timedelta(minutes=6), viajes_renfe={"ld": set()}
    )  # 6 min sin señal

    with motor.connect() as con:
        tipos = con.execute(
            select(tablas.eventos_retraso.c.tipo).order_by(tablas.eventos_retraso.c.id)
        ).scalars()
        assert list(tipos) == ["aparece", "cambio_retraso", "desaparece"]
        assert contar(con, tablas.trenes) == 0  # el desaparecido sale del estado actual


def test_desaparecer_borra_sus_observaciones(motor):
    sondeo(motor, [tren(T0)], T0)
    with motor.begin() as con:
        obs = ObservacionFuente(
            tren_id=tren(T0).id,
            fuente="radar",
            retraso_min=5,
            ts_fuente=T0,
            ts_ingesta=T0,
        )
        upsert(con, tablas.observaciones_fuente, [obs])
    sondeo(motor, [], T0 + timedelta(minutes=6))
    with motor.connect() as con:
        assert contar(con, tablas.observaciones_fuente) == 0


def test_un_error_a_mitad_de_sondeo_no_deja_nada(motor):
    """Una transacción por sondeo: si algo falla, ni el tren ni su 'aparece' quedan guardados."""
    with pytest.raises(RuntimeError), motor.begin() as con:
        aplicar_plan(con, calcular_cambios({}, [tren(T0)], ahora=T0))
        raise RuntimeError("fallo simulado después de escribir")
    with motor.connect() as con:
        assert contar(con, tablas.trenes) == 0
        assert contar(con, tablas.eventos_retraso) == 0


# -------------------------------------------------------------------------------------
# Cancelaciones e incidencias
# -------------------------------------------------------------------------------------


def test_leer_cancelaciones_trae_vigentes_y_las_que_vuelven(motor):
    def c(trip, vigente):
        return Cancelacion(
            trip_id=trip,
            segmento="ld",
            fecha_salida=date(2026, 12, 2),
            codigo_tren=trip[:5],
            primera_vez_vista=T0,
            ts_fuente=T0,
            vigente=vigente,
        )

    vigente, antigua, otra = (
        c("0019412026-12-01", True),
        c("0020012026-12-01", False),
        c("0030012026-12-01", False),
    )
    with motor.begin() as con:
        upsert(con, tablas.cancelaciones, [vigente, antigua, otra])
        leidas = leer_cancelaciones(con, ids_actuales=[antigua.id])
    assert set(leidas) == {vigente.id, antigua.id}  # `otra` es histórico: no se lee


def test_incidencia_con_listas_se_guarda_y_lee_activa(motor):
    inc = Incidencia(
        id="AVISO_1",
        fuente_original="ADIF",
        titulo="t",
        texto="x",
        nivel="afecta",
        segmento="ld",
        lineas=["C1"],
        estaciones=[EstacionAfectada(nombre="Atocha")],
        primera_vez_vista=T0,
        activa=True,
        ts_fuente=T0,
        ts_ingesta=T0,
    )
    with motor.begin() as con:
        upsert(con, tablas.incidencias, [inc])
        assert leer_incidencias_activas(con) == {"AVISO_1": inc}
        upsert(con, tablas.incidencias, [inc.model_copy(update={"activa": False})])
        assert leer_incidencias_activas(con) == {}

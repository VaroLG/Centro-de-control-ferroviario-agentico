"""Tests de storage/repositorio.py con SQLite en memoria: upsert, plan de un sondeo y transacción."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select

from ccf.detection.modelos import UMBRALES_POR_DEFECTO, ReferenciaRetraso, UmbralesAlerta
from ccf.processing.eventos import calcular_cambios, dudosos_desde_eventos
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
    borrar_historico,
    guardar_umbrales,
    leer_alertas_activas,
    leer_cancelaciones,
    leer_eventos_de_trenes,
    leer_incidencias_activas,
    leer_referencias,
    leer_trenes,
    leer_umbrales,
    reemplazar_referencia,
    retraso_al_desaparecer,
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


# -------------------------------------------------------------------------------------
# Detección: referencia y umbrales (fase 3)
# -------------------------------------------------------------------------------------


def _ref(clave: str, mes: str) -> ReferenciaRetraso:
    return ReferenciaRetraso(nivel="tren", clave=clave, estacion_codigo="04040", p95_min=10, n=25, mes=mes)


def test_reemplazar_referencia_sustituye_la_tabla_entera(motor):
    with motor.begin() as con:
        reemplazar_referencia(con, [_ref("04086", "2026-10"), _ref("09725", "2026-10")])
        reemplazar_referencia(con, [_ref("04086", "2026-11")])  # el mes nuevo sustituye al anterior
        refs = leer_referencias(con)
    assert len(refs) == 1
    assert refs.buscar("04086", None, "04040").mes == "2026-11"
    assert refs.buscar("09725", None, "04040") is None


def test_umbrales_por_defecto_si_la_tabla_esta_vacia(motor):
    with motor.begin() as con:
        assert leer_umbrales(con) == UMBRALES_POR_DEFECTO


def test_umbrales_guardados_pisan_solo_su_segmento(motor):
    nuevos = UmbralesAlerta(segmento="ld", aviso_min=20, grave_min=45, actualizado=T0)
    with motor.begin() as con:
        guardar_umbrales(con, nuevos)
        guardar_umbrales(con, nuevos.model_copy(update={"aviso_min": 25}))  # segundo cambio: upsert
        umbrales = leer_umbrales(con)
    assert umbrales["ld"].aviso_min == 25
    assert umbrales["cercanias"] == UMBRALES_POR_DEFECTO["cercanias"]


def test_leer_alertas_activas_por_tipo_y_clave(motor):
    from ccf.detection.ciclo import ciclo_de_vida
    from ccf.detection.modelos import Alerta, EvidenciaRetraso

    def alerta(tren_id: str) -> Alerta:
        ev = EvidenciaRetraso(tren_id=tren_id, retraso_min=35, ts=T0, aviso_min=30, grave_min=60)
        return Alerta(evidencia=ev, severidad="aviso", titulo="x", trenes=[tren_id], primera_vez=T0, ultima_vez=T0)

    abierta, cerrada = alerta("ld-1-2026-12-02"), alerta("ld-2-2026-12-02")
    cerrada = ciclo_de_vida({("retraso", cerrada.clave): cerrada}, [], T0 + timedelta(minutes=5)).a_guardar[0]
    with motor.begin() as con:
        upsert(con, tablas.alertas, [abierta, cerrada])
        leidas = leer_alertas_activas(con)
    assert leidas == {("retraso", "ld-1-2026-12-02"): abierta}  # la cerrada no se lee; vuelve igual


@pytest.mark.parametrize("retraso_al_volver, dudoso", [(332, True), (20, False)])
def test_reaparicion_dudosa_de_punta_a_punta(motor, retraso_al_volver, dudoso):
    """Fase 11: aparece con 11 min, desaparece y vuelve horas después. Con +321 min (el 28470 del 18-dic) queda marcado
    no fiable, y la marca se puede recuperar del histórico al reiniciar; con +9 min es una vuelta normal."""
    sondeo(motor, [tren(T0, retraso_min=11)], T0)
    sondeo(motor, [], T0 + timedelta(minutes=6), viajes_renfe={"ld": set()})  # desaparece con 11 min
    vuelta = T0 + timedelta(hours=5)
    de_nuevo = tren(vuelta, retraso_min=retraso_al_volver)
    with motor.begin() as con:
        assert retraso_al_desaparecer(con, [de_nuevo.id, "ld-1-2026-12-02"]) == {de_nuevo.id: 11}
        plan = calcular_cambios(
            leer_trenes(con), [de_nuevo], ahora=vuelta, retraso_al_irse=retraso_al_desaparecer(con, [de_nuevo.id])
        )
        aplicar_plan(con, plan)
    with motor.connect() as con:
        assert leer_trenes(con)[de_nuevo.id].obsoleto is dudoso
        assert (de_nuevo.id in dudosos_desde_eventos(leer_eventos_de_trenes(con, [de_nuevo.id]))) is dudoso
        assert retraso_al_desaparecer(con, []) == {} and leer_eventos_de_trenes(con, []) == []


def test_borrar_historico_respeta_lo_reciente_y_las_alertas_abiertas(motor):
    from ccf.detection.modelos import Alerta, EvidenciaRetraso

    def alerta(tren_id: str, cerrada_en: datetime | None) -> Alerta:
        ev = EvidenciaRetraso(tren_id=tren_id, retraso_min=35, ts=T0, aviso_min=30, grave_min=60)
        return Alerta(
            evidencia=ev, severidad="aviso", titulo="x", trenes=[tren_id], primera_vez=T0, ultima_vez=T0,
            cerrada_en=cerrada_en,
        )

    limite = T0 + timedelta(days=7)
    sondeo(motor, [tren(T0, "1")], T0)  # aparece: evento antiguo
    sondeo(motor, [tren(T0, "1"), tren(limite, "2")], limite)  # evento justo en el límite: se conserva
    with motor.begin() as con:
        upsert(con, tablas.alertas, [alerta("vieja", T0), alerta("reciente", limite), alerta("abierta", None)])
        assert borrar_historico(con, limite) == (1, 1)
        assert set(con.execute(select(tablas.eventos_retraso.c.codigo_tren)).scalars()) == {"2"}
        assert set(con.execute(select(tablas.alertas.c.clave)).scalars()) == {"reciente", "abierta"}
        assert contar(con, tablas.trenes) == 2  # el estado actual no se toca

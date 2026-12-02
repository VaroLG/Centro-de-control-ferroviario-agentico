"""Tests de processing/eventos.py: el plan de cambios de un sondeo (sin base de datos)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from ccf.processing.eventos import calcular_cambios
from ccf.processing.modelos import Tren

AHORA = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def tren(hace_min: float = 0, codigo: str = "13946", **cambios) -> Tren:
    """Tren LD con datos de hace `hace_min` minutos, a mitad de trayecto (próxima parada != destino)."""
    instante = AHORA - timedelta(minutes=hace_min)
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
        "ts_posicion": instante,
        "ts_fuente": instante,
        "ts_ingesta": instante,
        "visto_por_ultima_vez": instante,
        "fuente": "radar",
    }
    datos.update(cambios)
    return Tren(**datos)


def guardados(*trenes: Tren) -> dict[str, Tren]:
    return {t.id: t for t in trenes}


# -------------------------------------------------------------------------------------
# Presentes
# -------------------------------------------------------------------------------------


def test_tren_nuevo_genera_aparece():
    plan = calcular_cambios({}, [tren()], ahora=AHORA)
    assert [e.tipo for e in plan.eventos] == ["aparece"]
    assert plan.eventos[0].retraso_min == 5
    assert plan.trenes[0].visto_por_ultima_vez == AHORA
    assert plan.ids_a_borrar == []


def test_mismo_retraso_actualiza_sin_evento():
    plan = calcular_cambios(guardados(tren(hace_min=0.5)), [tren()], ahora=AHORA)
    assert plan.eventos == []
    assert len(plan.trenes) == 1


def test_cambio_de_retraso_genera_evento_con_los_dos_valores():
    plan = calcular_cambios(
        guardados(tren(hace_min=0.5)), [tren(retraso_min=12)], ahora=AHORA
    )
    (evento,) = (
        plan.eventos
    )  # desempaqueta y, de paso, comprueba que hay exactamente uno
    assert (evento.tipo, evento.retraso_anterior_min, evento.retraso_min) == (
        "cambio_retraso",
        5,
        12,
    )


@pytest.mark.parametrize(("antes", "ahora"), [(None, 5), (5, None)])
def test_retraso_desconocido_no_es_un_cambio(antes, ahora):
    plan = calcular_cambios(
        guardados(tren(hace_min=0.5, retraso_min=antes)),
        [tren(retraso_min=ahora)],
        ahora=AHORA,
    )
    assert plan.eventos == []


def test_en_marcha_se_calcula_con_el_dato_anterior():
    anterior = tren(hace_min=0.5)
    movido = tren(lat=40.42)  # ~2 km más al norte, sin velocidad
    plan = calcular_cambios(guardados(anterior), [movido], ahora=AHORA)
    assert plan.trenes[0].en_marcha is True


def test_posicion_de_horario_no_cuenta_como_visto():
    """Un dato sacado del horario no prueba que el tren circule: visto_por_ultima_vez no avanza."""
    anterior = tren(hace_min=3)
    plan = calcular_cambios(
        guardados(anterior),
        [tren(posicion_horario=True, fuente="trenalia")],
        ahora=AHORA,
    )
    assert plan.trenes[0].visto_por_ultima_vez == anterior.visto_por_ultima_vez


def test_vuelve_bien_tras_dato_incompleto():
    plan = calcular_cambios(
        guardados(tren(hace_min=0.5, dato_incompleto=True)), [tren()], ahora=AHORA
    )
    assert plan.trenes[0].dato_incompleto is False


def test_id_repetido_en_el_sondeo_falla():
    with pytest.raises(ValueError, match="id repetido"):
        calcular_cambios({}, [tren(), tren()], ahora=AHORA)


# -------------------------------------------------------------------------------------
# Descartados y ausentes
# -------------------------------------------------------------------------------------


def test_descartado_no_desaparece_y_se_marca_incompleto():
    anterior = tren(hace_min=10)  # sin descarte, con 10 min ya habría desaparecido
    plan = calcular_cambios(
        guardados(anterior), [], ahora=AHORA, codigos_descartados=["13946"]
    )
    assert plan.ids_a_borrar == [] and plan.eventos == []
    assert plan.trenes[0].dato_incompleto is True
    assert (
        plan.trenes[0].retraso_min == anterior.retraso_min
    )  # conserva el último dato bueno


def test_ausente_reciente_se_mantiene_obsoleto():
    anterior = tren(hace_min=2)
    plan = calcular_cambios(guardados(anterior), [], ahora=AHORA)
    assert plan.eventos == [] and plan.ids_a_borrar == []
    assert plan.trenes[0].obsoleto is True
    assert plan.trenes[0].visto_por_ultima_vez == anterior.visto_por_ultima_vez


def test_ausente_cubierto_por_renfe_sigue_vivo():
    plan = calcular_cambios(
        guardados(tren(hace_min=10)), [], ahora=AHORA, viajes_renfe={"ld": {"13946"}}
    )
    assert plan.ids_a_borrar == []
    assert plan.trenes[0].visto_por_ultima_vez == AHORA


def test_ausente_cinco_minutos_desaparece_y_se_borra():
    perdidos = [tren(hace_min=6, codigo=c) for c in ("13946", "00194")]
    plan = calcular_cambios(
        guardados(*perdidos), [], ahora=AHORA, viajes_renfe={"ld": set()}
    )
    assert sorted(plan.ids_a_borrar) == sorted(t.id for t in perdidos)
    assert plan.trenes == []
    assert {e.tipo for e in plan.eventos} == {"desaparece"}
    assert {e.simultaneos for e in plan.eventos} == {
        2
    }  # cayeron dos del mismo segmento y núcleo
    assert {e.motivo for e in plan.eventos} == {"sin_senal"}


def test_llegando_a_destino_con_renfe_se_cierra_al_momento():
    anterior = tren(
        hace_min=0.5, proxima_estacion_codigo="71801"
    )  # próxima parada = destino
    plan = calcular_cambios(
        guardados(anterior), [], ahora=AHORA, viajes_renfe={"ld": set()}
    )
    assert plan.ids_a_borrar == [anterior.id]
    assert plan.eventos[0].motivo == "llego_a_destino"


def test_llegando_a_destino_sin_renfe_espera():
    """Sin feed de Renfe para su segmento, nadie confirma que terminó: se espera el margen."""
    anterior = tren(hace_min=0.5, proxima_estacion_codigo="71801")
    plan = calcular_cambios(
        guardados(anterior), [], ahora=AHORA, viajes_renfe={"cercanias": set()}
    )
    assert plan.ids_a_borrar == []

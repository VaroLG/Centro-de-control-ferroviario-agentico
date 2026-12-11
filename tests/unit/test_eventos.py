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
    plan = calcular_cambios(guardados(tren(hace_min=0.5)), [tren(retraso_min=12)], ahora=AHORA)
    (evento,) = plan.eventos  # desempaqueta y, de paso, comprueba que hay exactamente uno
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
    plan = calcular_cambios(guardados(tren(hace_min=0.5, dato_incompleto=True)), [tren()], ahora=AHORA)
    assert plan.trenes[0].dato_incompleto is False


def test_id_repetido_en_el_sondeo_falla():
    with pytest.raises(ValueError, match="id repetido"):
        calcular_cambios({}, [tren(), tren()], ahora=AHORA)


# -------------------------------------------------------------------------------------
# Descartados y ausentes
# -------------------------------------------------------------------------------------


def test_descartado_no_desaparece_y_se_marca_incompleto():
    anterior = tren(hace_min=10)  # sin descarte, con 10 min ya habría desaparecido
    plan = calcular_cambios(guardados(anterior), [], ahora=AHORA, codigos_descartados=["13946"])
    assert plan.ids_a_borrar == [] and plan.eventos == []
    assert plan.trenes[0].dato_incompleto is True
    assert plan.trenes[0].retraso_min == anterior.retraso_min  # conserva el último dato bueno


def test_ausente_reciente_se_mantiene_obsoleto():
    anterior = tren(hace_min=2)
    plan = calcular_cambios(guardados(anterior), [], ahora=AHORA)
    assert plan.eventos == [] and plan.ids_a_borrar == []
    assert plan.trenes[0].obsoleto is True
    assert plan.trenes[0].visto_por_ultima_vez == anterior.visto_por_ultima_vez


def test_ausente_cubierto_por_renfe_sigue_vivo():
    plan = calcular_cambios(guardados(tren(hace_min=10)), [], ahora=AHORA, viajes_renfe={"ld": {"13946"}})
    assert plan.ids_a_borrar == []
    assert plan.trenes[0].visto_por_ultima_vez == AHORA


def test_ausente_cinco_minutos_desaparece_y_se_borra():
    perdidos = [tren(hace_min=6, codigo=c) for c in ("13946", "00194")]
    plan = calcular_cambios(guardados(*perdidos), [], ahora=AHORA, viajes_renfe={"ld": set()})
    assert sorted(plan.ids_a_borrar) == sorted(t.id for t in perdidos)
    assert plan.trenes == []
    assert {e.tipo for e in plan.eventos} == {"desaparece"}
    assert {e.simultaneos for e in plan.eventos} == {2}  # cayeron dos del mismo segmento y núcleo
    assert {e.motivo for e in plan.eventos} == {"sin_senal"}


def test_llegando_a_destino_con_renfe_se_cierra_al_momento():
    anterior = tren(hace_min=0.5, proxima_estacion_codigo="71801")  # próxima parada = destino
    plan = calcular_cambios(guardados(anterior), [], ahora=AHORA, viajes_renfe={"ld": set()})
    assert plan.ids_a_borrar == [anterior.id]
    assert plan.eventos[0].motivo == "llego_a_destino"


def test_llegado_a_destino_se_cierra_ya_aunque_renfe_lo_de_en_servicio():
    """T2 (2026-12-11): Radar lo da parado en su destino (llegó). Se cierra en esta vuelta con los datos de AHORA
    (motivo llego_a_destino, último retraso), aunque Renfe siga dando su viaje en servicio: antes se quedaba horas."""
    anterior = tren(hace_min=1)  # la vuelta anterior iba a mitad de trayecto
    llegado = tren(ultima_estacion_codigo="71801", proxima_estacion_codigo="71801", retraso_min=7)
    plan = calcular_cambios(
        guardados(anterior), [], ahora=AHORA, viajes_renfe={"ld": {anterior.codigo_tren}}, llegados=[llegado]
    )
    assert plan.ids_a_borrar == [anterior.id]
    assert plan.trenes == []
    (evento,) = plan.eventos
    assert (evento.tipo, evento.motivo, evento.retraso_anterior_min) == ("desaparece", "llego_a_destino", 7)


def test_llegado_que_no_estaba_guardado_no_deja_rastro():
    """Visto por primera vez ya en su destino (p. ej. al arrancar el sondeo): ni aparece ni desaparece."""
    llegado = tren(ultima_estacion_codigo="71801", proxima_estacion_codigo="71801")
    plan = calcular_cambios({}, [], ahora=AHORA, llegados=[llegado])
    assert (plan.trenes, plan.eventos, plan.ids_a_borrar) == ([], [], [])


def test_sin_nucleo_ni_linea_esta_vuelta_se_conservan_los_guardados():
    """T6 en vivo (2026-12-11): el LD toma núcleo y línea de su copia en la flota de Cercanías; en las vueltas en que
    esa flota falla (429 cada 30 s) llegaba sin ellos y los perdía hasta la vuelta siguiente."""
    anterior = tren(hace_min=0.2, nucleo="Sevilla", linea="C3")
    plan = calcular_cambios(guardados(anterior), [tren()], ahora=AHORA)
    assert (plan.trenes[0].nucleo, plan.trenes[0].linea) == ("Sevilla", "C3")


def test_duplicado_fusionado_se_borra_sin_evento():
    """T6: la copia de Cercanías guardada antes de la fusión era un duplicado del LD. Se borra sin `desaparece`: si
    no, la regla D la cerraba más tarde como "sin señal" (alerta falsa de pérdida de seguimiento)."""
    copia = tren(hace_min=0.2)
    plan = calcular_cambios(guardados(copia), [], ahora=AHORA, viajes_renfe={"ld": {copia.codigo_tren}},
                            duplicados=[copia.id, "no-guardado"])
    assert (plan.ids_a_borrar, plan.eventos, plan.trenes) == ([copia.id], [], [])


def test_llegando_a_destino_sin_renfe_espera():
    """Sin feed de Renfe para su segmento, nadie confirma que terminó: se espera el margen."""
    anterior = tren(hace_min=0.5, proxima_estacion_codigo="71801")
    plan = calcular_cambios(guardados(anterior), [], ahora=AHORA, viajes_renfe={"cercanias": set()})
    assert plan.ids_a_borrar == []


def test_sin_flota_de_radar_no_se_evalua_la_desaparicion():
    """Radar caído en LD: 10 min sin dato no es prueba de que el tren haya dejado de circular."""
    anterior = tren(hace_min=10)
    plan = calcular_cambios(
        guardados(anterior),
        [],
        ahora=AHORA,
        viajes_renfe={"ld": set()},
        segmentos_sin_radar=["ld"],
    )
    assert plan.ids_a_borrar == [] and plan.eventos == []
    assert plan.trenes[0].obsoleto is True


def test_radar_caido_en_otro_segmento_no_protege():
    plan = calcular_cambios(guardados(tren(hace_min=10)), [], ahora=AHORA, segmentos_sin_radar=["cercanias"])
    assert len(plan.ids_a_borrar) == 1


# -------------------------------------------------------------------------------------
# Histéresis de 2 min (notebook 02 §13)
# -------------------------------------------------------------------------------------


def sondeos(*retrasos):
    """Aplica una serie de sondeos a un mismo tren; devuelve los cambio_retraso y lo guardado al final."""
    guardado, eventos = {}, []
    for i, r in enumerate(retrasos):
        plan = calcular_cambios(guardado, [tren(retraso_min=r)], ahora=AHORA + timedelta(seconds=20 * i))
        guardado = guardados(*plan.trenes)
        eventos += [(e.retraso_anterior_min, e.retraso_min) for e in plan.eventos if e.tipo == "cambio_retraso"]
    return eventos, guardado


def test_cambio_de_1_min_no_se_registra():
    assert sondeos(5, 6)[0] == []


def test_deriva_lenta_se_registra_al_acumular_2_min():
    """5 -> 6 -> 7: el evento sale en el 7 y compara con el último REGISTRADO (5), no con el 6."""
    eventos, guardado = sondeos(5, 6, 7)
    assert eventos == [(5, 7)]
    assert next(iter(guardado.values())).retraso_registrado_min == 7


def test_vaiven_no_genera_eventos():
    assert sondeos(5, 6, 5, 6, 5)[0] == []


def test_salto_grande_se_registra_al_momento():
    assert sondeos(5, 15)[0] == [(5, 15)]


def test_sin_dato_conserva_la_referencia():
    assert sondeos(5, None, 7)[0] == [(5, 7)]


def test_fila_sin_referencia_usa_el_ultimo_observado():
    """Trenes guardados antes de la migración: retraso_registrado_min vacío."""
    viejo = tren(hace_min=0.5, retraso_min=5)  # retraso_registrado_min = None
    plan = calcular_cambios(guardados(viejo), [tren(retraso_min=7)], ahora=AHORA)
    assert [(e.retraso_anterior_min, e.retraso_min) for e in plan.eventos] == [(5, 7)]

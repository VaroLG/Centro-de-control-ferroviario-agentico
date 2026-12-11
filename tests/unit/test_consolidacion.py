"""Tests de la consolidación entre fuentes: una prueba por regla, más los casos límite."""

from datetime import UTC, date, datetime, timedelta

import pytest
from pydantic import computed_field

from ccf.processing.consolidacion import consolidar, emparejar, es_el_mismo_tren, es_reciente, fusionar_segmentos
from ccf.processing.modelos import Tren

AHORA = datetime(2026, 12, 2, 10, 0, 0, tzinfo=UTC)


def tren(fuente: str, hace_s: int, **cambios) -> Tren:
    """Tren de prueba cuyo dato tiene `hace_s` segundos de antigüedad."""
    ts = AHORA - timedelta(seconds=hace_s)
    datos = {
        "codigo_tren": "15030", "segmento": "cercanias", "fecha_salida": date(2026, 12, 2),
        "producto": "Rodalies", "linea": "R11", "origen_codigo": "71801", "destino_codigo": "79300",
        "lat": 41.38, "lon": 2.14, "posicion_estimada": False, "obsoleto": False,
        "retraso_min": 22, "ts_posicion": ts, "ts_fuente": ts, "ts_ingesta": ts, "fuente": fuente,
    }
    datos.update(cambios)
    return Tren(**datos)


# Radar: estable y con línea. Trenalia: otro segmento (MD), sin línea, con operador y rumbo.
def radar(hace_s: int, **c) -> Tren:
    return tren("radar", hace_s, **c)


def trenalia(hace_s: int, **c) -> Tren:
    base = {"segmento": "ld", "linea": None, "producto": "Regional Exprés", "operador": "Renfe",
            "rumbo": 45, "precision_m": 150, "retraso_min": 24, "lat": 41.40, "lon": 2.16, "velocidad_kmh": 90}
    return tren("trenalia", hace_s, **(base | c))


def test_un_tren_en_las_dos_flotas_de_radar_es_uno_solo():
    # T6 (2026-12-11): regionales de Rodalies, Galicia, Cantabria… salen en la flota LD y en la de Cercanías con el
    # mismo código y origen (la de Cercanías a veces solo con su tramo: otro destino). Se queda la LD (recorrido) con
    # el núcleo y la línea de la de Cercanías, para que siga saliendo al filtrar por núcleo.
    ld = radar(0, codigo_tren="71811", segmento="ld", producto="Media Distancia", linea=None, nucleo=None,
               origen_codigo="05127", destino_codigo="05150")
    cercanias = radar(0, codigo_tren="71811", segmento="cercanias", nucleo="A Coruña", linea="C1",
                      origen_codigo="05127", destino_codigo="05131")
    otro_origen = radar(0, codigo_tren="15032", segmento="cercanias", origen_codigo="71206")
    otro_ld = radar(0, codigo_tren="15032", segmento="ld", linea=None, origen_codigo="71300")
    solo = radar(0, codigo_tren="23713", origen_codigo="43005")

    fusionados = fusionar_segmentos([ld, cercanias, otro_origen, otro_ld, solo])
    assert [t.id for t in fusionados] == [ld.id, otro_origen.id, otro_ld.id, solo.id]  # el orden se conserva
    unido = fusionados[0]
    assert (unido.segmento, unido.nucleo, unido.linea, unido.destino_codigo) == ("ld", "A Coruña", "C1", "05150")


def test_es_reciente_en_el_limite():
    assert es_reciente(radar(60), AHORA)  # 60 s justos: aún vale
    assert not es_reciente(radar(61), AHORA)
    assert not es_reciente(None, AHORA)


def test_regla_1_manda_radar_y_trenalia_enriquece():
    t = consolidar(radar(10), trenalia(5), ahora=AHORA)
    assert t.fuente == "radar"
    assert t.retraso_min == 22 and t.lat == 41.38  # posición y retraso de Radar
    assert t.operador == "Renfe" and t.rumbo == 45  # lo que solo tiene Trenalia
    assert t.velocidad_kmh == 90  # Radar no la daba: se completa
    assert t.segmento == "cercanias" and t.id == "cercanias-15030-2026-12-02"  # segmento e id de Radar



class TrenConOtroCalculado(Tren):
    """Tren con un campo calculado más, como si mañana se añadiera uno al modelo."""

    @computed_field
    @property
    def retraso_h(self) -> float:
        return (self.retraso_min or 0) / 60


def test_un_campo_calculado_nuevo_no_rompe_la_consolidacion():
    """Auditoría 2026-12-09, punto 6: la copia validada debe excluir TODOS los campos calculados.

    Si solo excluyera `id`, el nuevo llegaría a model_validate y extra="forbid" lo rechazaría:
    fallarían todas las vueltas del sondeo y no se guardaría nada.
    """
    base = TrenConOtroCalculado(**radar(10).model_dump(exclude={"id"}))
    t = consolidar(base, trenalia(5), ahora=AHORA)
    assert t.operador == "Renfe" and t.retraso_h == pytest.approx(22 / 60)


def test_regla_1_no_pisa_la_velocidad_de_radar():
    assert consolidar(radar(10, velocidad_kmh=70), trenalia(5), ahora=AHORA).velocidad_kmh == 70


def test_regla_1_sin_enriquecer_si_trenalia_es_antigua():
    t = consolidar(radar(10), trenalia(300), ahora=AHORA)
    assert t.operador is None and t.rumbo is None


def test_regla_2_respaldo_conserva_lo_estable_y_actualiza_lo_vivo():
    t = consolidar(radar(120), trenalia(5), ahora=AHORA)
    assert t.fuente == "trenalia" and t.obsoleto is False
    assert t.retraso_min == 24 and t.lat == 41.40  # vivo: de Trenalia
    assert t.linea == "R11" and t.producto == "Rodalies"  # estable: de Radar
    assert t.ts_fuente == AHORA - timedelta(seconds=5)
    assert t.id == "cercanias-15030-2026-12-02"  # el id no cambia al pasar a respaldo


def test_regla_2_congelado_en_radar_que_trenalia_ve_moverse():
    # Radar lo marca 'stale' pero Trenalia lo sitúa a ~2,7 km: tiene un dato más nuevo -> respaldo.
    t = consolidar(radar(10, obsoleto=True), trenalia(5), ahora=AHORA)
    assert t.fuente == "trenalia" and t.obsoleto is False
    assert t.lat == 41.40 and t.linea == "R11"  # posición de Trenalia, lo estable de Radar


def test_regla_2_congelado_en_la_misma_posicion_sigue_obsoleto():
    # Caso real (95562, Garraf -> Montcada, congelado 80 min): Trenalia lo daba "en vivo" pero en
    # la MISMA posición. Las dos fuentes heredan el congelado de Renfe: no hay respaldo.
    t = consolidar(radar(10, obsoleto=True), trenalia(5, lat=41.38, lon=2.14), ahora=AHORA)
    assert t.fuente == "radar" and t.obsoleto is True


def test_regla_2_no_usa_posicion_de_horario():
    # Posición de horario: medida a 49 km de la real. No sustituye a un dato observado.
    t = consolidar(radar(120), trenalia(5, posicion_horario=True), ahora=AHORA)
    assert t.fuente == "radar" and t.obsoleto is True


def test_regla_3_solo_trenalia_de_horario():
    t = consolidar(None, trenalia(5, posicion_horario=True, posicion_estimada=True), ahora=AHORA)
    assert t.fuente == "trenalia" and t.obsoleto is False
    assert t.posicion_horario is True  # la UI lo dibuja con su icono propio


def test_regla_4_nada_reciente_marca_obsoleto():
    t = consolidar(radar(120), trenalia(300), ahora=AHORA)
    assert t.obsoleto is True and t.fuente == "radar"  # base Radar: tiene más campos estables
    assert consolidar(None, trenalia(300), ahora=AHORA).obsoleto is True


def test_tren_congelado_sin_trenalia_sigue_obsoleto():
    # 'stale' de Radar y sin alternativa: regla 4, se muestra el último dato marcado obsoleto.
    t = consolidar(radar(10, dato_incompleto=True, obsoleto=True), None, ahora=AHORA)
    assert t.dato_incompleto is True and t.obsoleto is True and t.fuente == "radar"


def test_sin_observaciones_falla():
    with pytest.raises(ValueError, match="ninguna observación"):
        consolidar(None, None, ahora=AHORA)


# -------------------------------------------------------------------------------------
# Emparejar fuentes: código + origen + destino
# -------------------------------------------------------------------------------------


def test_mismo_tren_si_coinciden_codigo_origen_y_destino():
    assert es_el_mismo_tren(radar(10), trenalia(5))


def test_mismo_codigo_otro_origen_no_es_el_mismo_tren():
    # Caso real (18093 R16): mismo número, otro origen; 55 min de retraso en uno y -5 en el otro.
    assert not es_el_mismo_tren(radar(10), trenalia(5, origen_codigo="78400"))


def test_mismo_codigo_y_origen_con_otro_destino_es_el_mismo_tren():
    # 2026-12-11 (15856 R2N): Radar da el tramo de Cercanías (→ 79100) y Trenalia el regional entero (→ 71801).
    # Medido (scripts/medir_emparejamiento.py): 13 trenes así; de los 12 en vivo, 9 a ≤ 10 km uno del otro.
    assert es_el_mismo_tren(radar(10), trenalia(5, destino_codigo="78400"))


def test_sin_destino_en_radar_basta_el_origen():
    assert es_el_mismo_tren(radar(10, destino_codigo=None), trenalia(5))


def test_emparejar_separa_trenes_distintos_con_el_mismo_numero():
    r = radar(10)  # cercanias-15030
    t_otro = trenalia(5, origen_codigo="78400")  # ld-15030: otro tren, otro segmento -> otro id
    pares = emparejar([r], [t_otro])
    assert (r, None) in pares and (None, t_otro) in pares


def test_emparejar_une_el_mismo_tren_y_deja_los_sueltos():
    r1, t1 = radar(10), trenalia(5)
    r2 = radar(10, codigo_tren="99999")
    t3 = trenalia(5, codigo_tren="TGV 6477", origen_codigo="71801")
    pares = emparejar([r1, r2], [t1, t3])
    assert set(map(id, (p for par in pares for p in par if p))) == set(map(id, (r1, r2, t1, t3)))
    assert (r1, t1) in pares and (r2, None) in pares and (None, t3) in pares


def test_emparejar_descarta_trenalia_si_chocaria_el_id(caplog):
    # Mismo segmento, código y fecha que un tren de Radar, pero otro trayecto: mismo id -> se descarta.
    r = radar(10, segmento="ld")
    t = trenalia(5, origen_codigo="78400")  # también ld-15030-2026-12-02
    assert emparejar([r], [t]) == [(r, None)]
    assert caplog.records[0].evento == "colision_codigo"


def test_emparejar_no_pierde_trenes_de_radar_con_el_mismo_codigo():
    """Medido (120 de 120 rondas): el mismo número circula a la vez en LD (MD) y en Cercanías.
    Los dos trenes de Radar deben llegar a la consolidación, y Trenalia se une con el de su trayecto."""
    md = radar(5, segmento="ld", origen_codigo="71801", destino_codigo="04040")
    cerc = radar(5, segmento="cercanias", origen_codigo="17000", destino_codigo="18000")
    t = trenalia(5, segmento="ld", origen_codigo="71801", destino_codigo="04040")
    pares = emparejar([md, cerc], [t])
    assert {(r.id if r else None, x.id if x else None) for r, x in pares} == {(md.id, t.id), (cerc.id, None)}

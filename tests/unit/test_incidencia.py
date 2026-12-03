"""Tests de detection/incidencia.py: incidencia oficial + trenes afectados retrasados."""

from datetime import UTC, date, datetime

from ccf.detection.incidencia import detectar_por_incidencias, trenes_afectados
from ccf.detection.modelos import UMBRALES_POR_DEFECTO, EvidenciaIncidencia
from ccf.processing.modelos import EstacionAfectada, Incidencia, Tren

AHORA = datetime(2026, 12, 2, 16, 51, tzinfo=UTC)


def incidencia(**cambios) -> Incidencia:
    """Como las reales de la base: Rodalies, nivel 'afecta', núcleo en minúsculas y solo líneas."""
    datos = {
        "id": "RODALIES_1", "fuente_original": "Rodalies (Generalitat)", "titulo": "R13: servicio alternativo",
        "texto": "...", "nivel": "afecta", "segmento": "cercanias", "nucleo": "barcelona", "lineas": ["R13"],
        "primera_vez_vista": AHORA, "activa": True, "ts_fuente": AHORA, "ts_ingesta": AHORA,
    }
    datos.update(cambios)
    return Incidencia(**datos)


def tren(codigo: str, retraso: int | None, linea: str = "R13", nucleo: str = "Barcelona", **cambios) -> Tren:
    datos = {
        "codigo_tren": codigo, "segmento": "cercanias", "fecha_salida": date(2026, 12, 2), "producto": "Rodalies",
        "linea": linea, "nucleo": nucleo, "origen_codigo": "71801", "lat": 41.4, "lon": 2.1,
        "posicion_estimada": False, "obsoleto": False, "retraso_min": retraso,
        "ts_posicion": AHORA, "ts_fuente": AHORA, "ts_ingesta": AHORA, "fuente": "radar",
    }
    datos.update(cambios)
    return Tren(**datos)


def detectar(incidencias, trenes):
    return detectar_por_incidencias(incidencias, trenes, UMBRALES_POR_DEFECTO, AHORA)


def test_afectados_por_linea_dentro_del_nucleo_sin_mayusculas():
    trenes = [tren("1", 0), tren("2", 0, linea="r13"), tren("3", 0, nucleo="Madrid"), tren("4", 0, linea="R14")]
    assert [t.codigo_tren for t in trenes_afectados(incidencia(), trenes)] == ["1", "2"]


def test_afectados_tambien_por_tren_o_estacion():
    inc = incidencia(lineas=[], trenes=["9"], estaciones=[EstacionAfectada(nombre="Sants", codigo="71801")])
    trenes = [tren("9", 0, linea="R2"), tren("8", 0, linea="R2", proxima_estacion_codigo="71801"),
              tren("7", 0, linea="R2")]
    assert [t.codigo_tren for t in trenes_afectados(inc, trenes)] == ["9", "8"]


def test_un_tren_retrasado_basta_y_la_severidad_es_la_del_peor():
    [a] = detectar([incidencia()], [tren("1", 20), tren("2", 3)])  # 20 >= 15 (aviso Cercanías); 3 no cuenta
    assert (a.severidad, a.trenes, a.clave) == ("aviso", ["cercanias-1-2026-12-02"], "RODALIES_1")
    assert isinstance(a.evidencia, EvidenciaIncidencia)
    [g] = detectar([incidencia()], [tren("1", 20), tren("2", 35)])  # 35 >= 30 (grave)
    assert g.severidad == "grave"
    assert [r.retraso_min for r in g.evidencia.trenes_retrasados] == [35, 20]  # el peor primero


def test_sin_trenes_retrasados_no_hay_alerta():
    assert detectar([incidencia()], [tren("1", 5), tren("2", None), tren("3", 40, obsoleto=True)]) == []


def test_solo_incidencias_activas_que_afectan():
    trenes = [tren("1", 40)]
    for cambios in ({"nivel": "aviso"}, {"nivel": "info"}, {"activa": False}):
        assert detectar([incidencia(**cambios)], trenes) == []


def test_una_obra_que_afecta_tambien_cuenta_y_lo_dice():
    [a] = detectar([incidencia(es_obra=True)], [tren("1", 38)])  # como la R7+R4 de la base real
    assert a.titulo.startswith("Obra") and a.severidad == "grave"

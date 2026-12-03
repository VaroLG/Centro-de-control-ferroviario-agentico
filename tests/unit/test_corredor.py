"""Tests de detection/corredor.py: varios trenes retrasados a la vez en el mismo corredor."""

from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from ccf.detection.corredor import corredor_de, detectar_corredores
from ccf.detection.modelos import UMBRALES_POR_DEFECTO, EvidenciaCorredor
from ccf.processing.modelos import Tren

AHORA = datetime(2026, 12, 2, 13, 27, tzinfo=UTC)


def cerc(codigo: str, retraso: int, linea: str = "R4", nucleo: str = "Barcelona", **cambios) -> Tren:
    datos = {
        "codigo_tren": codigo, "segmento": "cercanias", "fecha_salida": date(2026, 12, 2), "producto": "Rodalies",
        "linea": linea, "nucleo": nucleo, "origen_codigo": "71801", "lat": 41.4, "lon": 2.1,
        "posicion_estimada": False, "obsoleto": False, "retraso_min": retraso,
        "ts_posicion": AHORA, "ts_fuente": AHORA, "ts_ingesta": AHORA, "fuente": "radar",
    }
    datos.update(cambios)
    return Tren(**datos)


def ld(codigo: str, retraso: int, ultima: str = "04040", proxima: str = "60000", **cambios) -> Tren:
    return cerc(codigo, retraso, segmento="ld", producto="AVE", linea=None, nucleo=None,
                ultima_estacion_codigo=ultima, proxima_estacion_codigo=proxima, **cambios)


def detectar(trenes):
    return detectar_corredores(trenes, UMBRALES_POR_DEFECTO, AHORA)


def test_clave_de_corredor():
    assert corredor_de(cerc("1", 0)) == ("cercanias", "Barcelona", "R4")
    # Los dos sentidos del trayecto son el mismo corredor.
    assert corredor_de(ld("1", 0, "60000", "04040")) == corredor_de(ld("2", 0, "04040", "60000"))
    assert corredor_de(ld("1", 0, proxima=None)) is None
    assert corredor_de(cerc("1", 0, linea=None)) is None


def test_cercanias_necesita_tres_retrasados_en_la_misma_linea():
    assert detectar([cerc("1", 20), cerc("2", 20)]) == []  # 2 < 3
    assert detectar([cerc("1", 20), cerc("2", 20), cerc("3", 20, nucleo="Madrid")]) == []  # otra C/R en otro núcleo
    [a] = detectar([cerc("1", 20), cerc("2", 30), cerc("3", 16), cerc("4", 5)])  # el de 5 min no cuenta
    assert (a.severidad, a.clave, len(a.trenes)) == ("aviso", "cercanias-Barcelona-R4", 3)
    assert a.evidencia.trenes_retrasados[0].retraso_min == 30  # el peor primero


def test_grave_con_el_doble_de_trenes():
    # La R4 de Barcelona del notebook 03 §6: 7 trenes a más de 15 min.
    [a] = detectar([cerc(str(i), 20) for i in range(7)])
    assert a.severidad == "grave"


def test_ld_dos_trenes_en_el_mismo_trayecto_en_sentidos_opuestos():
    [a] = detectar([ld("1", 35, "04040", "60000"), ld("2", 40, "60000", "04040")])
    assert (a.clave, a.estaciones, a.severidad) == ("ld-04040-60000", ["04040", "60000"], "aviso")


def test_obsoletos_y_por_debajo_del_aviso_no_cuentan():
    assert detectar([ld("1", 35), ld("2", 25)]) == []  # 25 < 30 (aviso LD)
    assert detectar([ld("1", 35), ld("2", 40, obsoleto=True)]) == []


def test_evidencia_incompleta_falla():
    with pytest.raises(ValidationError, match="núcleo y línea"):
        EvidenciaCorredor(segmento="cercanias", nucleo="Madrid", ts=AHORA, minimo_trenes=3, aviso_min=15,
                          trenes_retrasados=[{"tren_id": "x", "retraso_min": 20}])

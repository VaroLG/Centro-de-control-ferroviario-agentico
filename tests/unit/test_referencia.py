"""Tests de detection/referencia.py: del CSV de Trenalia a la tabla de "lo normal" (sin red ni base)."""

from datetime import datetime

import pandas as pd
import pytest

from ccf.detection.modelos import ReferenciaRetraso
from ccf.detection.referencia import (
    N_MIN,
    Referencias,
    calcular_referencia,
    mes_anterior,
    observaciones_por_parada,
    umbral_inusual,
)


def viajes(*filas: tuple[str, str, str]) -> pd.DataFrame:
    """Mini CSV journeys: (id, product, stops). Solo las columnas que usa el cálculo."""
    return pd.DataFrame(filas, columns=["id", "product", "stops"])


def ref(nivel: str, clave: str, estacion: str = "04040", p95: float = 8.0) -> ReferenciaRetraso:
    return ReferenciaRetraso(nivel=nivel, clave=clave, estacion_codigo=estacion, p95_min=p95, n=25, mes="2026-11")


def test_observaciones_una_por_parada_y_codigos_a_5_digitos():
    obs = observaciones_por_parada(viajes(("04086", "AVE", "4040:3|71801:-1"), ("00194", "Alvia", None)))
    assert obs.to_dict("records") == [
        {"tren": "04086", "producto": "AVE", "estacion": "04040", "retraso_min": 3},
        {"tren": "04086", "producto": "AVE", "estacion": "71801", "retraso_min": -1},
    ]


def test_elemento_ilegible_se_descarta():
    obs = observaciones_por_parada(viajes(("04086", "AVE", "4040:3|basura|71801:x")))
    assert list(obs["estacion"]) == ["04040"]


def test_p95_por_tren_y_por_producto_con_minimo_de_observaciones():
    # 20 días del tren 04086 en 04040 (retrasos 0..19) y solo 5 días del 09725.
    dias = [("04086", "AVE", f"04040:{d}") for d in range(N_MIN)] + [("09725", "AVE", "04040:50")] * 5
    filas = calcular_referencia(viajes(*dias), "2026-11")
    por_clave = {(f.nivel, f.clave): f for f in filas}
    # Mismo cálculo que pandas (interpolación lineal): p95 de 0..19 = 18,05 (se guarda con 1 decimal).
    assert por_clave[("tren", "04086")].p95_min == pytest.approx(18.05, abs=0.06)
    assert por_clave[("tren", "04086")].n == N_MIN
    assert ("tren", "09725") not in por_clave  # 5 observaciones < N_MIN
    assert por_clave[("producto", "AVE")].n == N_MIN + 5  # el producto junta los dos trenes
    assert {f.mes for f in filas} == {"2026-11"}


def test_umbral_inusual_es_p95_mas_5_con_minimo_10():
    assert umbral_inusual(ref("tren", "04086", p95=30)) == 35
    assert umbral_inusual(ref("tren", "04086", p95=1)) == 10  # tren puntualísimo: manda el mínimo


def test_buscar_prefiere_el_tren_y_si_no_el_producto():
    refs = Referencias([ref("tren", "04086", p95=20), ref("producto", "AVE", p95=8)])
    assert refs.buscar("04086", "AVE", "04040").nivel == "tren"
    assert refs.buscar("03141", "AVE", "04040").nivel == "producto"
    assert refs.buscar("03141", "AVE", "71801") is None  # otra estación: no hay referencia


def test_buscar_traduce_productos_de_radar():
    refs = Referencias([ref("producto", "AVE"), ref("producto", "Regional Exprés")])
    assert refs.buscar("00001", "Alta Velocidad", "04040") is not None  # notebook 03 §1f: 31 de 31
    assert refs.buscar("00002", "Regional Express", "04040") is not None
    assert refs.buscar("00003", "REGIONAL", "04040") is None  # ambiguo: no se traduce
    assert refs.buscar("00004", None, "04040") is None


@pytest.mark.parametrize(("ahora", "esperado"), [
    (datetime(2026, 12, 3, 10, 0), "2026-11"),
    (datetime(2027, 1, 15, 10, 0), "2026-12"),  # en enero, el mes cerrado es diciembre del año anterior
])
def test_mes_anterior(ahora, esperado):
    assert mes_anterior(ahora) == esperado

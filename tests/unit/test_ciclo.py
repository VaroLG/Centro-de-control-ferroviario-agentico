"""Tests de detection/ciclo.py: abrir, actualizar y cerrar alertas entre vueltas."""

from datetime import UTC, datetime, timedelta

import pytest

from ccf.detection.ciclo import GRACIA, ciclo_de_vida
from ccf.detection.modelos import Alerta, EvidenciaRetraso

T0 = datetime(2026, 12, 2, 16, 0, tzinfo=UTC)
TREN = "ld-04086-2026-12-02"


def detectada(instante: datetime, retraso: int = 35, severidad: str = "aviso", tren: str = TREN) -> Alerta:
    """Lo que devuelve la regla de retraso en una vuelta (primera_vez = ultima_vez = hora del dato)."""
    ev = EvidenciaRetraso(tren_id=tren, retraso_min=retraso, ts=instante, aviso_min=30, grave_min=60)
    return Alerta(evidencia=ev, severidad=severidad, titulo=f"{retraso} min", segmento="ld", trenes=[tren],
                  primera_vez=instante, ultima_vez=instante)


def activas(*alertas: Alerta) -> dict:
    return {(a.tipo, a.clave): a for a in alertas}


def test_detectada_nueva_se_abre():
    c = ciclo_de_vida({}, [detectada(T0)], T0)
    assert (c.nuevas, c.cerradas, c.activas) == (1, 0, 1)
    assert c.a_guardar[0].activa


def test_detectada_otra_vez_actualiza_la_misma():
    previa = detectada(T0)
    c = ciclo_de_vida(activas(previa), [detectada(T0 + timedelta(seconds=10), retraso=65, severidad="grave")],
                      T0 + timedelta(seconds=10))
    a = c.a_guardar[0]
    assert (c.nuevas, c.activas) == (0, 1)
    assert a.id == previa.id and a.primera_vez == T0  # misma alerta: conserva su id e inicio
    assert (a.severidad, a.severidad_max, a.evidencia.retraso_min) == ("grave", "grave", 65)
    assert a.ultima_vez == T0 + timedelta(seconds=10)


def test_al_mejorar_baja_la_severidad_pero_recuerda_la_peor():
    previa = detectada(T0, retraso=65, severidad="grave")
    c = ciclo_de_vida(activas(previa), [detectada(T0 + timedelta(seconds=10), retraso=40)], T0 + timedelta(seconds=10))
    assert (c.a_guardar[0].severidad, c.a_guardar[0].severidad_max) == ("aviso", "grave")


def test_sin_detectar_dentro_de_la_gracia_sigue_activa_sin_guardar():
    c = ciclo_de_vida(activas(detectada(T0)), [], T0 + GRACIA - timedelta(seconds=1))
    assert (c.a_guardar, c.cerradas, c.activas) == ([], 0, 1)


def test_sin_detectar_pasada_la_gracia_se_cierra():
    ahora = T0 + GRACIA
    c = ciclo_de_vida(activas(detectada(T0)), [], ahora)
    assert (c.cerradas, c.activas) == (1, 0)
    assert not c.a_guardar[0].activa and c.a_guardar[0].cerrada_en == ahora


def test_caida_momentanea_no_abre_otra_alerta():
    # Vuelve a detectarse antes de que pase la gracia (p. ej. el retraso cayó a 0 una lectura): misma alerta.
    previa = detectada(T0)
    c1 = ciclo_de_vida(activas(previa), [], T0 + timedelta(seconds=40))
    c2 = ciclo_de_vida(activas(previa), [detectada(T0 + timedelta(seconds=50))], T0 + timedelta(seconds=50))
    assert c1.cerradas == 0 and c2.nuevas == 0 and c2.a_guardar[0].id == previa.id


def test_reaparece_tras_cerrarse_es_otra_alerta():
    cerrada = ciclo_de_vida(activas(detectada(T0)), [], T0 + GRACIA).a_guardar[0]
    nueva = ciclo_de_vida({}, [detectada(T0 + timedelta(minutes=10))], T0 + timedelta(minutes=10)).a_guardar[0]
    assert cerrada.clave == nueva.clave and cerrada.id != nueva.id


def test_misma_alerta_dos_veces_en_una_vuelta_falla():
    with pytest.raises(ValueError, match="dos veces"):
        ciclo_de_vida({}, [detectada(T0), detectada(T0)], T0)

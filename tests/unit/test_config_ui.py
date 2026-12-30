"""Ajustes de ccf.config: dirección de la API, periodo de refresco del panel y retención del historial."""

import pytest

from ccf.config import api_url, retencion_dias, ui_refresco_s


def test_api_url_por_defecto(monkeypatch):
    monkeypatch.delenv("CCF_API_URL", raising=False)
    assert api_url() == "http://127.0.0.1:8000"


def test_api_url_quita_la_barra_final(monkeypatch):
    # Con barra final, "api_url() + '/estado'" daría "//estado": se normaliza una sola vez, aquí.
    monkeypatch.setenv("CCF_API_URL", "http://api:8000/")
    assert api_url() == "http://api:8000"


def test_refresco_por_defecto_y_configurable(monkeypatch):
    monkeypatch.delenv("CCF_UI_REFRESCO_S", raising=False)
    assert ui_refresco_s() == 10
    monkeypatch.setenv("CCF_UI_REFRESCO_S", "5")
    assert ui_refresco_s() == 5


def test_retencion_apagada_por_defecto_y_nunca_negativa(monkeypatch):
    monkeypatch.delenv("CCF_RETENCION_DIAS", raising=False)
    assert retencion_dias() == 0  # sin pedirlo, no se borra nada
    monkeypatch.setenv("CCF_RETENCION_DIAS", "-7")  # borraría hasta el futuro: todo
    with pytest.raises(ValueError):
        retencion_dias()

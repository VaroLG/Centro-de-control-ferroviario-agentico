"""Ajustes de la UI (fase 5) en ccf.config: dirección de la API y periodo de refresco del panel."""

from ccf.config import api_url, ui_refresco_s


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

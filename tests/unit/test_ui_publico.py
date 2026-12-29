"""Tests de lo que cambia al publicar el panel en internet (ADR 0015): aforo, chat oculto y pie de fuentes."""

import pytest

pytest.importorskip("streamlit")

from falsos_ui import ClienteFalso  # noqa: E402
from test_ui_app import _app  # noqa: E402

from ccf.ui import aforo  # noqa: E402


@pytest.fixture(autouse=True)
def _aforo_vacio(monkeypatch):
    """El contador es global al proceso: cada test empieza con uno vacío."""
    monkeypatch.setattr(aforo, "_dentro", aforo.Counter())


def test_aforo_total_y_sitio_que_se_libera():
    aforo.entrar("a", maximo=2)
    aforo.entrar("b", maximo=2)
    with pytest.raises(aforo.PanelLleno):
        aforo.entrar("c", maximo=2)
    aforo.salir("a")
    aforo.entrar("c", maximo=2)  # el sitio de "a" queda libre


def test_una_sola_ip_no_puede_llenar_el_panel():
    for _ in range(aforo.MAX_POR_IP):
        aforo.entrar("1.2.3.4", maximo=100)
    with pytest.raises(aforo.PanelLleno):
        aforo.entrar("1.2.3.4", maximo=100)
    aforo.entrar("5.6.7.8", maximo=100)  # los demás siguen entrando


def test_sin_ip_conocida_solo_cuenta_el_total():
    """En local no hay Cloudflare delante: todas las visitas llegan sin IP y no deben tratarse como una persona."""
    for _ in range(aforo.MAX_POR_IP + 1):
        aforo.entrar(None, maximo=100)


def test_panel_lleno_avisa_y_no_pide_datos(monkeypatch):
    monkeypatch.setenv("CCF_UI_MAX_SESIONES", "1")
    aforo.entrar("otra", maximo=1)
    at = _app(ClienteFalso()).run()
    assert not at.exception
    assert any("lleno" in str(w.value) for w in at.warning)
    assert not at.tabs  # ni mapa ni tablas: una visita rechazada no gasta CPU


def test_quien_ya_esta_dentro_no_se_queda_fuera_al_volver_a_ejecutar(monkeypatch):
    monkeypatch.setenv("CCF_UI_MAX_SESIONES", "1")
    at = _app(ClienteFalso()).run()
    at.run()  # cada clic vuelve a ejecutar el script: no debe ocupar un segundo sitio
    assert at.tabs and not at.warning


def test_sin_limite_por_defecto(monkeypatch):
    monkeypatch.delenv("CCF_UI_MAX_SESIONES", raising=False)
    assert _app(ClienteFalso()).run().tabs
    assert not aforo._dentro


@pytest.mark.parametrize(("valor", "paginas"), [("", 2), ("si", 2), ("no", 1)])
def test_chat_se_puede_ocultar(monkeypatch, valor, paginas):
    import streamlit as st

    monkeypatch.setenv("CCF_UI_CHAT", valor)
    vistas = []
    original = st.navigation
    monkeypatch.setattr(st, "navigation", lambda p, **k: vistas.append(p) or original(p, **k))
    assert not _app(ClienteFalso()).run().exception
    assert len(vistas[0]) == paginas


def test_pie_con_las_fuentes_y_aviso_de_no_oficial():
    """Lo exigen las licencias de los datos (ADR 0007 §4)."""
    pie = "\n".join(str(c.value) for c in _app(ClienteFalso()).run().caption)
    for texto in ("Origen de los datos: Renfe Operadora", "radardetrenes.com", "trenalia.org", "CC BY 4.0",
                  "OpenStreetMap", "no oficial"):
        assert texto in pie, texto

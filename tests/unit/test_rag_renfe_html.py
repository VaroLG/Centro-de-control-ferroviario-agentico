"""Tests del cargador de la web de puntualidad de Renfe (src/ccf/rag/cargadores/renfe_html.py).

HTML SINTÉTICO con la misma estructura que la página real (desplegables `<rf-item label>` anidados):
el texto de Renfe no se puede subir al repo.
"""

import pytest

pytest.importorskip("bs4")  # extra `rag`

from ccf.rag.cargadores.renfe_html import secciones_desde_html  # noqa: E402

HTML = """
<html><body><h1>Compromiso de puntualidad</h1>
<rf-item label="¿Cuál es nuestro compromiso de puntualidad?" heading-aria-level="3">
  <p>Según el <strong>tiempo de retraso</strong> y el tipo de tren.</p>
  <rf-item label="- Servicios Comerciales">
    <p>Los servicios comerciales tienen estas indemnizaciones:</p>
    <ul><li>Retraso de 60 minutos: 50%</li><li>Retraso de 90 minutos: 100%</li></ul>
    <table><tr><th>Tren</th><th>Retraso</th></tr><tr><td>AVE</td><td>60 min</td></tr></table>
  </rf-item>
</rf-item>
<rf-item label="¿Cuál es el plazo para solicitar una indemnización?"><p>Hasta 3 meses<br>desde el viaje.</p></rf-item>
<rf-item label="Vacío"><script>var x = 1;</script></rf-item>
</body></html>
"""


@pytest.fixture(scope="module")
def secciones():
    return {s.seccion: s for s in secciones_desde_html(HTML, "renfe_puntualidad")}


def test_una_seccion_por_desplegable_con_texto(secciones):
    assert list(secciones) == [
        "¿Cuál es nuestro compromiso de puntualidad?",
        "Servicios Comerciales",  # sin el guion de la web
        "¿Cuál es el plazo para solicitar una indemnización?",
    ]


def test_el_padre_no_incluye_el_texto_de_los_anidados(secciones):
    assert secciones["¿Cuál es nuestro compromiso de puntualidad?"].texto == "Según el tiempo de retraso y el tipo de tren."


def test_anidado_con_ruta_listas_y_tablas(secciones):
    s = secciones["Servicios Comerciales"]
    assert s.ruta == ["¿Cuál es nuestro compromiso de puntualidad?"]
    assert s.texto.splitlines() == [
        "Los servicios comerciales tienen estas indemnizaciones:",
        "Retraso de 60 minutos: 50%",
        "Retraso de 90 minutos: 100%",
        "Tren | Retraso",
        "AVE | 60 min",
    ]


def test_saltos_de_linea(secciones):
    assert secciones["¿Cuál es el plazo para solicitar una indemnización?"].texto == "Hasta 3 meses\ndesde el viaje."

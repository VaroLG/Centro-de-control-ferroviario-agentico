"""Tests del cargador del XML del BOE (src/ccf/rag/cargadores/boe_xml.py; diseno_rag R3, R11).

Las fixtures son recortes REALES de los XML consolidados del RCF y la LSF (legislación: se pueden subir),
con los casos obligatorios: redacción anterior dentro de una nota, derogado, artículo solo con figuras,
bloques caducados y numeraciones especiales. Los casos que el recorte no tiene (versión futura, número
repetido) se prueban con XML mínimos escritos aquí.
"""

from datetime import date
from pathlib import Path

import pytest

from ccf.rag.cargadores.boe_xml import RE_ARTICULO, TEXTO_SOLO_FIGURAS, cargar_boe_xml

FIXTURES = Path(__file__).parent.parent / "fixtures" / "rag"
HOY = date(2026, 12, 4)  # fecha fija: qué versiones están en vigor no depende de cuándo se pasen los tests


@pytest.fixture(scope="module")
def rcf():
    return {s.seccion: s for s in cargar_boe_xml(FIXTURES / "boe_rcf_recorte.xml", "rcf", hoy=HOY)}


@pytest.fixture(scope="module")
def lsf():
    return {s.seccion: s for s in cargar_boe_xml(FIXTURES / "boe_lsf_recorte.xml", "lsf", hoy=HOY)}


# ------------------------------------------------------------------ detección del número de artículo


@pytest.mark.parametrize(
    ("parrafo", "numero"),
    [
        ("2.1.2.7. Parada.", "2.1.2.7"),
        ("2.1.2.7 Parada.", "2.1.2.7"),  # sin punto final tras el número (caso real)
        ("2ET1.4.2.4. Señales.", "2ET1.4.2.4"),
        ("5AN1.1.5.3. Prescripciones comunes.", "5AN1.1.5.3"),
        ("5AN1.AP1.1. Arquitectura del sistema.", "5AN1.AP1.1"),
        ("Crit SGS1.1. Criterios para la implantación.", "Crit SGS1.1"),
    ],
)
def test_reconoce_numeros_de_articulo(parrafo, numero):
    assert RE_ARTICULO.match(parrafo)["num"] == numero


@pytest.mark.parametrize("parrafo", ["1. Ordena: parar.", "1.2 Algo", "a) la señal siguiente", "2024. Año"])
def test_no_confunde_apartados_con_articulos(parrafo):
    assert RE_ARTICULO.match(parrafo) is None


# ------------------------------------------------------------------ RCF (encabezados con artículos dentro)


def test_rcf_articulo_con_su_ruta(rcf):
    s = rcf["2.1.2.7"]
    assert s.titulo == "Parada"
    assert s.ruta == [
        "ANEXO I. REGLAMENTO DE CIRCULACIÓN FERROVIARIA",
        "LIBRO SEGUNDO. SEÑALES FERROVIARIAS",
        "CAPÍTULO 1. SEÑALES FERROVIARIAS COMUNES PARA LA RFIG",
        "Sección 2. Señales fijas fundamentales.",
    ]
    assert s.fecha_version == date(2023, 10, 12)  # redacción del RD 606/2023, la última en vigor


def test_rcf_2_1_2_7_sin_la_redaccion_anterior_ni_notas(rcf):
    # La redacción antigua viene dentro de la nota "Téngase en cuenta…": no debe colarse.
    texto = rcf["2.1.2.7"].texto
    assert "Ordenan: Parar ante la señal sin rebasarla." in texto  # redacción de 2023
    assert "Redacción anterior" not in texto
    assert "Téngase en cuenta" not in texto
    assert "Ref. BOE" not in texto


def test_rcf_un_articulo_por_numero(rcf):
    assert "2.1.2.6" in rcf and "2.1.2.7" in rcf
    assert "2.1.2.6" not in rcf["2.1.2.7"].texto  # cada artículo acaba donde empieza el siguiente


def test_rcf_articulo_solo_con_figuras_se_indexa_con_aviso(rcf):
    s = rcf["2.1.3.14"]
    assert s.titulo == "Indicadoras en cambiadores de anchos"
    assert s.texto == TEXTO_SOLO_FIGURAS


def test_rcf_bloques_caducados_no_se_indexan(rcf):
    # La ET1 antigua (Control de Circulación por Radio, caducada en 2018) y la actual (Bloqueo Eléctrico
    # Manual) usan los mismos números: solo debe quedar la actual, con el número limpio.
    s = rcf["4ET1.1.1.1"]
    assert "BLOQUEO ELÉCTRICO MANUAL" in s.ruta[1]
    assert all("RADIO" not in nivel for sec in rcf.values() for nivel in sec.ruta)
    assert not any("·" in nombre for nombre in rcf)


def test_rcf_disposicion_sin_ruta(rcf):
    assert rcf["Disposición final séptima"].ruta == []
    assert rcf["Disposición final séptima"].titulo == "Entrada en vigor"


# ------------------------------------------------------------------ LSF (un artículo por bloque)


def test_lsf_usa_la_ultima_version(lsf):
    s = lsf["art. 19"]
    assert s.fecha_version == date(2018, 12, 28)  # 2ª versión (RDL 23/2018)
    assert s.titulo == "Contenido y alcance de la administración de las infraestructuras ferroviarias"
    assert s.ruta[0].startswith("TÍTULO II")
    assert "Se modifican" not in s.texto  # nota de consolidación fuera


def test_lsf_derogado_se_indexa_marcado(lsf):
    s = lsf["art. 72"]
    assert s.vigente is False
    assert s.titulo == "La Comisión de investigación de accidentes ferroviarios"
    assert s.texto == "(Derogado)"
    assert lsf["art. 19"].vigente is True


def test_lsf_disposicion_cierra_la_ruta_del_ultimo_titulo(lsf):
    assert lsf["Disposición adicional primera"].ruta == []


def test_lsf_anexo_sin_articulos_es_una_seccion(lsf):
    s = lsf["anexo I"]
    assert s.titulo == "Definiciones"
    assert s.texto.startswith("1. Adjudicación")


def test_lsf_preambulo(lsf):
    assert "preámbulo" in lsf


# ------------------------------------------------------------------ casos sintéticos


def _xml(tmp_path, bloques: str) -> Path:
    archivo = tmp_path / "norma.xml"
    archivo.write_text(f'<?xml version="1.0" encoding="utf-8"?><response><data><texto>{bloques}</texto></data></response>', encoding="utf-8")  # fmt: skip
    return archivo


def test_version_futura_no_se_usa(tmp_path):
    archivo = _xml(
        tmp_path,
        '<bloque id="a1" tipo="precepto" titulo="Artículo 1">'
        '<version fecha_vigencia="20200101"><p class="articulo">Artículo 1. Objeto.</p><p class="parrafo">Texto en vigor.</p></version>'
        '<version fecha_vigencia="20300101"><p class="articulo">Artículo 1. Objeto.</p><p class="parrafo">Texto futuro.</p></version>'
        "</bloque>",
    )
    (s,) = cargar_boe_xml(archivo, "x", hoy=HOY)
    assert s.texto == "Texto en vigor."
    assert s.fecha_version == date(2020, 1, 1)


def test_numero_repetido_en_el_mismo_bloque_se_queda_el_primero(tmp_path, caplog):
    archivo = _xml(
        tmp_path,
        '<bloque id="s1" tipo="encabezado" titulo="Sección 1"><version fecha_vigencia="20200101">'
        '<p class="seccion">Sección 1. Prueba</p>'
        '<p class="parrafo_2">1.1.1.1. Uno.</p><p class="parrafo">Bueno.</p>'
        '<p class="parrafo_2">1.1.1.1. Uno.</p><p class="parrafo">Repetido.</p>'
        "</version></bloque>",
    )
    secciones = cargar_boe_xml(archivo, "x", hoy=HOY)
    assert [s.texto for s in secciones] == ["Bueno."]
    assert "dos veces" in caplog.text


def test_numero_repetido_en_bloques_distintos_se_distingue(tmp_path):
    archivo = _xml(
        tmp_path,
        '<bloque id="l1" tipo="encabezado" titulo="L1"><version fecha_vigencia="20200101"><p class="libro_num">LIBRO UNO</p><p class="libro_tit">SEÑALES</p></version></bloque>'
        '<bloque id="s1" tipo="encabezado" titulo="S1"><version fecha_vigencia="20200101"><p class="parrafo_2">1.1.1.1. A.</p><p class="parrafo">a</p></version></bloque>'
        '<bloque id="l2" tipo="encabezado" titulo="L2"><version fecha_vigencia="20200101"><p class="libro_num">LIBRO DOS</p><p class="libro_tit">BLOQUEOS</p></version></bloque>'
        '<bloque id="s2" tipo="encabezado" titulo="S2"><version fecha_vigencia="20200101"><p class="parrafo_2">1.1.1.1. B.</p><p class="parrafo">b</p></version></bloque>',
    )
    assert [s.seccion for s in cargar_boe_xml(archivo, "x", hoy=HOY)] == ["1.1.1.1", "1.1.1.1 · Bloqueos"]

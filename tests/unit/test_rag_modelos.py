"""Tests de los modelos y del catálogo del RAG (src/ccf/rag/modelos.py, catalogo.py)."""

from datetime import date

import pytest
from pydantic import ValidationError

from ccf.rag.catalogo import CARPETA_KNOWLEDGE_BASE, DOCUMENTOS
from ccf.rag.modelos import Fragmento, Seccion


def test_catalogo_tiene_los_7_documentos_del_yaml():
    # Mismas claves que el YAML de evaluación (R2, R9): si no, la evaluación no podría casar referencias.
    assert set(DOCUMENTOS) == {"rcf", "lsf", "ue", "renfe_ccgt", "renfe_puntualidad", "ouigo_cgt", "iryo_cgt"}


def test_operador_solo_en_documentos_de_operadores():
    # Antiobjetivo: dar condiciones de un operador para otro. Las normas generales no tienen operador.
    assert {c: d.operador for c, d in DOCUMENTOS.items() if d.operador} == {
        "renfe_ccgt": "Renfe",
        "renfe_puntualidad": "Renfe",
        "ouigo_cgt": "Ouigo",
        "iryo_cgt": "Iryo",
    }


def test_rutas_del_catalogo_apuntan_dentro_de_knowledge_base():
    for ficha in DOCUMENTOS.values():
        assert not ficha.archivo.startswith("/")
        assert (CARPETA_KNOWLEDGE_BASE / ficha.archivo).suffix in {".xml", ".pdf", ".html"}


def test_seccion_encabezado_y_texto_obligatorio():
    s = Seccion(doc="rcf", seccion="2.1.2.7", titulo="Parada", texto="1. Ordenan: Parar ante la señal.")
    assert s.encabezado == "2.1.2.7 Parada"
    with pytest.raises(ValidationError):
        Seccion(doc="rcf", seccion="2.1.2.7", texto="")


def test_fragmento_da_su_cita():
    f = Fragmento(
        id="ue:art. 19#0",
        doc="ue",
        titulo_doc="Reglamento (UE) 2021/782",
        ruta="Reglamento (UE) 2021/782 › art. 19 Indemnización",
        seccion="art. 19",
        pagina=19,
        ambito="viajeros",
        fecha_version=date(2023, 6, 7),
        url_origen="https://eur-lex.europa.eu/eli/reg/2021/782/oj?locale=es",
        texto="1. Sin perder el derecho al transporte…",
    )
    assert f.cita().texto == "Reglamento (UE) 2021/782, art. 19 (pág. 19)"


def test_fragmento_rechaza_operador_desconocido():
    with pytest.raises(ValidationError):
        Fragmento(
            id="x:1#0", doc="x", titulo_doc="X", ruta="X", seccion="1", ambito="viajeros",
            operador="Alsa", url_origen="https://x", texto="t",
        )  # fmt: skip

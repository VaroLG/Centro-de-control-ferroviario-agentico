"""Tests del troceado (src/ccf/rag/troceado.py; diseno_rag R3, R4)."""

from datetime import date

import pytest

from ccf.rag.catalogo import DOCUMENTOS
from ccf.rag.modelos import Seccion
from ccf.rag.troceado import dividir_texto, texto_para_indexar, trocear


def test_texto_corto_un_solo_trozo():
    assert dividir_texto("Parar ante la señal.", maximo=100, solapamiento=20) == ["Parar ante la señal."]


def test_corta_por_parrafos_sin_pasarse_del_maximo():
    parrafos = [f"Párrafo {i} " + "x" * 40 for i in range(10)]  # ~50 caracteres cada uno
    trozos = dividir_texto("\n".join(parrafos), maximo=160, solapamiento=60)
    assert all(len(t) <= 160 for t in trozos)
    assert len(trozos) > 1
    # Todo el texto original está en algún trozo, y en orden.
    assert [p for p in parrafos if not any(p in t for t in trozos)] == []


def test_solapamiento_repite_el_final_del_trozo_anterior():
    parrafos = [f"P{i} " + "y" * 45 for i in range(8)]
    trozos = dividir_texto("\n".join(parrafos), maximo=160, solapamiento=60)
    for anterior, siguiente in zip(trozos, trozos[1:], strict=False):
        ultimo = anterior.split("\n")[-1]
        assert siguiente.startswith(ultimo)  # la última pieza del anterior abre el siguiente


def test_parrafo_largo_se_corta_por_frases_y_no_en_abreviaturas():
    frases = [f"Según el art. {i} del Reglamento, el viajero tiene derecho a reclamar." for i in range(6)]
    trozos = dividir_texto(" ".join(frases), maximo=150, solapamiento=0)
    assert all(len(t) <= 150 for t in trozos)
    assert all(not t.endswith("art.") for t in trozos)


def test_frase_enorme_se_corta_por_palabras():
    trozos = dividir_texto("palabra " * 100, maximo=100, solapamiento=0)
    assert all(len(t) <= 100 for t in trozos)
    assert " ".join(trozos).split() == ["palabra"] * 100


def test_solapamiento_mayor_que_el_maximo_es_un_error():
    with pytest.raises(ValueError):
        dividir_texto("x", maximo=100, solapamiento=100)


def test_trocear_copia_los_datos_del_documento_y_numera_las_partes():
    seccion = Seccion(
        doc="lsf",
        seccion="art. 72",
        titulo="La Comisión de investigación de accidentes ferroviarios",
        ruta=["TÍTULO V. La seguridad ferroviaria"],
        texto="(Derogado)",
        vigente=False,
        fecha_version=date(2024, 8, 22),
    )
    (f,) = trocear([seccion], DOCUMENTOS["lsf"])
    assert f.id == "lsf:art. 72#0"
    assert (f.parte, f.total_partes, f.vigente, f.ambito, f.operador) == (0, 1, False, "sector", None)
    assert f.ruta == "LSF › TÍTULO V. La seguridad ferroviaria › art. 72 La Comisión de investigación de accidentes ferroviarios"
    assert texto_para_indexar(f) == f"{f.ruta}\n(Derogado)"


def test_trocear_seccion_larga_ids_estables_y_operador():
    seccion = Seccion(doc="iryo_cgt", seccion="13.3", titulo="Retrasos", texto="\n".join(["z" * 90] * 6))
    fragmentos = trocear([seccion], DOCUMENTOS["iryo_cgt"], maximo=200, solapamiento=50)
    assert [f.id for f in fragmentos] == [f"iryo_cgt:13.3#{n}" for n in range(len(fragmentos))]
    assert {f.total_partes for f in fragmentos} == {len(fragmentos)}
    assert {f.operador for f in fragmentos} == {"Iryo"}
    assert fragmentos[0].fecha_version == DOCUMENTOS["iryo_cgt"].fecha_version  # la del documento

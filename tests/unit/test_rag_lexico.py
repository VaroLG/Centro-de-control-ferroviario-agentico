"""Tests de la parte léxica (src/ccf/rag/lexico.py; diseno_rag R6, R11)."""

import pytest

pytest.importorskip("Stemmer")  # PyStemmer, extra `rag`

from ccf.rag.lexico import (  # noqa: E402
    K1,
    B,
    CodificadorBM25,
    CodificadorDispersoBgeM3,
    crear_codificador_lexico,
    indice_de,
    normalizar_palabras,
)

# ------------------------------------------------------------------ normalización


def test_raiz_y_sin_tildes_para_escribir_sin_acentos():
    assert normalizar_palabras("indemnizaciones") == normalizar_palabras("Indemnización") == ["indemniz"]
    assert normalizar_palabras("indemnizacion") == ["indemniz"]  # sin tilde encuentra lo mismo


def test_codigos_y_numeros_quedan_enteros():
    assert normalizar_palabras("art. 2.1.2.7, señal FF7B, 19.10 y 4ET1.1.1.1") == [
        "art", "2.1.2.7", "señal", "ff7b", "19.10", "4et1.1.1.1",
    ]  # fmt: skip


def test_quita_vacias_pero_no_negaciones():
    assert normalizar_palabras("sin derecho a reembolso de la tarifa") == ["sin", "derech", "reembols", "tarif"]
    assert "no" in normalizar_palabras("no se reembolsa")


def test_conserva_la_enye():
    assert normalizar_palabras("año") != normalizar_palabras("ano")


def test_indice_estable_y_en_rango():
    assert indice_de("retras") == indice_de("retras")
    assert 0 <= indice_de("retras") < 2**31


# ------------------------------------------------------------------ BM25


def _pesos(vector):
    return dict(zip(vector.indices, vector.valores, strict=True))


def test_bm25_formula_de_la_parte_del_documento():
    corto, largo = CodificadorBM25().vectores_documentos(["retraso retraso", "retraso tren tren tren tren tren"])
    media = (2 + 6) / 2
    esperado_corto = 2 * (K1 + 1) / (2 + K1 * (1 - B + B * 2 / media))  # tf=2, |d|=2
    esperado_largo = 1 * (K1 + 1) / (1 + K1 * (1 - B + B * 6 / media))  # tf=1, |d|=6
    assert _pesos(corto)[indice_de("retras")] == pytest.approx(esperado_corto)
    assert _pesos(largo)[indice_de("retras")] == pytest.approx(esperado_largo)


def test_bm25_consulta_un_uno_por_palabra_distinta():
    v = CodificadorBM25().vector_consulta("retraso retraso del tren")
    assert sorted(v.indices) == sorted([indice_de("retras"), indice_de("tren")])
    assert v.valores == [1.0, 1.0]


def test_bm25_termino_exacto_puntua_mas_que_texto_sin_el():
    # Sin IDF (lo pone Qdrant) basta para ver que el código de señal exacto decide.
    codificador = CodificadorBM25()
    docs = codificador.vectores_documentos(["La señal FF7B ordena parar.", "La señal FF7A ordena parar."])
    consulta = _pesos(codificador.vector_consulta("¿qué ordena la FF7B?"))
    puntos = [sum(consulta.get(i, 0) * v for i, v in _pesos(d).items()) for d in docs]
    assert puntos[0] > puntos[1]
    assert codificador.usa_idf is True


def test_bm25_indices_ordenados_y_sin_repetir():
    (v,) = CodificadorBM25().vectores_documentos(["tren tren retraso señal tren"])
    assert v.indices == sorted(set(v.indices))


# ------------------------------------------------------------------ disperso de bge-m3 (modelo falso)


class FlagFalso:
    def encode(self, textos, batch_size, return_dense, return_sparse, return_colbert_vecs):
        assert (return_dense, return_sparse, return_colbert_vecs) == (False, True, False)
        return {"lexical_weights": [{"31": 0.5, "7": 0.25} for _ in textos]}


def test_disperso_convierte_los_pesos_de_flagembedding():
    cargas = []
    c = CodificadorDispersoBgeM3(cargador=lambda nombre: cargas.append(nombre) or FlagFalso())
    assert cargas == []  # carga perezosa
    v = c.vector_consulta("retraso")
    assert (v.indices, v.valores) == ([7, 31], [0.25, 0.5])
    assert len(c.vectores_documentos(["a", "b"])) == 2
    assert cargas == ["BAAI/bge-m3"] and c.usa_idf is False


def test_crear_codificador(monkeypatch):
    monkeypatch.delenv("LEXICO_TIPO", raising=False)
    assert crear_codificador_lexico() is None  # por defecto solo denso (notebook 06 §3, R6)
    assert isinstance(crear_codificador_lexico("bm25"), CodificadorBM25)
    monkeypatch.setenv("LEXICO_TIPO", "disperso")
    assert isinstance(crear_codificador_lexico(), CodificadorDispersoBgeM3)
    with pytest.raises(ValueError):
        crear_codificador_lexico("tfidf")


@pytest.mark.lento
def test_disperso_bge_m3_real():
    pytest.importorskip("FlagEmbedding")
    c = CodificadorDispersoBgeM3()
    consulta = _pesos(c.vector_consulta("limitación temporal de velocidad"))
    relacionado, otro = (_pesos(v) for v in c.vectores_documentos(
        ["Señales de limitación temporal de velocidad (LTV)", "Transporte de mascotas a bordo"]
    ))  # fmt: skip
    puntos = [sum(consulta.get(i, 0) * p for i, p in d.items()) for d in (relacionado, otro)]
    assert puntos[0] > puntos[1]

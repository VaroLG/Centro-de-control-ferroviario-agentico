"""Tests de los embeddings (src/ccf/rag/embeddings.py; diseno_rag R5, R11).

Sin modelos ni red: el local se prueba con un modelo FALSO inyectado y la API con un transporte httpx
simulado. El test con bge-m3 de verdad está marcado `lento` (lo ejecuta Álvaro: descarga ~2 GB).
"""

import json
import math

import httpx
import pytest

from ccf.rag.embeddings import (
    INSTRUCCION_QWEN3,
    EmbedderApi,
    EmbedderFalso,
    EmbedderLocal,
    crear_embedder,
)


def _coseno(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))  # vectores ya normalizados


def _norma(v):
    return math.sqrt(sum(x * x for x in v))


# ------------------------------------------------------------------ falso


def test_falso_determinista_normalizado_y_con_dimension():
    e = EmbedderFalso(dimension=64)
    a, b = e.embeber_documentos(["Parada ante la señal", "Parada ante la señal"])
    assert a == b and len(a) == 64
    assert _norma(a) == pytest.approx(1.0)
    assert e.embeber_consulta("Parada ante la señal") == a


def test_falso_textos_con_palabras_comunes_se_parecen_mas():
    e = EmbedderFalso()
    consulta = e.embeber_consulta("retraso del tren indemnización")
    parecido, distinto = e.embeber_documentos(
        ["indemnización por retraso del tren", "transporte de bicicletas plegables"]
    )
    assert _coseno(consulta, parecido) > _coseno(consulta, distinto)


def test_falso_texto_vacio_no_da_vector_nulo():
    assert _norma(EmbedderFalso().embeber_consulta("¿?")) == pytest.approx(1.0)


# ------------------------------------------------------------------ local (con modelo falso)


class ModeloFalso:
    """Imita SentenceTransformer.encode y apunta con qué se le llamó."""

    def __init__(self):
        self.llamadas = []

    def encode(self, textos, batch_size, normalize_embeddings, show_progress_bar):
        self.llamadas.append(list(textos))
        assert normalize_embeddings is True
        return [[1.0, 0.0] for _ in textos]


def _local(modelo):
    falso, cargas = ModeloFalso(), []

    def cargador(nombre):
        cargas.append(nombre)
        return falso

    return EmbedderLocal(modelo, cargador=cargador), falso, cargas


def test_local_se_carga_una_sola_vez_y_al_usarlo():
    e, _, cargas = _local("BAAI/bge-m3")
    assert cargas == []  # crear no carga (cargar bge-m3 tarda: solo cuando haga falta)
    e.embeber_consulta("a")
    e.embeber_documentos(["b", "c"])
    assert cargas == ["BAAI/bge-m3"]
    assert e.nombre == "local:BAAI/bge-m3"


def test_local_bge_m3_sin_prefijos():
    e, falso, _ = _local("BAAI/bge-m3")
    assert e.embeber_documentos(["texto"]) == [[1.0, 0.0]]
    e.embeber_consulta("pregunta")
    assert falso.llamadas == [["texto"], ["pregunta"]]


def test_local_e5_y_qwen3_con_sus_prefijos():
    e, falso, _ = _local("intfloat/multilingual-e5-large")
    e.embeber_documentos(["texto"])
    e.embeber_consulta("pregunta")
    assert falso.llamadas == [["passage: texto"], ["query: pregunta"]]

    q, falso_q, _ = _local("Qwen/Qwen3-Embedding-0.6B")
    q.embeber_documentos(["texto"])
    q.embeber_consulta("pregunta")
    assert falso_q.llamadas == [["texto"], [INSTRUCCION_QWEN3 + "pregunta"]]


def test_local_sin_sentence_transformers_explica_que_instalar(monkeypatch):
    import builtins

    importar = builtins.__import__

    def sin_st(nombre, *args, **kwargs):
        if nombre.startswith("sentence_transformers"):
            raise ImportError(nombre)
        return importar(nombre, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", sin_st)
    with pytest.raises(ImportError, match="rag-modelos"):
        EmbedderLocal().embeber_consulta("a")


def test_local_se_carga_siempre_en_float32(monkeypatch):
    # Qwen3-Embedding viene en bfloat16; en una CPU sin bfloat16 nativo eso es lentísimo (no_repetir, RAG).
    # Módulos falsos: comprobamos QUÉ se pide a sentence-transformers sin tener torch ni el modelo.
    import sys
    import types

    from ccf.rag.embeddings import _cargar_sentence_transformer

    pedido = {}

    class SentenceTransformerFalso:
        def __init__(self, modelo, **kwargs):
            pedido.update(modelo=modelo, **kwargs)

    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(float32="float32"))
    monkeypatch.setitem(
        sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=SentenceTransformerFalso)
    )
    _cargar_sentence_transformer("Qwen/Qwen3-Embedding-0.6B")
    assert pedido == {"modelo": "Qwen/Qwen3-Embedding-0.6B", "device": "cpu", "model_kwargs": {"dtype": "float32"}}


# ------------------------------------------------------------------ API compatible con OpenAI


def _api(respuestas_vistas, clave="secreta", tamano_lote=64):
    def responder(peticion: httpx.Request) -> httpx.Response:
        cuerpo = json.loads(peticion.content)
        respuestas_vistas.append((str(peticion.url), peticion.headers.get("authorization"), cuerpo))
        # Devuelve los vectores DESORDENADOS a propósito: hay que ordenarlos por "index".
        datos = [{"index": i, "embedding": [3.0, 4.0 + i]} for i in range(len(cuerpo["input"]))]
        return httpx.Response(200, json={"data": list(reversed(datos))})

    cliente = httpx.Client(transport=httpx.MockTransport(responder))
    return EmbedderApi("text-embedding-3-small", "http://servidor/v1/", clave, tamano_lote, cliente=cliente)


def test_api_peticion_orden_y_normalizacion():
    vistas = []
    vectores = _api(vistas).embeber_documentos(["a", "b"])
    url, autorizacion, cuerpo = vistas[0]
    assert url == "http://servidor/v1/embeddings"
    assert autorizacion == "Bearer secreta"
    assert cuerpo == {"model": "text-embedding-3-small", "input": ["a", "b"]}
    assert vectores[0] == pytest.approx([0.6, 0.8])  # [3, 4] normalizado; el de index 0 primero
    assert _norma(vectores[1]) == pytest.approx(1.0)


def test_api_por_lotes_y_sin_clave():
    vistas = []
    e = _api(vistas, clave=None, tamano_lote=2)
    assert len(e.embeber_documentos(["a", "b", "c"])) == 3
    assert [len(c["input"]) for _, _, c in vistas] == [2, 1]
    assert vistas[0][1] is None  # LM Studio / Ollama no piden clave


def test_api_error_http_se_propaga():
    cliente = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(httpx.HTTPStatusError):
        EmbedderApi("m", "http://x", cliente=cliente).embeber_consulta("a")


# ------------------------------------------------------------------ fábrica


def test_crear_embedder_segun_el_entorno(monkeypatch):
    monkeypatch.setenv("EMBEDDINGS_PROVIDER", "falso")
    assert isinstance(crear_embedder(), EmbedderFalso)

    monkeypatch.delenv("EMBEDDINGS_PROVIDER")
    monkeypatch.delenv("EMBEDDINGS_MODEL", raising=False)
    local = crear_embedder()  # por defecto: local con bge-m3 (no se carga hasta usarlo)
    assert local.nombre == "local:BAAI/bge-m3"

    monkeypatch.setenv("EMBEDDINGS_PROVIDER", "api")
    monkeypatch.setenv("EMBEDDINGS_MODEL", "nomic-embed-text")
    monkeypatch.setenv("EMBEDDINGS_API_BASE_URL", "http://localhost:1234/v1/")
    api = crear_embedder()
    assert (api.nombre, api.url) == ("api:nomic-embed-text", "http://localhost:1234/v1")


def test_crear_embedder_errores(monkeypatch):
    monkeypatch.delenv("EMBEDDINGS_MODEL", raising=False)
    with pytest.raises(ValueError, match="EMBEDDINGS_MODEL"):
        crear_embedder("api")
    with pytest.raises(ValueError, match="desconocido"):
        crear_embedder("magia")


# ------------------------------------------------------------------ modelo real (solo en local)


@pytest.mark.lento
def test_bge_m3_real_entiende_parafrasis():
    pytest.importorskip("sentence_transformers")
    e = EmbedderLocal("BAAI/bge-m3")
    consulta = e.embeber_consulta("Mi tren llegó una hora tarde, ¿me devuelven dinero?")
    relacionado, otro = e.embeber_documentos(
        ["Indemnización por retraso en la llegada superior a 60 minutos", "Transporte de bicicletas a bordo del tren"]
    )
    assert len(consulta) == 1024
    assert _coseno(consulta, relacionado) > _coseno(consulta, otro)

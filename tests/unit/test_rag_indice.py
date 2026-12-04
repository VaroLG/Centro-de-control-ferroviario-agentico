"""Tests del índice en Qdrant y del comando ccf-indexar (src/ccf/rag/indice.py, indexar.py; R7, R8, R11).

Qdrant embebido en una carpeta temporal y el embedder FALSO: sin modelos ni red, como en la CI.
"""

import json
import shutil
from pathlib import Path

import pytest

pytest.importorskip("qdrant_client")  # extra `rag`
pytest.importorskip("Stemmer")

from ccf.rag.catalogo import DOCUMENTOS  # noqa: E402
from ccf.rag.embeddings import EmbedderFalso  # noqa: E402
from ccf.rag.indice import (  # noqa: E402
    IndiceIncompatible,
    comprobar_ficha,
    consultar_hibrido,
    crear_cliente,
    id_punto,
    indexar,
    leer_fichas,
    nombre_coleccion,
)
from ccf.rag.lexico import CodificadorBM25, CodificadorDispersoBgeM3  # noqa: E402
from ccf.rag.modelos import Seccion  # noqa: E402
from ccf.rag.troceado import trocear  # noqa: E402

FIXTURES = Path(__file__).parent.parent / "fixtures" / "rag"

SECCIONES_RCF = [
    Seccion(doc="rcf", seccion="2.1.2.7", titulo="Parada", texto="Señal FF7A y FF7B. Ordenan parar ante la señal sin rebasarla."),
    Seccion(doc="rcf", seccion="2.1.2.9", titulo="Rebase autorizado", texto="Ordena parar y reanudar con marcha de maniobras."),
    Seccion(doc="rcf", seccion="3.6.1.4", titulo="Limitación temporal de velocidad", texto="Las LTV se anuncian con señales portátiles."),
]  # fmt: skip
SECCIONES_IRYO = [Seccion(doc="iryo_cgt", seccion="13.3", titulo="Retrasos", texto="Indemnización del 50 % con retraso superior a 60 minutos.")]  # fmt: skip


class FlagFalso:  # disperso "de bge-m3" sin modelo
    def encode(self, textos, **_):
        return {"lexical_weights": [{"1": 1.0, str(len(t) % 7 + 2): 0.5} for t in textos]}


@pytest.fixture
def entorno(tmp_path):
    cliente = crear_cliente(ruta=tmp_path / "vs")
    fragmentos = trocear(SECCIONES_RCF, DOCUMENTOS["rcf"]) + trocear(SECCIONES_IRYO, DOCUMENTOS["iryo_cgt"])
    yield cliente, fragmentos, tmp_path / "vs"
    cliente.close()


def _indexar(entorno, lexicos=None, embedder=None):
    cliente, fragmentos, ruta = entorno
    return indexar(fragmentos, embedder or EmbedderFalso(), lexicos or [CodificadorBM25()], cliente, 1500, 200, ruta)


def test_nombre_de_coleccion_por_modelo():
    class E:
        nombre = "local:intfloat/multilingual-e5-large"

    assert nombre_coleccion(E()) == "ccf_multilingual-e5-large"
    assert nombre_coleccion(EmbedderFalso(64)) == "ccf_64"  # "falso:64"


def test_id_de_punto_estable():
    assert id_punto("rcf:2.1.2.7#0") == id_punto("rcf:2.1.2.7#0") != id_punto("rcf:2.1.2.7#1")


def test_indexar_guarda_ficha_y_todos_los_puntos(entorno):
    ficha = _indexar(entorno)
    cliente, fragmentos, ruta = entorno
    assert cliente.count(ficha.coleccion).count == len(fragmentos)
    assert ficha.fragmentos_por_doc == {"iryo_cgt": 1, "rcf": 3}
    assert ficha.lexicos == {"bm25": "bm25:k1=1.2,b=0.75"}
    assert json.loads((ruta / "indice.json").read_text(encoding="utf-8"))[ficha.coleccion]["embedder"] == "falso:256"


def test_reindexar_sustituye_sin_duplicar(entorno):
    _indexar(entorno)
    ficha = _indexar(entorno)
    assert entorno[0].count(ficha.coleccion).count == len(entorno[1])


def test_busqueda_hibrida_encuentra_el_codigo_exacto(entorno):
    _indexar(entorno)
    cliente = entorno[0]
    e, bm25 = EmbedderFalso(), CodificadorBM25()
    consulta = "¿Qué ordena la señal FF7B?"
    resultados = consultar_hibrido(cliente, nombre_coleccion(e), e.embeber_consulta(consulta), bm25.vector_consulta(consulta), "bm25")
    assert resultados[0][0].id == "rcf:2.1.2.7#0"
    assert resultados[0][0].cita().texto.startswith("Reglamento de Circulación Ferroviaria")


def test_busqueda_solo_densa_y_con_filtro(entorno):
    from qdrant_client import models

    _indexar(entorno)
    e = EmbedderFalso()
    filtro = models.Filter(must=[models.FieldCondition(key="operador", match=models.MatchValue(value="Iryo"))])
    resultados = consultar_hibrido(entorno[0], nombre_coleccion(e), e.embeber_consulta("retraso"), None, "bm25", filtro=filtro)
    assert [f.doc for f, _ in resultados] == ["iryo_cgt"]


def test_comprobar_ficha_detecta_indice_incompatible(entorno):
    ruta = entorno[2]
    with pytest.raises(IndiceIncompatible, match="ccf-indexar"):
        comprobar_ficha(EmbedderFalso(), CodificadorBM25(), ruta)  # aún no hay índice
    _indexar(entorno)
    assert comprobar_ficha(EmbedderFalso(), CodificadorBM25(), ruta).coleccion == "ccf_256"
    with pytest.raises(IndiceIncompatible, match="--con-disperso"):
        comprobar_ficha(EmbedderFalso(), CodificadorDispersoBgeM3(), ruta)  # se pide disperso y no está
    with pytest.raises(IndiceIncompatible, match="k1=2.0"):
        comprobar_ficha(EmbedderFalso(), CodificadorBM25(k1=2.0), ruta)  # mismos vectores, otros parámetros


def test_con_disperso_conviven_los_dos_lexicos(entorno):
    disperso = CodificadorDispersoBgeM3(cargador=lambda _: FlagFalso())
    ficha = _indexar(entorno, lexicos=[CodificadorBM25(), disperso])
    assert set(ficha.lexicos) == {"bm25", "disperso"}
    assert comprobar_ficha(EmbedderFalso(), disperso, entorno[2]).coleccion == ficha.coleccion
    e = EmbedderFalso()
    resultados = consultar_hibrido(entorno[0], ficha.coleccion, e.embeber_consulta("x"), disperso.vector_consulta("x"), "disperso")
    assert resultados


def test_dos_modelos_dos_colecciones_y_dos_fichas(entorno):
    _indexar(entorno, embedder=EmbedderFalso(256))
    _indexar(entorno, embedder=EmbedderFalso(64))
    assert set(leer_fichas(entorno[2])) == {"ccf_256", "ccf_64"}


def test_comando_ccf_indexar_avisa_de_lo_que_falta(tmp_path, monkeypatch):
    from ccf.rag import indexar as comando

    carpeta = tmp_path / "kb"
    (carpeta / "boe").mkdir(parents=True)
    shutil.copy(FIXTURES / "boe_lsf_recorte.xml", carpeta / DOCUMENTOS["lsf"].archivo)  # el rcf no está
    monkeypatch.setattr(comando, "CARPETA_KNOWLEDGE_BASE", carpeta)
    monkeypatch.setenv("EMBEDDINGS_PROVIDER", "falso")
    monkeypatch.setenv("VECTORSTORE_RUTA", str(tmp_path / "vs"))
    monkeypatch.delenv("QDRANT_URL", raising=False)
    monkeypatch.delenv("LEXICO_TIPO", raising=False)
    monkeypatch.setenv("LOG_FORMATO", "texto")

    comando.main(["--docs", "lsf", "rcf"])
    ficha = leer_fichas(tmp_path / "vs")["ccf_256"]
    assert list(ficha.fragmentos_por_doc) == ["lsf"]  # el rcf faltaba: se indexa sin él

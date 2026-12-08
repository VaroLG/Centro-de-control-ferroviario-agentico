"""Tests de los experimentos del notebook 06 (src/ccf/rag/experimentos.py; diseno_rag R12).

Todo con FALSOS (embedder por palabras, BM25, reordenador por palabras) y Qdrant embebido en carpetas
temporales: sin modelos ni red. Lo que se comprueba es la MECÁNICA de los bloques:
- una sola recuperación da las dos variantes (sin y con reordenación) y coincide con `Buscador`;
- la caché del reordenador acierta cuando debe y NO confunde trozos con el mismo id y distinto texto;
- los bloques se pueden reanudar (no reindexan ni reevalúan lo que ya está en disco);
- B4 (latencia) no usa la caché; B5 (tamaños) indexa en otra carpeta y no toca el índice bueno.
"""

import json

import pytest

pytest.importorskip("qdrant_client")  # extra `rag`
pytest.importorskip("Stemmer")
pytest.importorskip("yaml")

from ccf.rag.busqueda import Buscador, ReordenadorFalso  # noqa: E402
from ccf.rag.catalogo import DOCUMENTOS  # noqa: E402
from ccf.rag.embeddings import EmbedderFalso  # noqa: E402
from ccf.rag.evaluacion import PreguntaEvaluacion, ranking_de_secciones  # noqa: E402
from ccf.rag.experimentos import (  # noqa: E402
    CacheReordenador,
    Configuracion,
    ejecutar_bloque,
    recuperar,
)
from ccf.rag.indice import crear_cliente, indexar, leer_fichas  # noqa: E402
from ccf.rag.lexico import CodificadorBM25  # noqa: E402
from ccf.rag.modelos import Seccion  # noqa: E402
from ccf.rag.troceado import trocear  # noqa: E402

TEXTOS = {
    "renfe_puntualidad": [("Servicios Comerciales", "Retraso superior a 60 minutos: devolución del 50 % del billete en AVE.")],
    "iryo_cgt": [("13.3", "Retraso superior a 60 minutos: indemnización del 50 % del billete en Iryo.")],
    "ue": [("art. 19", "Indemnización por retraso: 25 % del precio del billete con retraso de 60 a 119 minutos.")],
    "rcf": [("2.1.2.7", "La señal FF7B ordena parar ante la señal sin rebasarla."),
            ("2.1.2.8", "La señal de anuncio de parada ordena reducir la velocidad.")],
}  # fmt: skip

PREGUNTAS = [
    PreguntaEvaluacion(id="V1", pregunta="¿Me devuelven el billete si el AVE llega 60 minutos tarde?", tipo="viajero",
                       estilo="coloquial", referencias=[{"doc": "renfe_puntualidad", "seccion": "Servicios Comerciales"}]),
    PreguntaEvaluacion(id="T1", pregunta="¿Qué ordena la señal FF7B?", tipo="tecnico", estilo="terminos_exactos",
                       referencias=[{"doc": "rcf", "seccion": "2.1.2.7"}]),
    PreguntaEvaluacion(id="X1", pregunta="¿Cuánto cuesta un café en el vagón restaurante?", tipo="fuera_de_corpus",
                       estilo="coloquial"),
]  # fmt: skip


def _fragmentos(tamano=1500, solapamiento=200):
    secciones = {doc: [Seccion(doc=doc, seccion=s, texto=t) for s, t in pares] for doc, pares in TEXTOS.items()}
    return [f for doc, s in secciones.items() for f in trocear(s, DOCUMENTOS[doc], tamano, solapamiento)]


class EmbedderFalsoModelo(EmbedderFalso):
    """Falso con el nombre del modelo: así cada "modelo" tiene su colección, como los reales."""

    def __init__(self, modelo):
        super().__init__()
        self.nombre = f"falso:{modelo}"


class DispersoFalso(CodificadorBM25):
    """BM25 disfrazado de disperso de bge-m3: basta para probar que se guarda y se consulta otro vector."""

    vector = "disperso"

    def __init__(self):
        super().__init__()
        self.nombre = "disperso:falso"


class ReordenadorContado(ReordenadorFalso):
    """Reordenador falso que cuenta cuántos textos puntúa de verdad (para ver si la caché acierta)."""

    def __init__(self):
        self.puntuados = 0

    def puntuar(self, pregunta, textos):
        self.puntuados += len(textos)
        return super().puntuar(pregunta, textos)


class FabricaFalsa:
    """Lo que `ejecutar_bloque` pide al exterior (modelos y corpus), con falsos y contadores."""

    def __init__(self):
        self.reordenador_falso = ReordenadorContado()
        self.trocea = 0  # cuántas veces se ha troceado el corpus (= cuántas veces se ha indexado)
        self.reordenadores_pedidos = []

    def embedder(self, modelo):
        return EmbedderFalsoModelo(modelo)

    def lexico(self, tipo):
        return {"bm25": CodificadorBM25, "disperso": DispersoFalso}[tipo]()

    def reordenador(self, modelo):
        self.reordenadores_pedidos.append(modelo)
        return self.reordenador_falso

    def fragmentos(self, tamano, solapamiento):
        self.trocea += 1
        return _fragmentos(tamano, solapamiento)


@pytest.fixture
def carpetas(tmp_path):
    return {"resultados": tmp_path / "resultados", "base": tmp_path / "data"}


def _bloque(nombre, carpetas, fabrica, **kwargs):
    kwargs.setdefault("preguntas", PREGUNTAS)
    return ejecutar_bloque(nombre, fabrica=fabrica, carpeta_resultados=carpetas["resultados"],
                           carpeta_base=carpetas["base"], **kwargs)  # fmt: skip


# ------------------------------------------------------------------ Configuracion


@pytest.mark.parametrize(
    "nombre",
    [
        "bge-m3__bm25__rr",
        "e5-large__ninguno__sinrr",
        "qwen3-0.6b__bm25__sinrr",
        "bge-m3__disperso__rr__t1000",
        "bge-m3__ninguno__rr-gte",
        "bge-m3__ninguno__rr-bge-c10",
        "bge-m3__ninguno__rr-gte-c10__t1000",
    ],
)
def test_el_nombre_de_la_configuracion_va_y_vuelve(nombre):
    assert Configuracion.desde_nombre(nombre).nombre == nombre


def test_configuracion_traduce_el_modelo_y_la_carpeta_del_indice(tmp_path):
    c = Configuracion.desde_nombre("e5-large__bm25__rr")
    assert c.modelo == "intfloat/multilingual-e5-large"
    assert c.vectorstore(tmp_path) == tmp_path / "vectorstore"  # el índice de siempre
    assert Configuracion.desde_nombre("bge-m3__bm25__rr__t1000").vectorstore(tmp_path) == tmp_path / "vectorstore_t1000"


def test_nombre_desconocido_falla_con_un_mensaje_claro():
    with pytest.raises(ValueError, match="modelo"):
        Configuracion.desde_nombre("minilm__bm25__rr")
    with pytest.raises(ValueError, match="reordenador"):
        Configuracion.desde_nombre("bge-m3__ninguno__rr-jina")


def test_rr_a_secas_es_bge_reranker_con_20_candidatos():
    # Los nombres de B1-B5 ("__rr") siguen significando lo mismo: así no hay que renombrar resultados.
    c = Configuracion.desde_nombre("bge-m3__ninguno__rr")
    assert (c.modelo_reordenador, c.candidatos) == ("BAAI/bge-reranker-v2-m3", 20)
    assert Configuracion.desde_nombre("bge-m3__ninguno__rr-bge").nombre == "bge-m3__ninguno__rr"
    gte = Configuracion.desde_nombre("bge-m3__ninguno__rr-gte-c10")
    assert (gte.modelo_reordenador, gte.candidatos) == ("Alibaba-NLP/gte-multilingual-reranker-base", 10)


# ------------------------------------------------------------------ caché del reordenador


def test_la_cache_no_vuelve_a_puntuar_lo_mismo_y_sobrevive_al_reinicio(tmp_path):
    interno = ReordenadorContado()
    cache = CacheReordenador(interno, tmp_path / "cache.jsonl")
    primera = cache.puntuar("pregunta", ["texto a", "texto b"])
    assert cache.puntuar("pregunta", ["texto b", "texto a"]) == primera[::-1]
    assert interno.puntuados == 2  # la segunda vez, todo de la caché
    assert (cache.aciertos, cache.fallos) == (2, 2)

    otra = CacheReordenador(interno, tmp_path / "cache.jsonl")  # otro proceso: lee el archivo
    otra.puntuar("pregunta", ["texto a"])
    assert interno.puntuados == 2


def test_la_cache_distingue_el_texto_y_la_pregunta(tmp_path):
    # En B5 el mismo id ("rcf:2.1.2.7#0") tiene otro texto con otro tamaño de trozo: la clave es el TEXTO.
    interno = ReordenadorContado()
    cache = CacheReordenador(interno, tmp_path / "cache.jsonl")
    cache.puntuar("pregunta", ["texto largo"])
    cache.puntuar("pregunta", ["texto"])
    cache.puntuar("otra pregunta", ["texto"])
    assert interno.puntuados == 3


# ------------------------------------------------------------------ una recuperación, dos variantes


@pytest.fixture
def indice(tmp_path):
    cliente = crear_cliente(ruta=tmp_path)
    indexar(_fragmentos(), EmbedderFalso(), [CodificadorBM25()], cliente, 1500, 200, tmp_path)
    yield cliente, tmp_path
    cliente.close()


def test_una_recuperacion_da_las_dos_variantes_igual_que_buscador(indice):
    cliente, ruta = indice
    sin, con = recuperar(cliente, EmbedderFalso(), CodificadorBM25(), ReordenadorFalso(), PREGUNTAS, ruta_fichas=ruta)
    for p, fila_sin, fila_con in zip(PREGUNTAS, sin, con, strict=True):
        # "con" es exactamente lo que daría buscar() con reordenador; "sin", lo que daría sin él.
        con_buscador = Buscador(cliente, EmbedderFalso(), CodificadorBM25(), ReordenadorFalso(), ruta_fichas=ruta)
        sin_buscador = Buscador(cliente, EmbedderFalso(), CodificadorBM25(), None, ruta_fichas=ruta)
        assert fila_con.ranking == ranking_de_secciones(con_buscador.buscar(p.pregunta))
        assert fila_sin.ranking == ranking_de_secciones(sin_buscador.buscar(p.pregunta))
        assert fila_con.mejor_puntuacion is not None  # la del reordenador: la que calibra el umbral (§5)
        assert not fila_sin.rechazada and not fila_con.rechazada  # sin umbral no se rechaza nunca
    assert sin[1].recall == con[1].recall == 1.0  # T1 encuentra el 2.1.2.7


def test_la_latencia_de_con_suma_la_reordenacion(indice):
    cliente, ruta = indice
    sin, con = recuperar(cliente, EmbedderFalso(), None, ReordenadorFalso(), PREGUNTAS, ruta_fichas=ruta)
    assert all(c.latencia_s >= s.latencia_s for s, c in zip(sin, con, strict=True))


# ------------------------------------------------------------------ bloques


def test_b1_indexa_con_disperso_y_guarda_6_configuraciones(carpetas):
    fabrica = FabricaFalsa()
    hechas = _bloque("B1", carpetas, fabrica)
    assert sorted(hechas) == sorted(
        f"bge-m3__{lex}__{rr}" for lex in ("ninguno", "bm25", "disperso") for rr in ("sinrr", "rr")
    )
    ficha_indice = leer_fichas(carpetas["base"] / "vectorstore")["ccf_bge-m3"]
    assert set(ficha_indice.lexicos) == {"bm25", "disperso"}
    for nombre in hechas:
        filas = (carpetas["resultados"] / f"{nombre}.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(filas) == len(PREGUNTAS)
        ficha = json.loads((carpetas["resultados"] / f"{nombre}.ficha.json").read_text(encoding="utf-8"))
        assert ficha["configuracion"]["nombre"] == nombre
        assert ficha["latencia_valida"] is False  # B1-B3: la caché y la carga de modelos falsean los tiempos


def test_un_bloque_relanzado_no_repite_nada(carpetas):
    fabrica = FabricaFalsa()
    _bloque("B2", carpetas, fabrica)
    puntuados, troceados = fabrica.reordenador_falso.puntuados, fabrica.trocea
    assert _bloque("B2", carpetas, fabrica) == []  # todo estaba hecho
    assert (fabrica.reordenador_falso.puntuados, fabrica.trocea) == (puntuados, troceados)


def test_un_bloque_cortado_sigue_por_donde_iba_sin_reindexar(carpetas):
    fabrica = FabricaFalsa()
    _bloque("B3", carpetas, fabrica)
    for sufijo in (".jsonl", ".ficha.json"):  # simula que se cortó antes de guardar la última recuperación
        (carpetas["resultados"] / f"qwen3-0.6b__bm25__rr{sufijo}").unlink()
    troceados = fabrica.trocea
    assert sorted(_bloque("B3", carpetas, fabrica)) == ["qwen3-0.6b__bm25__rr", "qwen3-0.6b__bm25__sinrr"]
    assert fabrica.trocea == troceados  # el índice ya servía: no se reindexa


def test_una_pregunta_nueva_en_el_yaml_solo_evalua_esa(carpetas):
    # Caso real: se añade X15 al YAML con B1-B3 ya hechos. Se busca solo X15 y se añade a cada archivo.
    fabrica = FabricaFalsa()
    _bloque("B2", carpetas, fabrica, preguntas=PREGUNTAS[:2])
    puntuados, troceados = fabrica.reordenador_falso.puntuados, fabrica.trocea
    hechas = _bloque("B2", carpetas, fabrica)  # ahora con las 3
    assert sorted(hechas) == sorted(f"e5-large__{lex}__{rr}" for lex in ("ninguno", "bm25") for rr in ("sinrr", "rr"))
    assert fabrica.trocea == troceados  # sin reindexar
    # Solo se han puntuado candidatos de X1 (cada búsqueda trae como mucho 5 trozos en este corpus de juguete).
    assert 0 < fabrica.reordenador_falso.puntuados - puntuados <= 2 * 5
    for nombre in hechas:
        ids = [
            json.loads(linea)["id"]
            for linea in (carpetas["resultados"] / f"{nombre}.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        assert ids == ["V1", "T1", "X1"]  # en el orden del YAML
        ficha = json.loads((carpetas["resultados"] / f"{nombre}.ficha.json").read_text(encoding="utf-8"))
        assert ficha["preguntas"] == 3 and ficha["preguntas_completadas"] == ["X1"]


def test_b4_b5_y_b6_necesitan_la_ganadora(carpetas):
    for bloque in ("B4", "B5", "B6"):
        with pytest.raises(ValueError, match="--config"):
            _bloque(bloque, carpetas, FabricaFalsa())


def test_b4_mide_sin_cache_y_marca_la_latencia_valida(carpetas):
    fabrica = FabricaFalsa()
    _bloque("B1", carpetas, fabrica)
    antes = fabrica.reordenador_falso.puntuados
    hechas = _bloque("B4", carpetas, fabrica, config="bge-m3__bm25__rr")
    assert sorted(hechas) == ["bge-m3__bm25__rr", "bge-m3__bm25__sinrr"]
    assert fabrica.reordenador_falso.puntuados > antes  # puntúa de verdad aunque B1 dejó la caché llena
    ficha = json.loads(
        (carpetas["resultados"] / "latencia" / "bge-m3__bm25__rr.ficha.json").read_text(encoding="utf-8")
    )
    assert ficha["latencia_valida"] is True


def test_b5_indexa_en_otra_carpeta_sin_tocar_el_indice_bueno(carpetas):
    fabrica = FabricaFalsa()
    _bloque("B1", carpetas, fabrica)
    bueno = leer_fichas(carpetas["base"] / "vectorstore")["ccf_bge-m3"]
    hechas = _bloque("B5", carpetas, fabrica, config="bge-m3__bm25__rr", tamanos=[40, 80])
    assert sorted(hechas) == sorted(f"bge-m3__bm25__{rr}__t{t}" for t in (40, 80) for rr in ("rr", "sinrr"))
    assert leer_fichas(carpetas["base"] / "vectorstore")["ccf_bge-m3"] == bueno
    assert leer_fichas(carpetas["base"] / "vectorstore_t40")["ccf_bge-m3"].tamano_maximo == 40


def test_b6_mide_otros_reordenadores_sin_cache(carpetas):
    fabrica = FabricaFalsa()
    _bloque("B1", carpetas, fabrica)
    antes = fabrica.reordenador_falso.puntuados
    hechas = _bloque("B6", carpetas, fabrica, config="bge-m3__ninguno__rr")
    assert hechas == ["bge-m3__ninguno__rr-bge-c10", "bge-m3__ninguno__rr-gte"]
    assert fabrica.reordenadores_pedidos[-2:] == [
        "BAAI/bge-reranker-v2-m3",
        "Alibaba-NLP/gte-multilingual-reranker-base",
    ]
    assert fabrica.reordenador_falso.puntuados > antes  # sin caché: puntúa de verdad
    for nombre in hechas:  # junto a B4: calidad y latencia medidas igual
        ficha = json.loads((carpetas["resultados"] / "latencia" / f"{nombre}.ficha.json").read_text(encoding="utf-8"))
        assert ficha["latencia_valida"] is True and ficha["bloque"] == "B6"
    assert not (carpetas["resultados"] / "latencia" / "bge-m3__ninguno__sinrr.ficha.json").exists()  # eso es de B4
    assert _bloque("B6", carpetas, fabrica, config="bge-m3__ninguno__rr") == []  # reanudable

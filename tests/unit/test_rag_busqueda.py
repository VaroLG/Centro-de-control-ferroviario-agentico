"""Tests de la búsqueda (src/ccf/rag/busqueda.py; diseno_rag R8, R11).

Índice Qdrant embebido en una carpeta temporal, embedder y reordenador FALSOS: sin modelos ni red.
El reordenador real (gte-multilingual-reranker-base, ADR 0011) solo en el test marcado `lento`.
"""

import time
from concurrent.futures import ThreadPoolExecutor

import pytest

pytest.importorskip("qdrant_client")  # extra `rag`
pytest.importorskip("Stemmer")

from ccf.rag import busqueda  # noqa: E402
from ccf.rag.busqueda import (  # noqa: E402
    Buscador,
    ReordenadorFalso,
    ReordenadorLocal,
    crear_reordenador,
    filtro_qdrant,
)
from ccf.rag.catalogo import DOCUMENTOS, SOLO_LOCAL  # noqa: E402
from ccf.rag.embeddings import EmbedderFalso  # noqa: E402
from ccf.rag.indice import IndiceIncompatible, crear_cliente, indexar  # noqa: E402
from ccf.rag.lexico import CodificadorBM25  # noqa: E402
from ccf.rag.modelos import Filtros, Seccion  # noqa: E402
from ccf.rag.troceado import trocear  # noqa: E402

TEXTOS = {
    "renfe_puntualidad": [("Servicios Comerciales", "Retraso superior a 60 minutos: devolución del 50 % del billete en AVE.")],
    "iryo_cgt": [("13.3", "Retraso superior a 60 minutos: indemnización del 50 % del billete en Iryo.")],
    "ue": [("art. 19", "Indemnización por retraso: 25 % del precio del billete con retraso de 60 a 119 minutos.")],
    "rcf": [("2.1.2.7", "La señal FF7B ordena parar ante la señal sin rebasarla.")],
    # Los dos que faltaban del catálogo: buscar() exige el índice completo (auditoría 2026-12-09, punto 3).
    "renfe_ccgt": [("5.1", "El billete es personal e intransferible.")],
    "ouigo_cgt": [("7", "Cada viajero puede llevar un equipaje de mano.")],
}  # fmt: skip


@pytest.fixture
def indice(tmp_path):
    secciones = {doc: [Seccion(doc=doc, seccion=s, texto=t) for s, t in pares] for doc, pares in TEXTOS.items()}
    derogado = Seccion(doc="lsf", seccion="art. 72", titulo="La Comisión de investigación de accidentes ferroviarios",
                       texto="(Derogado)", vigente=False)  # fmt: skip
    fragmentos = [f for doc, s in secciones.items() for f in trocear(s, DOCUMENTOS[doc])] + trocear([derogado], DOCUMENTOS["lsf"])
    cliente = crear_cliente(ruta=tmp_path)
    indexar(fragmentos, EmbedderFalso(), [CodificadorBM25()], cliente, 1500, 200, tmp_path)
    yield cliente, tmp_path
    cliente.close()


def _buscador(indice, umbral=None, lexico=True, reordenar=True):
    cliente, ruta = indice
    return Buscador(cliente, EmbedderFalso(), CodificadorBM25() if lexico else None,
                    ReordenadorFalso() if reordenar else None, umbral=umbral, ruta_fichas=ruta)  # fmt: skip


def _docs(resultado):
    return [e.fragmento.doc for e in resultado.fragmentos]


# ------------------------------------------------------------------ filtros


def test_filtro_por_defecto_no_filtra_y_solo_vigentes_si():
    assert filtro_qdrant(Filtros()) is None
    f = filtro_qdrant(Filtros(solo_vigentes=True))
    assert len(f.must) == 1 and f.must[0].key == "vigente"


def test_operador_trae_sus_condiciones_y_las_normas_generales(indice):
    r = _buscador(indice).buscar("retraso de 60 minutos indemnización billete", k=10, filtros=Filtros(operador="Renfe"))
    assert "iryo_cgt" not in _docs(r)  # antiobjetivo: condiciones de otro operador
    assert {"renfe_puntualidad", "ue"} <= set(_docs(r))  # las suyas y el mínimo europeo


def test_derogado_sale_marcado_salvo_solo_vigentes(indice):
    pregunta = "¿Qué organismo investiga los accidentes ferroviarios?"  # T11
    con = _buscador(indice).buscar(pregunta, k=10)
    derogado = next(e for e in con.fragmentos if e.fragmento.doc == "lsf")
    assert derogado.fragmento.vigente is False  # sale MARCADO como derogado
    assert "lsf" not in _docs(_buscador(indice).buscar(pregunta, k=10, filtros=Filtros(solo_vigentes=True)))


# ------------------------------------------------------------------ resultado


def test_devuelve_k_con_cita_ordenados_por_reordenacion(indice):
    r = _buscador(indice).buscar("¿Qué ordena la señal FF7B?", k=2)
    assert len(r.fragmentos) == 2
    assert r.fragmentos[0].fragmento.id == "rcf:2.1.2.7#0"
    assert r.fragmentos[0].cita.texto == "Reglamento de Circulación Ferroviaria (RD 664/2015), 2.1.2.7"
    assert [e.puntuacion for e in r.fragmentos] == sorted((e.puntuacion for e in r.fragmentos), reverse=True)
    assert r.configuracion == {"embedder": "falso:256", "lexico": "bm25:k1=1.2,b=0.75", "reordenador": "falso"}


def test_sin_umbral_nunca_rechaza_y_lo_dice(indice):
    r = _buscador(indice).buscar("receta de paella valenciana")
    assert r.rechazada is False and r.fragmentos
    assert r.umbral_calibrado is False


def test_con_umbral_rechaza_lo_que_no_es_fiable(indice):
    b = _buscador(indice, umbral=0.5)
    fuera = b.buscar("receta de paella valenciana")
    assert fuera.rechazada and fuera.fragmentos == [] and "umbral" in fuera.motivo_rechazo
    assert fuera.mejor_puntuacion is not None  # se guarda para calibrar
    dentro = b.buscar("señal FF7B parar")
    assert not dentro.rechazada and dentro.umbral_calibrado


def test_sin_reordenador_ni_lexico(indice):
    r = _buscador(indice, lexico=False, reordenar=False).buscar("señal FF7B", k=3)  # como en el notebook 06
    assert len(r.fragmentos) == 3
    assert all(e.puntuacion == e.puntuacion_fusion for e in r.fragmentos)
    assert r.configuracion["lexico"] == r.configuracion["reordenador"] == "ninguno"


def test_ningun_fragmento_cumple_los_filtros(tmp_path):
    cliente = crear_cliente(ruta=tmp_path)
    solo_derogado = trocear([Seccion(doc="lsf", seccion="art. 72", texto="(Derogado)", vigente=False)], DOCUMENTOS["lsf"])
    indexar(solo_derogado, EmbedderFalso(), [CodificadorBM25()], cliente, 1500, 200, tmp_path)
    b = Buscador(cliente, EmbedderFalso(), CodificadorBM25(), ReordenadorFalso(), ruta_fichas=tmp_path)
    r = b.buscar("comisión", filtros=Filtros(solo_vigentes=True))
    assert r.rechazada and "filtros" in r.motivo_rechazo
    cliente.close()


def test_indice_de_otro_modelo_no_deja_buscar(indice):
    with pytest.raises(IndiceIncompatible):
        Buscador(indice[0], EmbedderFalso(64), CodificadorBM25(), None, ruta_fichas=indice[1])


# ------------------------------------------------------------------ reordenadores y API pública


def test_reordenador_local_aplica_sigmoide_y_carga_perezosa():
    class CrossEncoderFalso:
        def predict(self, pares, activation_fn):
            return [activation_fn.__class__.__name__ == "Sigmoid" and 0.9 for _ in pares]

    pytest.importorskip("torch")
    cargas = []
    r = ReordenadorLocal(cargador=lambda m: cargas.append(m) or CrossEncoderFalso())
    assert r.puntuar("p", []) == [] and cargas == []
    assert r.puntuar("p", ["a", "b"]) == [0.9, 0.9]
    assert cargas == ["Alibaba-NLP/gte-multilingual-reranker-base"]


def test_crear_reordenador(monkeypatch):
    assert crear_reordenador("ninguno") is None
    assert isinstance(crear_reordenador("falso"), ReordenadorFalso)
    monkeypatch.delenv("RAG_REORDENADOR", raising=False)
    assert crear_reordenador().nombre == "local:Alibaba-NLP/gte-multilingual-reranker-base"  # notebook 06 §4


def test_umbral_de_rechazo_por_defecto_y_desactivado(monkeypatch):
    from ccf import config

    monkeypatch.delenv("RAG_UMBRAL_RECHAZO", raising=False)
    assert config.rag_umbral_rechazo() == 0.5  # notebook 06 §5, para gte
    monkeypatch.setenv("RAG_UMBRAL_RECHAZO", "")
    assert config.rag_umbral_rechazo() == 0.5
    monkeypatch.setenv("RAG_UMBRAL_RECHAZO", "ninguno")
    assert config.rag_umbral_rechazo() is None
    monkeypatch.setenv("RAG_UMBRAL_RECHAZO", "0.2")
    assert config.rag_umbral_rechazo() == 0.2


def _configurar(monkeypatch, ruta):
    """Configuración de buscar() con el índice de `ruta`, embedder y reordenador falsos."""
    for nombre, valor in {"EMBEDDINGS_PROVIDER": "falso", "VECTORSTORE_RUTA": str(ruta), "RAG_REORDENADOR": "falso",
                          "RAG_UMBRAL_RECHAZO": "0.5", "LEXICO_TIPO": "bm25"}.items():  # fmt: skip
        monkeypatch.setenv(nombre, valor)
    monkeypatch.delenv("QDRANT_URL", raising=False)
    monkeypatch.setattr(busqueda, "_buscador_por_defecto", None)


def test_buscar_con_la_configuracion(indice, monkeypatch):
    cliente, ruta = indice
    cliente.close()  # el modo embebido solo admite un cliente por carpeta: buscar() abre el suyo
    _configurar(monkeypatch, ruta)
    r = busqueda.buscar("¿Qué ordena la señal FF7B?")
    assert r.fragmentos[0].fragmento.seccion == "2.1.2.7" and r.umbral == 0.5
    assert busqueda.buscador_por_defecto() is busqueda.buscador_por_defecto()  # se reutiliza
    busqueda.buscador_por_defecto().cliente.close()
    monkeypatch.setattr(busqueda, "_buscador_por_defecto", None)




def test_dos_hilos_crean_un_solo_buscador(indice, monkeypatch):
    """Auditoría 2026-12-09, punto 4: FastAPI ejecuta las rutas `def` en varios hilos. Si dos preguntas
    llegan antes de que exista el buscador, solo uno debe crearlo (Qdrant embebido: un cliente por carpeta)."""
    cliente, ruta = indice
    cliente.close()
    _configurar(monkeypatch, ruta)
    creados = []

    def crear_cliente_lento():  # ensancha la ventana de carrera para que el test no dependa de la suerte
        time.sleep(0.2)
        creados.append(crear_cliente(ruta=ruta))
        return creados[-1]

    monkeypatch.setattr(busqueda, "crear_cliente", crear_cliente_lento)
    with ThreadPoolExecutor(2) as hilos:
        buscadores = list(hilos.map(lambda _: busqueda.buscador_por_defecto(), range(2)))
    assert len(creados) == 1 and buscadores[0] is buscadores[1]
    buscadores[0].cliente.close()
    monkeypatch.setattr(busqueda, "_buscador_por_defecto", None)


@pytest.mark.parametrize(
    ("docs", "tamano", "aviso"),
    [(["rcf"], 1500, "lsf, ue"), (list(DOCUMENTOS), 1000, "1000")],
    ids=["falta_un_documento", "otro_tamano_de_trozo"],
)
def test_buscar_exige_el_indice_completo(tmp_path, monkeypatch, docs, tamano, aviso):
    """Auditoría 2026-12-09, punto 3: un `ccf-indexar --docs rcf` de prueba no puede dejar al agente
    buscando en un índice a medias sin ningún error. Buscador a secas (experimentos B5) sí lo permite."""
    fragmentos = [f for d in docs for f in trocear([Seccion(doc=d, seccion="1", texto="Texto.")], DOCUMENTOS[d])]
    cliente = crear_cliente(ruta=tmp_path)
    indexar(fragmentos, EmbedderFalso(), [CodificadorBM25()], cliente, tamano, 200, tmp_path)
    cliente.close()
    _configurar(monkeypatch, tmp_path)
    with pytest.raises(IndiceIncompatible, match=f"{aviso}.*ccf-indexar"):
        busqueda.buscar("señal FF7B")
    with pytest.raises(IndiceIncompatible):  # sigue fallando igual: el cliente embebido se cerró al fallar
        busqueda.buscar("señal FF7B")


def test_buscar_sin_los_textos_de_operadores(tmp_path, monkeypatch, caplog):
    """Un clon del repo solo trae BOE y UE (Renfe, Ouigo e Iryo no se pueden redistribuir): el agente debe
    seguir buscando en ellos, con un aviso en el log, en vez de quedarse sin documentación."""
    libres = [d for d in DOCUMENTOS if d not in SOLO_LOCAL]
    fragmentos = [f for d in libres for f in trocear([Seccion(doc=d, seccion="1", texto="Texto.")], DOCUMENTOS[d])]
    cliente = crear_cliente(ruta=tmp_path)
    indexar(fragmentos, EmbedderFalso(), [CodificadorBM25()], cliente, 1500, 200, tmp_path)
    cliente.close()
    _configurar(monkeypatch, tmp_path)
    r = busqueda.buscar("señal FF7B")
    assert {f.fragmento.doc for f in r.fragmentos} <= set(libres)
    assert "ouigo_cgt" in caplog.text
    busqueda.buscador_por_defecto().cliente.close()
    monkeypatch.setattr(busqueda, "_buscador_por_defecto", None)


@pytest.mark.lento
def test_reordenador_real():
    pytest.importorskip("sentence_transformers")
    r = ReordenadorLocal()
    relevante, otro = r.puntuar(
        "¿Me devuelven dinero si el AVE llega más de una hora tarde?",
        ["Retraso igual o superior a 60 minutos: devolución del 50 % del billete.", "Transporte de mascotas a bordo."],
    )
    assert 0 <= otro < relevante <= 1


def test_reordenador_local_se_carga_siempre_en_float32(monkeypatch):
    # gte-multilingual-reranker-base viene en float16: en CPU sin soporte nativo es lentísimo (como Qwen3).
    import sys
    import types

    from ccf.rag.busqueda import _cargar_cross_encoder

    pedido = {}

    class CrossEncoderFalso:
        def __init__(self, modelo, **kwargs):
            pedido.update(modelo=modelo, **kwargs)

    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(float32="float32"))
    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(CrossEncoder=CrossEncoderFalso))
    _cargar_cross_encoder("Alibaba-NLP/gte-multilingual-reranker-base")
    assert pedido == {"modelo": "Alibaba-NLP/gte-multilingual-reranker-base", "device": "cpu",
                      "model_kwargs": {"dtype": "float32"}}  # fmt: skip

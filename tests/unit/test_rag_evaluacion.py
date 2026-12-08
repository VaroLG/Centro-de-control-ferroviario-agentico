"""Tests de las métricas de evaluación (src/ccf/rag/evaluacion.py; diseno_rag R9)."""

import math
from pathlib import Path

import pytest

pytest.importorskip("yaml")  # extra `rag`

from ccf.rag.catalogo import DOCUMENTOS  # noqa: E402
from ccf.rag.evaluacion import (  # noqa: E402
    PreguntaEvaluacion,
    cargar_preguntas,
    evaluar,
    mrr,
    ndcg_en_k,
    ranking_de_secciones,
    recalcular,
    recall_en_k,
    resumen,
)
from ccf.rag.modelos import FragmentoEncontrado, ResultadoBusqueda, Seccion  # noqa: E402
from ccf.rag.troceado import trocear  # noqa: E402

RAIZ = Path(__file__).resolve().parents[2]


def _resultado(*ids_trozo, rechazada=False):
    """ResultadoBusqueda con fragmentos "doc:seccion#n" en ese orden."""
    encontrados = []
    for id_trozo in ids_trozo:
        doc, resto = id_trozo.split(":", 1)
        seccion, parte = resto.split("#")
        (f,) = trocear([Seccion(doc=doc, seccion=seccion, texto="t")], DOCUMENTOS[doc])
        f = f.model_copy(update={"id": id_trozo, "parte": int(parte)})
        encontrados.append(FragmentoEncontrado(fragmento=f, puntuacion=0.5, puntuacion_fusion=0.5))
    return ResultadoBusqueda(pregunta="p", fragmentos=encontrados, rechazada=rechazada, mejor_puntuacion=0.5)


def test_ranking_cuenta_cada_seccion_una_vez():
    r = _resultado("ue:art. 19#0", "ue:art. 19#1", "rcf:2.1.2.7#0")
    assert ranking_de_secciones(r) == ["ue:art. 19", "rcf:2.1.2.7"]


def test_metricas_a_mano():
    ranking = ["rcf:1.1.1.1", "ue:art. 19", "renfe_puntualidad:Servicios Comerciales"]
    refs = {"ue:art. 19", "renfe_puntualidad:Servicios Comerciales"}
    assert recall_en_k(ranking, refs) == 1.0
    assert recall_en_k(ranking, refs, k=1) == 0.0
    assert mrr(ranking, refs) == 0.5
    esperado = (1 / math.log2(3) + 1 / math.log2(4)) / (1 + 1 / math.log2(3))  # posiciones 2 y 3 frente a 1 y 2
    assert ndcg_en_k(ranking, refs) == pytest.approx(esperado)
    assert ndcg_en_k(["ue:art. 19"], {"ue:art. 19"}) == 1.0
    assert (recall_en_k([], refs), mrr([], refs), ndcg_en_k([], refs)) == (0.0, 0.0, 0.0)


def test_evaluar_y_resumen():
    preguntas = [
        PreguntaEvaluacion(id="V1", pregunta="a", tipo="viajero", estilo="directa",
                           referencias=[{"doc": "ue", "seccion": "art. 19"}]),
        PreguntaEvaluacion(id="T1", pregunta="b", tipo="tecnico", estilo="terminos_exactos",
                           referencias=[{"doc": "rcf", "seccion": "2.1.2.7"}]),
        PreguntaEvaluacion(id="X1", pregunta="c", tipo="fuera_de_corpus", estilo="coloquial"),
    ]  # fmt: skip
    respuestas = {
        "a": _resultado("rcf:9.9.9.9#0", "ue:art. 19#0"),  # acierto en 2.ª posición
        "b": _resultado(rechazada=True),  # pregunta buena rechazada: fallo y falso rechazo
        "c": _resultado(rechazada=True),  # fuera del corpus rechazada: bien
    }
    filas = evaluar(preguntas, lambda texto: respuestas[texto])
    assert [(f.id, f.recall, f.mrr) for f in filas] == [("V1", 1.0, 0.5), ("T1", 0.0, 0.0), ("X1", None, None)]
    r = resumen(filas)
    assert (r["recall@5"], r["mrr"], r["rechazo_correcto"], r["falsos_rechazos"]) == (0.5, 0.25, 1.0, 0.5)


def test_recalcular_aplica_las_referencias_actuales_sin_volver_a_buscar():
    # Se guardó cuando X1 estaba "fuera del corpus"; luego el YAML le pone referencia (caso real: X06).
    antes = [PreguntaEvaluacion(id="X1", pregunta="c", tipo="fuera_de_corpus", estilo="directa"),
             PreguntaEvaluacion(id="Z9", pregunta="d", tipo="tecnico", estilo="directa",
                                referencias=[{"doc": "rcf", "seccion": "1.1.1.1"}])]  # fmt: skip
    respuestas = {"c": _resultado("rcf:9.9.9.9#0", "ue:art. 19#0"), "d": _resultado("rcf:1.1.1.1#0")}
    filas = evaluar(antes, lambda texto: respuestas[texto])
    ahora = [PreguntaEvaluacion(id="X1", pregunta="c", tipo="viajero", estilo="directa",
                                referencias=[{"doc": "ue", "seccion": "art. 19"}])]  # fmt: skip
    nuevas = recalcular(filas, ahora)
    assert [(f.id, f.tipo, f.fuera_de_corpus, f.recall, f.mrr) for f in nuevas] == [("X1", "viajero", False, 1.0, 0.5)]
    assert nuevas[0].referencias == ["ue:art. 19"]
    assert nuevas[0].latencia_s == filas[0].latencia_s  # lo medido no cambia; Z9 ya no está en el YAML: fuera


def test_el_yaml_real_se_carga_y_cuadra():
    preguntas = cargar_preguntas(RAIZ / "data" / "evaluacion" / "preguntas_rag.yaml")
    assert len(preguntas) == 77
    assert sum(p.fuera_de_corpus for p in preguntas) == 11
    assert len({p.id for p in preguntas}) == 77
    # Las de fuera del corpus son exactamente las de tipo fuera_de_corpus (no tienen referencias).
    assert all(p.fuera_de_corpus == (p.tipo == "fuera_de_corpus") for p in preguntas)

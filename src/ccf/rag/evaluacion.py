"""Evaluación de la RECUPERACIÓN del RAG con el conjunto de 76 preguntas (docs/diseno_rag.md R9, R12).

Mide si `buscar()` trae los fragmentos correctos, no la respuesta redactada (eso es la fase 7). Lo usa el
notebook 06 para comparar configuraciones; aquí solo hay funciones puras y la carga del YAML.

Métricas (para las 64 preguntas con referencias; cada una cuenta igual):
- Recall@5 (la principal): 1 si ALGUNA referencia sale entre los 5 primeros, 0 si no.
- MRR: 1 / posición de la primera referencia (1 si es la primera, 0,5 si es la segunda…; 0 si no sale).
- nDCG@5: tiene en cuenta TODAS las referencias y su posición (útil cuando hay varias, p. ej. Renfe + UE).
  Relevancia binaria: DCG = Σ 1/log2(posición+1) de las referencias encontradas, dividido por el máximo posible.
Y para las 12 preguntas fuera del corpus (sin referencias):
- Rechazo correcto: fracción de ellas que `buscar()` rechaza. Su contrapartida, los falsos rechazos
  (preguntas buenas rechazadas), se mide sobre las 64 con referencias.

Qué es un acierto (decidido con Álvaro el 2026-12-04): la referencia es una SECCIÓN (doc + seccion);
cualquier trozo de esa sección vale. El ranking se cuenta por secciones: si salen dos trozos del mismo
artículo, la sección cuenta UNA vez, en la posición del primero (si no, inflarían MRR y nDCG).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

from pydantic import Field

from ccf.processing.modelos import ModeloDominio
from ccf.rag.catalogo import DOCUMENTOS
from ccf.rag.modelos import ResultadoBusqueda

RUTA_PREGUNTAS = Path("data/evaluacion/preguntas_rag.yaml")  # relativa a la raíz del repo
K = 5


class Referencia(ModeloDominio):
    doc: str
    seccion: str

    @property
    def clave(self) -> str:
        return f"{self.doc}:{self.seccion}"


class PreguntaEvaluacion(ModeloDominio):
    id: str
    pregunta: str
    tipo: Literal["viajero", "tecnico", "fuera_de_corpus"]
    estilo: Literal["coloquial", "terminos_exactos", "directa"]
    referencias: list[Referencia] = Field(default_factory=list)
    respuesta_esperada: str | None = None

    @property
    def fuera_de_corpus(self) -> bool:
        return not self.referencias


class ResultadoPregunta(ModeloDominio):
    """Una fila de la tabla pregunta a pregunta del notebook 06."""

    id: str
    tipo: str
    estilo: str
    fuera_de_corpus: bool
    recall: float | None  # None en las preguntas fuera del corpus (no hay nada que encontrar)
    mrr: float | None
    ndcg: float | None
    rechazada: bool
    mejor_puntuacion: float | None
    latencia_s: float
    ranking: list[str]  # "doc:seccion" en orden, sin repetir secciones
    referencias: list[str]


def cargar_preguntas(ruta: Path = RUTA_PREGUNTAS) -> list[PreguntaEvaluacion]:
    """Lee y valida el YAML. Falla si una referencia apunta a un documento que no está en el catálogo."""
    import yaml  # import dentro: PyYAML es del extra `rag`

    datos = yaml.safe_load(Path(ruta).read_text(encoding="utf-8"))
    preguntas = [PreguntaEvaluacion.model_validate(p) for p in datos["preguntas"]]
    desconocidos = {r.doc for p in preguntas for r in p.referencias} - set(DOCUMENTOS)
    if desconocidos:
        raise ValueError(f"Referencias a documentos que no están en el catálogo: {sorted(desconocidos)}")
    return preguntas


def ranking_de_secciones(resultado: ResultadoBusqueda) -> list[str]:
    """"doc:seccion" de los fragmentos en orden, contando cada sección una vez (en su primer trozo)."""
    vistas: list[str] = []
    for encontrado in resultado.fragmentos:
        clave = f"{encontrado.fragmento.doc}:{encontrado.fragmento.seccion}"
        if clave not in vistas:
            vistas.append(clave)
    return vistas


def recall_en_k(ranking: Sequence[str], referencias: set[str], k: int = K) -> float:
    return 1.0 if referencias & set(ranking[:k]) else 0.0


def mrr(ranking: Sequence[str], referencias: set[str]) -> float:
    return next((1.0 / posicion for posicion, clave in enumerate(ranking, start=1) if clave in referencias), 0.0)


def ndcg_en_k(ranking: Sequence[str], referencias: set[str], k: int = K) -> float:
    # Posición 1 → 1/log2(2) = 1; posición 2 → 1/log2(3) ≈ 0,63; …
    dcg = sum(1.0 / math.log2(posicion + 1) for posicion, clave in enumerate(ranking[:k], start=1) if clave in referencias)
    ideal = sum(1.0 / math.log2(posicion + 1) for posicion in range(1, min(len(referencias), k) + 1))
    return dcg / ideal if ideal else 0.0


def evaluar(
    preguntas: Sequence[PreguntaEvaluacion],
    buscar: Callable[[str], ResultadoBusqueda],
    k: int = K,
) -> list[ResultadoPregunta]:
    """Pasa cada pregunta por `buscar` (cualquier configuración) y calcula sus métricas."""
    filas = []
    for p in preguntas:
        inicio = time.perf_counter()
        resultado = buscar(p.pregunta)
        latencia = time.perf_counter() - inicio
        ranking = ranking_de_secciones(resultado)
        referencias = {r.clave for r in p.referencias}
        filas.append(
            ResultadoPregunta(
                id=p.id,
                tipo=p.tipo,
                estilo=p.estilo,
                fuera_de_corpus=p.fuera_de_corpus,
                recall=None if p.fuera_de_corpus else recall_en_k(ranking, referencias, k),
                mrr=None if p.fuera_de_corpus else mrr(ranking, referencias),
                ndcg=None if p.fuera_de_corpus else ndcg_en_k(ranking, referencias, k),
                rechazada=resultado.rechazada,
                mejor_puntuacion=resultado.mejor_puntuacion,
                latencia_s=latencia,
                ranking=ranking,
                referencias=sorted(referencias),
            )
        )
    return filas


def _media(valores: Sequence[float]) -> float | None:
    return sum(valores) / len(valores) if valores else None


def resumen(filas: Sequence[ResultadoPregunta]) -> dict[str, float | None]:
    """Métricas globales. Las desgloses por tipo o estilo se hacen en el notebook (pandas)."""
    dentro = [f for f in filas if not f.fuera_de_corpus]
    fuera = [f for f in filas if f.fuera_de_corpus]
    return {
        "recall@5": _media([f.recall for f in dentro if f.recall is not None]),
        "mrr": _media([f.mrr for f in dentro if f.mrr is not None]),
        "ndcg@5": _media([f.ndcg for f in dentro if f.ndcg is not None]),
        "rechazo_correcto": _media([1.0 if f.rechazada else 0.0 for f in fuera]),
        "falsos_rechazos": _media([1.0 if f.rechazada else 0.0 for f in dentro]),
        "latencia_media_s": _media([f.latencia_s for f in filas]),
    }

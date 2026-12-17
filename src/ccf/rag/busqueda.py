"""Búsqueda del RAG: pregunta → 5 fragmentos con su cita, o rechazo (docs/diseno_rag.md R8; ADR 0010).

    pregunta ─┬─ embedding denso ──→ 20 candidatos ─┐
              └─ vector léxico ───→ 20 candidatos ─┴─ fusión RRF (Qdrant) ─→ 20 primeros
                 (opcional: LEXICO_TIPO; por defecto no)                      │
                                reordenación (gte-multilingual-reranker) ←────┘
                                                │
                       5 mejores, o RECHAZO si el mejor no llega al umbral

Por qué reordenar: los embeddings comparan la pregunta y el fragmento POR SEPARADO (un vector cada uno);
el reordenador ("cross-encoder") lee los dos JUNTOS y juzga si el fragmento responde a la pregunta.
Es mucho más preciso pero también más lento, así que solo se aplica a los 20 primeros de la fusión
(decidido con Álvaro el 2026-12-04). En CPU cuesta ~10 s por pregunta con gte y ~27 s con bge-reranker-v2-m3,
con la misma calidad (notebook 06 §4): por eso el de por defecto es gte.

Rechazo (antiobjetivo: devolver "lo menos malo" a una pregunta fuera del corpus): si la mejor puntuación
de la reordenación queda por debajo de RAG_UMBRAL_RECHAZO, no se devuelve nada. El notebook 06 §5 lo fijó en
0,5 para gte (91 % de las preguntas de fuera rechazadas, 3 % de buenas rechazadas por error).

Filtros (R8): por defecto todo, con los derogados marcados (vigente=False); con operador, sus condiciones +
las normas generales; con solo_vigentes=True, fuera también los derogados.

Uso:
    from ccf.rag.busqueda import buscar
    resultado = buscar("¿Me devuelven algo si el AVE llega 68 minutos tarde?", filtros=Filtros(operador="Renfe"))
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from ccf import config
from ccf.rag.catalogo import DOCUMENTOS, SOLO_LOCAL
from ccf.rag.embeddings import Embedder, crear_embedder
from ccf.rag.indice import IndiceIncompatible, comprobar_ficha, consultar_hibrido, crear_cliente
from ccf.rag.lexico import CodificadorLexico, crear_codificador_lexico, normalizar_palabras
from ccf.rag.modelos import Filtros, FragmentoEncontrado, ResultadoBusqueda
from ccf.rag.troceado import SOLAPAMIENTO, TAMANO_MAXIMO, texto_para_indexar

log = logging.getLogger(__name__)

CANDIDATOS_POR_VIA = 20  # R8: 20 densos + 20 léxicos
A_REORDENAR = 20  # cuántos de la fusión pasan por el reordenador
K = 5  # fragmentos que se devuelven


# =====================================================================================
# Reordenadores
# =====================================================================================


class Reordenador(Protocol):
    nombre: str

    def puntuar(self, pregunta: str, textos: Sequence[str]) -> list[float]:
        """Una puntuación entre 0 y 1 por texto: cuánto responde a la pregunta."""
        ...


def _cargar_cross_encoder(modelo: str) -> Any:
    try:
        import torch
        from sentence_transformers import CrossEncoder
    except ImportError as error:
        raise ImportError("Falta el reordenador local: `uv sync --extra rag --extra rag-modelos`") from error
    log.info("Cargando el reordenador %s (la primera vez se descarga de Hugging Face)", modelo)
    # Siempre float32, como los embeddings (embeddings._cargar_sentence_transformer): gte-multilingual-reranker
    # viene en float16 y una CPU sin soporte nativo lo emula operación a operación.
    return CrossEncoder(modelo, device="cpu", model_kwargs={"dtype": torch.float32})


class ReordenadorLocal:
    """Reordenador local con sentence-transformers (gte-multilingual-reranker-base por defecto). Se carga al usarlo.

    Devuelve probabilidades (sigmoide de la salida del modelo, entre 0 y 1): así el umbral de rechazo
    se lee como "confianza mínima" y no depende de la escala interna del modelo.
    """

    def __init__(self, modelo: str = "Alibaba-NLP/gte-multilingual-reranker-base", cargador: Callable[[str], Any] = _cargar_cross_encoder):
        self.modelo = modelo
        self.nombre = f"local:{modelo}"
        self._cargador = cargador
        self._ce: Any = None

    def puntuar(self, pregunta: str, textos: Sequence[str]) -> list[float]:
        if not textos:
            return []
        if self._ce is None:
            self._ce = self._cargador(self.modelo)
        import torch  # ya instalado con sentence-transformers

        # activation_fn explícita: la sigmoide se aplica UNA vez, sea cual sea el valor por defecto de la librería.
        puntos = self._ce.predict([(pregunta, t) for t in textos], activation_fn=torch.nn.Sigmoid())
        return [float(p) for p in puntos]


class ReordenadorFalso:
    """Fracción de las palabras (normalizadas) de la pregunta que aparecen en el texto. Para tests y CI."""

    nombre = "falso"

    def puntuar(self, pregunta: str, textos: Sequence[str]) -> list[float]:
        buscadas = set(normalizar_palabras(pregunta))
        if not buscadas:
            return [0.0 for _ in textos]
        return [len(buscadas & set(normalizar_palabras(t))) / len(buscadas) for t in textos]


def crear_reordenador(nombre: str | None = None) -> Reordenador | None:
    """El que dice RAG_REORDENADOR: un modelo, 'falso' o 'ninguno' (None = sin reordenación)."""
    nombre = nombre or config.rag_reordenador()
    if nombre.lower() == "ninguno":
        return None
    if nombre.lower() == "falso":
        return ReordenadorFalso()
    return ReordenadorLocal(nombre)


# =====================================================================================
# Filtros → Qdrant
# =====================================================================================


def filtro_qdrant(filtros: Filtros) -> Any:
    """Traduce los Filtros a un `Filter` de Qdrant (None si no filtra nada)."""
    from qdrant_client import models

    condiciones: list[Any] = []
    if filtros.solo_vigentes:
        condiciones.append(models.FieldCondition(key="vigente", match=models.MatchValue(value=True)))
    if filtros.operador is not None:
        # Sus condiciones O normas generales (operador vacío): "should" = al menos una de las dos.
        condiciones.append(
            models.Filter(
                should=[
                    models.FieldCondition(key="operador", match=models.MatchValue(value=filtros.operador)),
                    models.IsEmptyCondition(is_empty=models.PayloadField(key="operador")),
                ]
            )
        )
    return models.Filter(must=condiciones) if condiciones else None


# =====================================================================================
# Buscador
# =====================================================================================


class Buscador:
    """Junta índice, embedder, léxico y reordenador. Al crearlo comprueba que el índice sirve (indice.json).

    Se crea una vez y se reutiliza: los modelos se cargan en la primera búsqueda y se quedan en memoria.
    """

    def __init__(
        self,
        cliente: Any,
        embedder: Embedder,
        lexico: CodificadorLexico | None,
        reordenador: Reordenador | None,
        umbral: float | None = None,
        ruta_fichas: Any = None,
        candidatos: int = CANDIDATOS_POR_VIA,
        a_reordenar: int = A_REORDENAR,
    ) -> None:
        # Si hay léxico se comprueba con él; sin léxico (solo denso, notebook 06) basta con que exista la
        # colección del embedder, que se comprueba con BM25 porque siempre se indexa.
        from ccf.rag.lexico import CodificadorBM25

        self.ficha = comprobar_ficha(embedder, lexico or CodificadorBM25(), ruta_fichas)
        self.cliente, self.embedder, self.lexico, self.reordenador = cliente, embedder, lexico, reordenador
        self.umbral, self.candidatos, self.a_reordenar = umbral, candidatos, a_reordenar

    @property
    def configuracion(self) -> dict[str, str]:
        return {
            "embedder": self.embedder.nombre,
            "lexico": self.lexico.nombre if self.lexico else "ninguno",
            "reordenador": self.reordenador.nombre if self.reordenador else "ninguno",
        }

    def buscar(self, pregunta: str, k: int = K, filtros: Filtros | None = None) -> ResultadoBusqueda:
        inicio = time.perf_counter()
        filtros = filtros or Filtros()
        candidatos = consultar_hibrido(
            self.cliente,
            self.ficha.coleccion,
            self.embedder.embeber_consulta(pregunta),
            self.lexico.vector_consulta(pregunta) if self.lexico else None,
            self.lexico.vector if self.lexico else "",
            filtro=filtro_qdrant(filtros),
            candidatos=self.candidatos,
            limite=self.a_reordenar if self.reordenador else k,
        )
        comun = {"pregunta": pregunta, "umbral": self.umbral, "umbral_calibrado": self.umbral is not None,
                 "configuracion": self.configuracion}  # fmt: skip
        if not candidatos:
            return ResultadoBusqueda(**comun, rechazada=True, motivo_rechazo="ningún fragmento cumple los filtros")

        if self.reordenador is None:
            encontrados = [FragmentoEncontrado(fragmento=f, puntuacion=p, puntuacion_fusion=p) for f, p in candidatos]
        else:
            # El reordenador lee lo mismo que se indexó (ruta + texto): la ruta le dice de qué norma es.
            puntos = self.reordenador.puntuar(pregunta, [texto_para_indexar(f) for f, _ in candidatos])
            encontrados = sorted(
                (FragmentoEncontrado(fragmento=f, puntuacion=p, puntuacion_fusion=fusion) for (f, fusion), p in zip(candidatos, puntos, strict=True)),
                key=lambda e: e.puntuacion,
                reverse=True,
            )  # fmt: skip
        mejor = encontrados[0].puntuacion
        log.debug("Búsqueda en %.2f s (mejor %.3f): %s", time.perf_counter() - inicio, mejor, pregunta)

        # El umbral se calibra sobre la puntuación del reordenador: sin reordenador no se rechaza.
        if self.reordenador is not None and self.umbral is not None and mejor < self.umbral:
            return ResultadoBusqueda(
                **comun,
                rechazada=True,
                motivo_rechazo=f"ningún fragmento es fiable (mejor {mejor:.3f} < umbral {self.umbral})",
                mejor_puntuacion=mejor,
            )
        return ResultadoBusqueda(**comun, fragmentos=encontrados[:k], mejor_puntuacion=mejor)


_buscador_por_defecto: Buscador | None = None
# FastAPI ejecuta las rutas `def` en varios hilos: sin lock, dos primeras preguntas a la vez crearían dos
# buscadores y el segundo no podría abrir Qdrant embebido (auditoría 2026-12-09, punto 4).
_creando_buscador = threading.Lock()


def buscador_por_defecto() -> Buscador:
    """El buscador que dice la configuración, creado la primera vez y reutilizado después.

    Exige el índice completo (los 7 documentos y el troceado por defecto): `ccf-indexar --docs` o
    `--tamano` escriben en la misma colección, y un índice a medias daría peores respuestas sin ningún
    error (auditoría 2026-12-09, punto 3). Solo aquí: los experimentos B5 crean su Buscador aparte.
    """
    global _buscador_por_defecto
    if _buscador_por_defecto is not None:  # camino rápido: ya existe, sin esperar al lock
        return _buscador_por_defecto
    with _creando_buscador:
        if _buscador_por_defecto is not None:  # otro hilo lo creó mientras este esperaba
            return _buscador_por_defecto
        buscador = Buscador(
            crear_cliente(),
            crear_embedder(),
            crear_codificador_lexico(),
            crear_reordenador(),
            umbral=config.rag_umbral_rechazo(),
        )
        sin_indexar = [d for d in DOCUMENTOS if not buscador.ficha.fragmentos_por_doc.get(d)]
        faltan = [d for d in sin_indexar if d not in SOLO_LOCAL]  # los libres (BOE, UE) son obligatorios
        troceado = (buscador.ficha.tamano_maximo, buscador.ficha.solapamiento)
        if faltan or troceado != (TAMANO_MAXIMO, SOLAPAMIENTO):
            buscador.cliente.close()  # Qdrant embebido admite un solo cliente: si no, el siguiente intento no abre
            raise IndiceIncompatible(
                f"Índice incompleto (faltan: {', '.join(faltan) or 'ninguno'}; trozos {troceado}, se esperaba "
                f"{(TAMANO_MAXIMO, SOLAPAMIENTO)}): ejecuta `uv run ccf-indexar` sin --docs ni --tamano"
            )
        if sin_indexar:  # solo faltan textos de operadores: se busca en el resto, avisando
            log.warning("Índice sin %s (no redistribuibles, ver data/knowledge_base/README.md)", ", ".join(sin_indexar))
        _buscador_por_defecto = buscador
    return _buscador_por_defecto


def buscar(pregunta: str, k: int = K, filtros: Filtros | None = None) -> ResultadoBusqueda:
    """API pública del RAG (R10): la que usará el agente en la fase 7 como herramienta."""
    return buscador_por_defecto().buscar(pregunta, k=k, filtros=filtros)

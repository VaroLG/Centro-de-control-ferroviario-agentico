"""Embeddings del RAG: texto → vector denso (docs/diseno_rag.md R5; ADR 0010).

Una INTERFAZ (`Embedder`) y tres implementaciones intercambiables, elegidas con EMBEDDINGS_PROVIDER
(mismo patrón que el LLM en el ADR 0001):

- `EmbedderLocal` (por defecto): modelo en el portátil con sentence-transformers. Sin red ni clave al
  buscar (antiobjetivo de diseno_rag §2). La primera vez descarga el modelo a la caché de Hugging Face.
- `EmbedderApi`: endpoint compatible con OpenAI (`POST {url}/embeddings`). Sirve para OpenAI, Mistral…
  y también para LM Studio u Ollama en local. Con httpx, que ya usa el proyecto: sin SDK nuevo.
- `EmbedderFalso`: determinista y sin modelo, para los tests y la CI (R11: la CI no descarga modelos).

Por qué la interfaz separa CONSULTA y DOCUMENTO: varios modelos esperan un prefijo distinto en cada caso
("query: " / "passage: " en e5; una instrucción delante de la pregunta en Qwen3). Si se olvida, la
búsqueda empeora sin dar ningún error. Cada modelo conocido tiene su `PerfilModelo` en `PERFILES`.

Todos los vectores salen NORMALIZADOS (longitud 1): así la similitud coseno es el producto escalar, que
es lo que usará Qdrant (distancia "Cosine").

El vector DISPERSO de bge-m3 no va aquí: es la parte léxica de la búsqueda y va en lexico.py (paso 8),
porque se compara con BM25 (R6) y solo lo da FlagEmbedding.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from ccf import config

log = logging.getLogger(__name__)

Vector = list[float]


class Embedder(Protocol):
    """Lo que el índice y la búsqueda necesitan de un modelo de embeddings, sea cual sea."""

    # Identifica modelo y proveedor ("local:BAAI/bge-m3"). El índice lo guarda: los vectores de dos modelos
    # distintos no se pueden mezclar ni comparar, y así se detecta indexar con uno y buscar con otro.
    nombre: str

    def embeber_documentos(self, textos: Sequence[str]) -> list[Vector]: ...

    def embeber_consulta(self, texto: str) -> Vector: ...


@dataclass(frozen=True)
class PerfilModelo:
    """Prefijos que espera cada modelo (sacados de su ficha en Hugging Face)."""

    prefijo_consulta: str = ""
    prefijo_documento: str = ""


# Qwen3-Embedding pide una instrucción delante de la PREGUNTA ("Instruct: …\nQuery:…", sin espacio tras
# los dos puntos, como en su ficha) y nada delante de los documentos. La ficha recomienda escribirla en inglés.
INSTRUCCION_QWEN3 = (
    "Instruct: Given a question in Spanish about railway traffic rules or rail passenger rights, "
    "retrieve the passages that answer it\nQuery:"
)
PERFILES: dict[str, PerfilModelo] = {
    "BAAI/bge-m3": PerfilModelo(),  # bge-m3 no usa prefijos para recuperar
    "intfloat/multilingual-e5-large": PerfilModelo("query: ", "passage: "),
    "Qwen/Qwen3-Embedding-0.6B": PerfilModelo(prefijo_consulta=INSTRUCCION_QWEN3),
}
MODELO_LOCAL_POR_DEFECTO = "BAAI/bge-m3"  # R5: modelo de partida


def _perfil(modelo: str) -> PerfilModelo:
    if modelo not in PERFILES:
        log.warning("Modelo de embeddings sin perfil (%s): se usa sin prefijos", modelo)
    return PERFILES.get(modelo, PerfilModelo())


def normalizar(vector: Sequence[float]) -> Vector:
    """Divide por la longitud para que quede de longitud 1 (un vector nulo se devuelve tal cual)."""
    norma = math.sqrt(sum(x * x for x in vector))
    return [float(x) / norma for x in vector] if norma else [float(x) for x in vector]


# =====================================================================================
# Falso (tests y CI)
# =====================================================================================


class EmbedderFalso:
    """Vector determinista a partir de las PALABRAS del texto ("hashing trick").

    Cada palabra cae, según su hash, en una posición del vector (y suma +1 o −1). Dos textos que
    comparten palabras se parecen y dos que no comparten ninguna, casi nada. Basta para probar la
    búsqueda de punta a punta sin descargar modelos. No entiende sinónimos: eso solo lo da un modelo real.
    """

    def __init__(self, dimension: int = 256) -> None:
        self.dimension = dimension
        self.nombre = f"falso:{dimension}"

    def _vector(self, texto: str) -> Vector:
        vector = [0.0] * self.dimension
        for palabra in re.findall(r"\w+", texto.lower()):
            # md5 y no hash(): hash() de Python cambia entre ejecuciones y el vector no sería reproducible.
            h = int(hashlib.md5(palabra.encode("utf-8")).hexdigest(), 16)
            vector[h % self.dimension] += 1.0 if (h >> 64) % 2 else -1.0
        if not any(vector):
            vector[0] = 1.0  # texto sin palabras: un vector fijo (Qdrant no admite el vector nulo con coseno)
        return normalizar(vector)

    def embeber_documentos(self, textos: Sequence[str]) -> list[Vector]:
        return [self._vector(t) for t in textos]

    def embeber_consulta(self, texto: str) -> Vector:
        return self._vector(texto)


# =====================================================================================
# Local (sentence-transformers)
# =====================================================================================


def _cargar_sentence_transformer(modelo: str) -> Any:
    """Carga el modelo en CPU (diseno_rag §3). Import dentro: sentence-transformers es del extra `rag-modelos`."""
    try:
        import torch
        from sentence_transformers import SentenceTransformer
    except ImportError as error:
        raise ImportError("Faltan los modelos locales: `uv sync --extra rag --extra rag-modelos`") from error
    log.info("Cargando el modelo de embeddings %s (la primera vez se descarga de Hugging Face)", modelo)
    # Siempre float32. Algunos modelos se guardan en bfloat16 (Qwen3-Embedding) y sentence-transformers los
    # carga así; una CPU sin bfloat16 nativo (sin AVX-512 BF16 ni AMX, como la del portátil) lo emula
    # operación a operación: B3 iba a tardar ~6 h en indexar (2026-12-08). En float32 usa las rutinas
    # optimizadas de CPU. bge-m3 y e5 ya venían en float32: para ellos no cambia nada.
    return SentenceTransformer(modelo, device="cpu", model_kwargs={"dtype": torch.float32})


class EmbedderLocal:
    """Modelo local con sentence-transformers. Se carga la PRIMERA vez que se usa, no al crearlo.

    `cargador` solo existe para los tests: permite pasar un modelo falso sin tener sentence-transformers.
    """

    def __init__(
        self,
        modelo: str = MODELO_LOCAL_POR_DEFECTO,
        tamano_lote: int = 16,
        cargador: Callable[[str], Any] = _cargar_sentence_transformer,
    ) -> None:
        self.modelo = modelo
        self.nombre = f"local:{modelo}"
        self.perfil = _perfil(modelo)
        self.tamano_lote = tamano_lote  # textos por pasada; más grande = más rápido y más memoria
        self._cargador = cargador
        self._st: Any = None

    @property
    def _sentence_transformer(self) -> Any:
        if self._st is None:
            self._st = self._cargador(self.modelo)
        return self._st

    def _codificar(self, textos: Sequence[str], prefijo: str) -> list[Vector]:
        vectores = self._sentence_transformer.encode(
            [prefijo + t for t in textos],
            batch_size=self.tamano_lote,
            normalize_embeddings=True,
            show_progress_bar=len(textos) > 100,  # barra solo al indexar, no en cada consulta
        )
        return [[float(x) for x in v] for v in vectores]  # numpy → listas de float (lo que espera Qdrant)

    def embeber_documentos(self, textos: Sequence[str]) -> list[Vector]:
        return self._codificar(textos, self.perfil.prefijo_documento)

    def embeber_consulta(self, texto: str) -> Vector:
        return self._codificar([texto], self.perfil.prefijo_consulta)[0]


# =====================================================================================
# API compatible con OpenAI
# =====================================================================================


class EmbedderApi:
    """`POST {url}/embeddings` con {"model", "input": [textos]} → {"data": [{"index", "embedding"}]}.

    `cliente` solo existe para los tests (un httpx.Client con transporte simulado).
    """

    def __init__(
        self,
        modelo: str,
        url: str,
        clave: str | None = None,
        tamano_lote: int = 64,
        cliente: httpx.Client | None = None,
    ) -> None:
        self.modelo = modelo
        self.nombre = f"api:{modelo}"
        self.perfil = _perfil(modelo)
        self.url = url.rstrip("/")
        self.tamano_lote = tamano_lote
        cabeceras = {"Authorization": f"Bearer {clave}"} if clave else {}
        self._cliente = cliente or httpx.Client(timeout=60.0)
        self._cabeceras = cabeceras

    def _pedir(self, textos: list[str]) -> list[Vector]:
        respuesta = self._cliente.post(
            f"{self.url}/embeddings", json={"model": self.modelo, "input": textos}, headers=self._cabeceras
        )
        respuesta.raise_for_status()
        datos = sorted(respuesta.json()["data"], key=lambda d: d["index"])  # el orden no está garantizado
        if len(datos) != len(textos):
            raise ValueError(f"La API devolvió {len(datos)} vectores para {len(textos)} textos")
        return [normalizar(d["embedding"]) for d in datos]

    def _codificar(self, textos: Sequence[str], prefijo: str) -> list[Vector]:
        con_prefijo = [prefijo + t for t in textos]
        vectores: list[Vector] = []
        for inicio in range(0, len(con_prefijo), self.tamano_lote):  # por lotes: las API limitan el tamaño
            vectores.extend(self._pedir(con_prefijo[inicio : inicio + self.tamano_lote]))
        return vectores

    def embeber_documentos(self, textos: Sequence[str]) -> list[Vector]:
        return self._codificar(textos, self.perfil.prefijo_documento)

    def embeber_consulta(self, texto: str) -> Vector:
        return self._codificar([texto], self.perfil.prefijo_consulta)[0]


# =====================================================================================
# Fábrica
# =====================================================================================


def crear_embedder(proveedor: str | None = None, modelo: str | None = None) -> Embedder:
    """El embedder que dice la configuración (EMBEDDINGS_PROVIDER / EMBEDDINGS_MODEL), o el que se pida."""
    proveedor = (proveedor or config.embeddings_proveedor()).lower()
    modelo = modelo or config.embeddings_modelo()
    if proveedor == "falso":
        return EmbedderFalso()
    if proveedor == "local":
        return EmbedderLocal(modelo or MODELO_LOCAL_POR_DEFECTO)
    if proveedor == "api":
        if not modelo:
            raise ValueError("Con EMBEDDINGS_PROVIDER=api hay que indicar EMBEDDINGS_MODEL")
        return EmbedderApi(modelo, config.embeddings_api_url(), config.embeddings_api_clave())
    raise ValueError(f"EMBEDDINGS_PROVIDER desconocido: {proveedor!r} (vale: local, api, falso)")

"""Índice del RAG en Qdrant: crear, indexar y consultar (docs/diseno_rag.md R7, R8, R10).

Qdrant EMBEBIDO: sin servidor, guarda todo en una carpeta (data/vectorstore/, ignorada por git). En la
fase 9 basta con poner QDRANT_URL para usar el contenedor; el resto del código no cambia (R7).

Qué hay en el índice (decidido con Álvaro el 2026-12-04):
- UNA COLECCIÓN POR MODELO DENSO ("ccf_bge-m3", "ccf_multilingual-e5-large"…). El notebook 06 puede tener
  los tres modelos indexados a la vez y compararlos sin reindexar.
- En cada colección, por fragmento (un "punto" de Qdrant):
    · vector "denso" (embeddings.py), distancia coseno;
    · vector disperso "bm25" SIEMPRE (barato, sin modelo), con `modifier=IDF`: Qdrant pone el IDF (lexico.py);
    · vector disperso "disperso" (bge-m3) solo si se pide, porque obliga a pasar otra vez por el modelo;
    · "payload": todos los campos del Fragmento (texto, cita, doc, operador, vigente…) para filtrar y citar.
- La FICHA del índice (data/vectorstore/indice.json): con qué modelo, partes léxicas, tamaño de trozo y
  cuántos fragmentos por documento se hizo cada colección. `comprobar_ficha` la compara con la configuración
  al buscar: indexar con un modelo y buscar con otro no da ningún error en Qdrant, solo resultados basura.

Ojo con el modo embebido: solo UN proceso puede abrir la carpeta a la vez (Qdrant la bloquea). Si la API
la tiene abierta, `ccf-indexar` o el notebook fallarán al abrirla: hay que cerrar el otro primero.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import Field

from ccf import config
from ccf.processing.modelos import ModeloDominio
from ccf.rag.embeddings import Embedder
from ccf.rag.lexico import CodificadorLexico, VectorDisperso
from ccf.rag.modelos import Fragmento
from ccf.rag.troceado import texto_para_indexar

log = logging.getLogger(__name__)

VECTOR_DENSO = "denso"
NOMBRE_FICHAS = "indice.json"
TAMANO_LOTE_SUBIDA = 64  # puntos por llamada a Qdrant


class IndiceIncompatible(RuntimeError):
    """El índice no existe o se creó con otro modelo / otras partes léxicas: hay que reindexar."""


class FichaIndice(ModeloDominio):
    """Con qué se hizo una colección. Se guarda en indice.json, una entrada por colección."""

    coleccion: str
    embedder: str  # Embedder.nombre, p. ej. "local:BAAI/bge-m3"
    dimension: int
    lexicos: dict[str, str]  # vector → codificador: {"bm25": "bm25:k1=1.2,b=0.75", "disperso": "disperso:BAAI/bge-m3"}
    tamano_maximo: int
    solapamiento: int
    fragmentos_por_doc: dict[str, int]
    creado: datetime = Field(default_factory=lambda: datetime.now(UTC))


# =====================================================================================
# Cliente, nombres y fichas
# =====================================================================================


def crear_cliente(ruta: str | Path | None = None, url: str | None = None) -> Any:
    """Cliente de Qdrant: servidor si hay URL (QDRANT_URL), si no embebido en la carpeta (VECTORSTORE_RUTA)."""
    try:
        from qdrant_client import QdrantClient  # import dentro: es del extra `rag`
    except ImportError as error:
        raise ImportError("Falta qdrant-client: `uv sync --extra rag --extra rag-modelos`") from error

    url = url or config.qdrant_url()
    if url:
        return QdrantClient(url=url)
    ruta = Path(ruta or config.vectorstore_ruta())
    ruta.mkdir(parents=True, exist_ok=True)
    return QdrantClient(path=str(ruta))


def nombre_coleccion(embedder: Embedder) -> str:
    """"local:BAAI/bge-m3" → "ccf_bge-m3" (sin proveedor ni organización; solo letras, números y guiones)."""
    modelo = embedder.nombre.split(":", 1)[-1].split("/")[-1]
    return "ccf_" + re.sub(r"[^a-z0-9]+", "-", modelo.lower()).strip("-")


def _ruta_fichas(ruta: str | Path | None) -> Path:
    return Path(ruta or config.vectorstore_ruta()) / NOMBRE_FICHAS


def leer_fichas(ruta: str | Path | None = None) -> dict[str, FichaIndice]:
    archivo = _ruta_fichas(ruta)
    if not archivo.exists():
        return {}
    datos = json.loads(archivo.read_text(encoding="utf-8"))
    return {nombre: FichaIndice.model_validate(ficha) for nombre, ficha in datos.items()}


def _guardar_ficha(ficha: FichaIndice, ruta: str | Path | None) -> None:
    fichas = leer_fichas(ruta)
    fichas[ficha.coleccion] = ficha  # sustituye la de esa colección; las de otros modelos se conservan
    archivo = _ruta_fichas(ruta)
    archivo.parent.mkdir(parents=True, exist_ok=True)
    contenido = {nombre: f.model_dump(mode="json") for nombre, f in sorted(fichas.items())}
    archivo.write_text(json.dumps(contenido, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def comprobar_ficha(embedder: Embedder, lexico: CodificadorLexico, ruta: str | Path | None = None) -> FichaIndice:
    """La ficha de la colección de este embedder, si sirve para buscar con este embedder y este léxico.

    Si no, IndiceIncompatible con lo que hay que hacer, en vez de devolver resultados sin sentido.
    """
    coleccion = nombre_coleccion(embedder)
    ficha = leer_fichas(ruta).get(coleccion)
    if ficha is None:
        raise IndiceIncompatible(f"No hay índice para {embedder.nombre} (colección {coleccion}): ejecuta `uv run ccf-indexar`")
    if ficha.embedder != embedder.nombre:
        raise IndiceIncompatible(f"La colección {coleccion} se indexó con {ficha.embedder}, no con {embedder.nombre}: reindexa")
    if ficha.lexicos.get(lexico.vector) != lexico.nombre:
        indexado = ficha.lexicos.get(lexico.vector, "nada")
        pista = " --con-disperso" if lexico.vector == "disperso" else ""
        raise IndiceIncompatible(
            f"Se pide léxico {lexico.nombre} pero la colección tiene {indexado}: ejecuta `uv run ccf-indexar{pista}`"
        )
    return ficha


# =====================================================================================
# Indexar
# =====================================================================================


def id_punto(fragmento_id: str) -> str:
    """Qdrant solo acepta enteros o UUID como id: UUID estable a partir de "doc:seccion#n"."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"ccf-rag/{fragmento_id}"))


def _disperso_qdrant(vector: VectorDisperso) -> Any:
    from qdrant_client import models

    return models.SparseVector(indices=vector.indices, values=vector.valores)


def indexar(
    fragmentos: Sequence[Fragmento],
    embedder: Embedder,
    lexicos: Sequence[CodificadorLexico],
    cliente: Any,
    tamano_maximo: int,
    solapamiento: int,
    ruta_fichas: str | Path | None = None,
) -> FichaIndice:
    """(Re)crea la colección del embedder con todos los fragmentos y guarda su ficha.

    Se reconstruye ENTERA cada vez: así nunca quedan trozos de una versión anterior de un documento,
    y la longitud media de BM25 corresponde siempre al corpus indexado.
    """
    from qdrant_client import models

    if not fragmentos:
        raise ValueError("No hay fragmentos que indexar")
    coleccion = nombre_coleccion(embedder)
    textos = [texto_para_indexar(f) for f in fragmentos]

    log.info("Embeddings densos de %d fragmentos con %s…", len(textos), embedder.nombre)
    densos = embedder.embeber_documentos(textos)
    dispersos = {}
    for lexico in lexicos:
        log.info("Vectores léxicos (%s)…", lexico.nombre)
        dispersos[lexico.vector] = lexico.vectores_documentos(textos)

    if cliente.collection_exists(coleccion):
        cliente.delete_collection(coleccion)
    cliente.create_collection(
        coleccion,
        vectors_config={VECTOR_DENSO: models.VectorParams(size=len(densos[0]), distance=models.Distance.COSINE)},
        sparse_vectors_config={
            lexico.vector: models.SparseVectorParams(modifier=models.Modifier.IDF if lexico.usa_idf else None)
            for lexico in lexicos
        },
    )
    puntos = [
        models.PointStruct(
            id=id_punto(f.id),
            vector={VECTOR_DENSO: densos[i]} | {v: _disperso_qdrant(dispersos[v][i]) for v in dispersos},
            payload=f.model_dump(mode="json"),
        )
        for i, f in enumerate(fragmentos)
    ]
    for inicio in range(0, len(puntos), TAMANO_LOTE_SUBIDA):
        cliente.upsert(coleccion, points=puntos[inicio : inicio + TAMANO_LOTE_SUBIDA])

    ficha = FichaIndice(
        coleccion=coleccion,
        embedder=embedder.nombre,
        dimension=len(densos[0]),
        lexicos={lexico.vector: lexico.nombre for lexico in lexicos},
        tamano_maximo=tamano_maximo,
        solapamiento=solapamiento,
        fragmentos_por_doc=dict(sorted(Counter(f.doc for f in fragmentos).items())),
    )
    _guardar_ficha(ficha, ruta_fichas)
    log.info("Colección %s: %d fragmentos indexados", coleccion, len(puntos))
    return ficha


# =====================================================================================
# Consultar
# =====================================================================================


def consultar_hibrido(
    cliente: Any,
    coleccion: str,
    vector_denso: Sequence[float],
    vector_lexico: VectorDisperso | None,
    nombre_lexico: str,
    filtro: Any = None,
    candidatos: int = 20,
    limite: int = 20,
) -> list[tuple[Fragmento, float]]:
    """`candidatos` por la vía densa + `candidatos` por la léxica → fusión RRF en Qdrant → `limite` (R8).

    Con `vector_lexico=None` busca solo por la vía densa (para comparar en el notebook 06). El filtro
    (Qdrant `Filter`) se aplica en cada vía, ANTES de quedarse con los candidatos. Devuelve los
    fragmentos con su puntuación de fusión (más alta = mejor); la reordenación va en busqueda.py.
    """
    from qdrant_client import models

    if vector_lexico is None:
        respuesta = cliente.query_points(
            coleccion, query=list(vector_denso), using=VECTOR_DENSO, query_filter=filtro, limit=limite, with_payload=True
        )
    else:
        respuesta = cliente.query_points(
            coleccion,
            prefetch=[
                models.Prefetch(query=list(vector_denso), using=VECTOR_DENSO, filter=filtro, limit=candidatos),
                models.Prefetch(query=_disperso_qdrant(vector_lexico), using=nombre_lexico, filter=filtro, limit=candidatos),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=limite,
            with_payload=True,
        )
    return [(Fragmento.model_validate(p.payload), p.score) for p in respuesta.points]

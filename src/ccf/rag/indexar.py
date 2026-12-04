"""Comando `uv run ccf-indexar`: lee data/knowledge_base, trocea e indexa en Qdrant (docs/diseno_rag.md R10).

Qué hace:
1. Carga cada documento del catálogo con su cargador. Si falta alguno (los de Renfe, Ouigo e Iryo solo
   están en local), AVISA y sigue con los demás (riesgo de diseno_rag §7: las webs cambian).
2. Trocea y registra cuántas secciones y fragmentos da cada documento.
3. Indexa en la colección del modelo de embeddings configurado (EMBEDDINGS_PROVIDER / EMBEDDINGS_MODEL),
   siempre con BM25 y, con --con-disperso (o LEXICO_TIPO=disperso), también con el disperso de bge-m3.

Ejemplos:
    uv run ccf-indexar                       # bge-m3 + BM25
    uv run ccf-indexar --con-disperso        # además, el disperso de bge-m3 (notebook 06)
    EMBEDDINGS_MODEL=intfloat/multilingual-e5-large uv run ccf-indexar   # otra colección, otro modelo
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from ccf.rag.catalogo import CARPETA_KNOWLEDGE_BASE, DOCUMENTOS
from ccf.rag.modelos import Documento, Fragmento

log = logging.getLogger(__name__)


def fragmentos_del_corpus(
    documentos: list[Documento], carpeta: Path, tamano_maximo: int, solapamiento: int
) -> list[Fragmento]:
    """Carga y trocea los documentos que estén; avisa de los que falten."""
    from ccf.rag.cargadores import cargar_documento
    from ccf.rag.troceado import trocear

    fragmentos: list[Fragmento] = []
    for ficha in documentos:
        if not (carpeta / ficha.archivo).exists():
            log.warning("Falta %s (%s): se indexa sin él. Ver data/knowledge_base/README.md", ficha.archivo, ficha.clave)
            continue
        secciones = cargar_documento(ficha, carpeta)
        trozos = trocear(secciones, ficha, tamano_maximo, solapamiento)
        log.info("%-18s %4d secciones → %4d fragmentos", ficha.clave, len(secciones), len(trozos))
        fragmentos.extend(trozos)
    return fragmentos


def main(argv: list[str] | None = None) -> None:
    from ccf import config
    from ccf.observability.logs import configurar_logging
    from ccf.rag.embeddings import crear_embedder
    from ccf.rag.indice import crear_cliente, indexar
    from ccf.rag.lexico import CodificadorBM25, CodificadorDispersoBgeM3
    from ccf.rag.troceado import SOLAPAMIENTO, TAMANO_MAXIMO

    parser = argparse.ArgumentParser(prog="ccf-indexar", description="Trocea data/knowledge_base e indexa en Qdrant.")
    parser.add_argument("--con-disperso", action="store_true", help="guardar también el disperso de bge-m3 (lento)")
    parser.add_argument("--docs", nargs="+", choices=sorted(DOCUMENTOS), help="solo estos documentos (pruebas)")
    parser.add_argument("--tamano", type=int, default=TAMANO_MAXIMO, help="caracteres máximos por trozo")
    parser.add_argument("--solapamiento", type=int, default=SOLAPAMIENTO, help="caracteres repetidos entre trozos")
    args = parser.parse_args(argv)
    config.cargar_env()
    configurar_logging()

    documentos = [DOCUMENTOS[c] for c in (args.docs or DOCUMENTOS)]
    fragmentos = fragmentos_del_corpus(documentos, CARPETA_KNOWLEDGE_BASE, args.tamano, args.solapamiento)
    lexicos = [CodificadorBM25()]
    if args.con_disperso or config.lexico_tipo() == "disperso":
        lexicos.append(CodificadorDispersoBgeM3())
    ficha = indexar(fragmentos, crear_embedder(), lexicos, crear_cliente(), args.tamano, args.solapamiento)
    log.info("Índice listo: %s · %s · %s", ficha.coleccion, ficha.embedder, ", ".join(ficha.lexicos))

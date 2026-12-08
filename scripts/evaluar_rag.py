"""Lanza un bloque de experimentos del RAG para el notebook 06 (src/ccf/rag/experimentos.py; diseno_rag R12).

Se ejecuta en una terminal APARTE (puede tardar) y deja los resultados en data/evaluacion/resultados/.
El notebook 06 solo lee esos archivos: se puede abrir y volver a ejecutar mientras un bloque calcula,
pero NO abrir el índice desde el notebook a la vez (Qdrant embebido admite un solo proceso).

Orden (uno por modelo; si se corta, relanzar el mismo comando sigue por donde iba):
    uv sync --extra rag --extra rag-modelos
    uv run python scripts/evaluar_rag.py --bloque B1          # bge-m3: reindexa con disperso + 6 configuraciones
    uv run python scripts/evaluar_rag.py --bloque B2          # e5-large (descarga ~2,2 GB la primera vez)
    uv run python scripts/evaluar_rag.py --bloque B3          # Qwen3-Embedding-0.6B (~1,2 GB)
    # mirar el notebook 06 §3 y elegir la ganadora; después:
    uv run python scripts/evaluar_rag.py --bloque B4 --config bge-m3__bm25__rr
    uv run python scripts/evaluar_rag.py --bloque B5 --config bge-m3__bm25__rr --tamanos 1000 2000
    uv run python scripts/evaluar_rag.py --bloque B6 --config bge-m3__ninguno__rr   # reordenadores más rápidos

Para B4 y B6 (latencia) conviene no tener nada pesado abierto: los tiempos son los del portátil en ese momento.
El log se escribe en pantalla y en data/evaluacion/resultados/logs/<bloque>.log.
"""

from __future__ import annotations

import argparse
import logging
import os
import time
from pathlib import Path

from ccf import config
from ccf.observability.logs import FormatoTexto, configurar_logging
from ccf.rag.experimentos import BLOQUES, CARPETA_RESULTADOS, ejecutar_bloque

log = logging.getLogger("evaluar_rag")


def main() -> None:
    parser = argparse.ArgumentParser(description="Bloques de experimentos del RAG (notebook 06).")
    parser.add_argument("--bloque", required=True, choices=BLOQUES)
    parser.add_argument("--config", help="configuración ganadora para B4 y B5, p. ej. bge-m3__bm25__rr")
    parser.add_argument("--tamanos", nargs="+", type=int, default=[], help="B5: tamaños de trozo (caracteres)")
    args = parser.parse_args()

    config.cargar_env()
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # aviso inofensivo en Windows (no_repetir)
    configurar_logging(formato="texto")
    # Además de la pantalla, a un archivo: el bloque puede durar y la terminal cerrarse.
    carpeta_logs = CARPETA_RESULTADOS / "logs"
    carpeta_logs.mkdir(parents=True, exist_ok=True)
    archivo = logging.FileHandler(Path(carpeta_logs) / f"{args.bloque}.log", encoding="utf-8")
    archivo.setFormatter(FormatoTexto())
    logging.getLogger().addHandler(archivo)

    inicio = time.perf_counter()
    hechas = ejecutar_bloque(args.bloque, args.config, args.tamanos)
    log.info("%s terminado en %.1f min: %d configuraciones nuevas %s",
             args.bloque, (time.perf_counter() - inicio) / 60, len(hechas), hechas)  # fmt: skip


if __name__ == "__main__":
    main()

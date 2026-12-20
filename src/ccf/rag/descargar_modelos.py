"""Descarga los modelos locales del RAG (embeddings y reordenador) a la caché de Hugging Face y termina.

    python -m ccf.rag.descargar_modelos        # en local: uv run python -m ccf.rag.descargar_modelos

Para qué: el RAG necesita dos modelos en CPU (bge-m3 para convertir textos en vectores y gte para reordenar,
unos 2,3 GB). La API los carga la primera vez que alguien pregunta por la documentación, sin red
(HF_HUB_OFFLINE=1 en la imagen), así que tienen que estar descargados ANTES. En Docker lo hace el servicio
`modelos` de docker-compose.yml, que ejecuta este módulo una vez y deja los modelos en el volumen `hf-modelos`;
la API monta ese mismo volumen en solo lectura.

Qué modelos: los que diga la configuración, con las mismas funciones que usa el RAG (crear_embedder y
crear_reordenador). Así, si alguien cambia EMBEDDINGS_MODEL o RAG_REORDENADOR en el .env, se descarga ese.
Si un modelo no es local (EMBEDDINGS_PROVIDER=api, RAG_REORDENADOR=ninguno), no hay nada que descargar.

DESCARGAR_MODELOS_RAG=no lo apaga: para desplegar solo la parte de los trenes, sin la búsqueda en la
documentación (el panel y el resto del asistente funcionan igual).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

NO = {"no", "0", "false"}  # valores de DESCARGAR_MODELOS_RAG que apagan la descarga


def descargar(
    cargar_embeddings: Callable[[str], Any] | None = None,
    cargar_reordenador: Callable[[str], Any] | None = None,
) -> list[str]:
    """Carga una vez cada modelo LOCAL de la configuración y devuelve sus nombres.

    Cargar es descargar: sentence-transformers baja el modelo a la caché de Hugging Face (HF_HOME) la primera
    vez y las siguientes lo lee de ahí. Se cargan con los cargadores del propio RAG (los mismos argumentos que
    usará la API), sin calcular nada: no hace falta ninguna pregunta de prueba.
    Los dos parámetros solo existen para los tests (un cargador falso, sin red ni torch).
    """
    from ccf.rag.busqueda import ReordenadorLocal, _cargar_cross_encoder, crear_reordenador
    from ccf.rag.embeddings import EmbedderLocal, _cargar_sentence_transformer, crear_embedder

    descargados: list[str] = []
    embedder = crear_embedder()
    if isinstance(embedder, EmbedderLocal):
        (cargar_embeddings or _cargar_sentence_transformer)(embedder.modelo)
        descargados.append(embedder.modelo)
    reordenador = crear_reordenador()
    if isinstance(reordenador, ReordenadorLocal):
        (cargar_reordenador or _cargar_cross_encoder)(reordenador.modelo)
        descargados.append(reordenador.modelo)
    return descargados


def activada() -> bool:
    """Si hay que descargar: sí por defecto; DESCARGAR_MODELOS_RAG=no lo apaga."""
    return os.environ.get("DESCARGAR_MODELOS_RAG", "si").strip().lower() not in NO


def main() -> None:
    from ccf import config
    from ccf.observability.logs import configurar_logging

    config.cargar_env()
    configurar_logging()
    if not activada():
        log.info("DESCARGAR_MODELOS_RAG=no: sin modelos del RAG (la búsqueda en la documentación no estará disponible)")
        return
    modelos = descargar()
    log.info("Modelos del RAG listos en la caché de Hugging Face: %s", ", ".join(modelos) or "ninguno local")


if __name__ == "__main__":
    main()

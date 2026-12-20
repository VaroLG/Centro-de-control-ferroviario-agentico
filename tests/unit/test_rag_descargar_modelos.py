"""Tests de la descarga de modelos del RAG (src/ccf/rag/descargar_modelos.py), con cargadores falsos: sin red ni torch."""

import pytest

from ccf.rag import descargar_modelos


def _cargadores():
    """Dos cargadores falsos que apuntan qué modelo se les pidió cargar."""
    cargados: list[str] = []
    return cargados, cargados.append, cargados.append


def test_descarga_los_dos_modelos_locales_por_defecto(monkeypatch):
    monkeypatch.delenv("EMBEDDINGS_PROVIDER", raising=False)
    monkeypatch.delenv("EMBEDDINGS_MODEL", raising=False)
    monkeypatch.delenv("RAG_REORDENADOR", raising=False)
    cargados, emb, reo = _cargadores()
    nombres = descargar_modelos.descargar(emb, reo)
    # Los de la configuración por defecto: los mismos que cargará la API.
    assert cargados == nombres == ["BAAI/bge-m3", "Alibaba-NLP/gte-multilingual-reranker-base"]


def test_respeta_el_modelo_elegido_en_la_configuracion(monkeypatch):
    monkeypatch.setenv("EMBEDDINGS_PROVIDER", "local")
    monkeypatch.setenv("EMBEDDINGS_MODEL", "intfloat/multilingual-e5-large")
    monkeypatch.setenv("RAG_REORDENADOR", "ninguno")  # sin reordenador: nada que descargar para él
    cargados, emb, reo = _cargadores()
    assert descargar_modelos.descargar(emb, reo) == ["intfloat/multilingual-e5-large"] == cargados


def test_sin_modelos_locales_no_descarga_nada(monkeypatch):
    monkeypatch.setenv("EMBEDDINGS_PROVIDER", "falso")
    monkeypatch.setenv("RAG_REORDENADOR", "falso")
    cargados, emb, reo = _cargadores()
    assert descargar_modelos.descargar(emb, reo) == [] == cargados


@pytest.mark.parametrize(("valor", "esperado"), [(None, True), ("si", True), ("no", False), (" NO ", False), ("0", False)])
def test_descargar_modelos_rag_no_la_apaga(monkeypatch, valor, esperado):
    if valor is None:
        monkeypatch.delenv("DESCARGAR_MODELOS_RAG", raising=False)
    else:
        monkeypatch.setenv("DESCARGAR_MODELOS_RAG", valor)
    assert descargar_modelos.activada() is esperado

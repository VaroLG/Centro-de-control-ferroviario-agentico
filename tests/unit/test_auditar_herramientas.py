"""Test de la auditoría de herramientas sin LLM (scripts/auditar_herramientas.py, 2026-12-11).

La auditoría ejecuta las herramientas del agente contra la API (como hace el modelo) y señala lo que lo confundiría:
nombres de estación que no resuelven, trenes con dato no fiable, recorridos que no cuadran… Aquí se ejecuta contra
la base de ejemplo de los agentes, donde se sabe qué tiene que encontrar.
"""

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("langchain_core")  # usa las Herramientas del agente: necesita el extra `agentes`

from agentes_falsos import base_de_ejemplo, cliente_contra  # noqa: E402

from ccf.agentes.herramientas import Herramientas  # noqa: E402


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("auditar_herramientas", Path("scripts/auditar_herramientas.py"))
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture
def auditoria(script):
    with cliente_contra(base_de_ejemplo()) as cliente:
        herramientas = Herramientas(cliente, buscar=lambda *a: None, ahora=lambda: None, glosario={})
        yield script.auditar(herramientas, cliente, nombres=["Ávila", "avila norte", "Madrid", "Atlántida"])


def test_estaciones_resueltas_ambiguas_y_que_no_existen(auditoria):
    e = auditoria["estaciones"]
    assert e["resuelta"] == {"avila norte": "Ávila-Norte"}
    # E6 (2026-12-11): "Ávila" es exacta, pero "Ávila-Norte" la contiene: se pregunta cuál.
    assert e["candidatas"] == {
        "Ávila": ["Ávila", "Ávila-Norte"],
        "Madrid": ["Madrid - Atocha Cercanías", "Madrid-Chamartín", "Madrid-Puerta de Atocha"],
    }
    assert e["no_existe"] == ["Atlántida"]


def test_trenes_no_fiables_y_sin_recorrido(auditoria):
    t = auditoria["trenes"]
    assert "15255" in t["no_fiables"]
    assert {"00400", "00402", "00403"} <= set(t["con_recorrido"])
    assert t["proxima_fuera_del_recorrido"] == []  # en la base de ejemplo todos cuadran
    assert t["codigos_en_varias_fechas"] == ["00622"]


def test_nota_de_trenes_con_retraso_filtrados(auditoria):
    # La nota decía "de toda la red" también con la lista filtrada (hallazgo del 2026-12-11, ya arreglado).
    assert auditoria["notas"]["trenes_con_retraso_cercanias"] is None


def test_informe_en_markdown(script, auditoria):
    texto = script.informe(auditoria)
    assert texto.startswith("# Auditoría de herramientas") and "Atlántida" in texto

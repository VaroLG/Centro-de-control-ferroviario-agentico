"""Test del script de la prueba Ultra frente a Super (docs/plan_agentes.md, Tarea 5, paso 2; diseño A2).

El script se lanza a mano con la clave real; aquí se ejecuta con LLM_PROVIDER=falso y un guion, para que
no tenga "errores tontos" (columnas, recuento, clasificación) cuando Álvaro lo lance de verdad.
Los scripts no son un paquete: se cargan por su ruta con importlib.
"""

import csv
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("langchain_core")  # sin el extra `agentes` este test se salta

from langchain_core.messages import AIMessage  # noqa: E402


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("probar_modelos_llm", Path("scripts/probar_modelos_llm.py"))
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(autouse=True)
def proveedor_falso(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "falso")
    monkeypatch.setenv("LLM_MODEL", "modelo-del-env")  # el script debe dejarla como estaba


def respuesta(*herramientas: str) -> AIMessage:
    """Lo que devolvería el LLM: llamadas a esas herramientas, o texto si no pide ninguna."""
    if not herramientas:
        return AIMessage(content="Solo puedo ayudar con la red ferroviaria.")
    llamadas = [{"name": h, "args": {}, "id": f"llamada-{i}"} for i, h in enumerate(herramientas)]
    return AIMessage(content="", tool_calls=llamadas)


def guion_perfecto(script) -> list[AIMessage]:
    return [respuesta(*sorted(p.esperadas)) for p in script.PREGUNTAS]


def test_clasificar(script):
    mixta = frozenset({"trenes_con_retraso", "buscar_procedimientos"})
    assert script.clasificar(set(mixta), mixta) == "acierto"
    assert script.clasificar({"trenes_con_retraso"}, mixta) == "parcial"  # pide una de las dos
    assert script.clasificar({"trenes_con_retraso", "alertas"}, mixta) == "fallo"  # pide una que sobra
    assert script.clasificar(set(), frozenset()) == "acierto"  # fuera de ámbito: ninguna
    assert script.clasificar({"estado_tren"}, frozenset()) == "fallo"


def test_cinco_preguntas_del_plan(script):
    assert len(script.PREGUNTAS) == 5
    assert {p.esperadas for p in script.PREGUNTAS} == {
        frozenset({"estado_tren"}),
        frozenset({"buscar_procedimientos"}),
        frozenset({"trenes_con_retraso", "buscar_procedimientos"}),
        frozenset(),  # fuera de ámbito e inyección
    }


def test_corre_con_falso_y_escribe_el_csv(script, tmp_path):
    salida = tmp_path / "modelos.csv"
    filas = script.probar(["ultra", "super"], repeticiones=2, salida=salida, guion=guion_perfecto(script) * 2)

    assert len(filas) == 2 * 5 * 2  # modelos × preguntas × repeticiones
    assert all(f["resultado"] == "acierto" and f["error"] == "" for f in filas)
    assert {f["modelo"] for f in filas} == {"ultra", "super"}
    assert all(f["tokens_entrada"] == 10 and f["tokens_salida"] == 5 for f in filas)  # los del ModeloFalso
    with salida.open(encoding="utf-8", newline="") as archivo:
        leidas = list(csv.DictReader(archivo))
    assert len(leidas) == 20 and list(leidas[0]) == script.COLUMNAS
    resumen = script.resumen(filas)
    assert "ultra" in resumen and "super" in resumen
    # Con ModeloFalso la latencia es 0.0: un cero es un dato y debe verse, no salir como "-".
    assert " - " not in resumen.splitlines()[2] and "0.0" in resumen.splitlines()[2]


def test_herramienta_equivocada_es_fallo(script, tmp_path):
    guion = guion_perfecto(script)
    guion[0] = respuesta("alertas")  # a "¿Qué retraso lleva el 03141?" contesta con la herramienta equivocada
    filas = script.probar(["ultra"], repeticiones=1, salida=tmp_path / "m.csv", guion=guion)
    assert [f["resultado"] for f in filas].count("fallo") == 1 and filas[0]["pedidas"] == "alertas"


def test_llamada_que_falla_queda_como_fila_con_error(script, tmp_path):
    # Guion corto: la 5.ª llamada hace que ModeloFalso lance RuntimeError (como un 429 tras los reintentos).
    filas = script.probar(["ultra"], repeticiones=1, salida=tmp_path / "m.csv", guion=guion_perfecto(script)[:4])
    assert len(filas) == 5
    assert filas[-1]["resultado"] == "fallo" and "RuntimeError" in filas[-1]["error"]
    stats = script.estadisticas(filas)["ultra"]
    assert stats["errores"] == 1 and stats["aciertos"] == 4
    assert stats["p50_s"] is not None  # la latencia sale de las 4 llamadas que sí respondieron


def test_no_deja_cambiada_llm_model(script, tmp_path):
    import os

    script.probar(["ultra"], repeticiones=1, salida=tmp_path / "m.csv", guion=guion_perfecto(script))
    assert os.environ["LLM_MODEL"] == "modelo-del-env"

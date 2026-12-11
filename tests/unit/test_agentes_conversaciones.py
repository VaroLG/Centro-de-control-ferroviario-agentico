"""Tests de las conversaciones persistentes (docs/plan_agentes.md, Tarea 7; diseño A10).

Sin red: el LLM es `ModeloFalso` y cada turno es un saludo (`entiende("ayuda")` → una sola llamada al LLM y
mensaje fijo), porque aquí importa lo que se GUARDA, no cómo se responde. El checkpointer es el SqliteSaver real
sobre un fichero temporal: es justo lo que se prueba (que sobreviva a cerrar y reabrir la base).
"""

import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

pytest.importorskip("langgraph")  # sin el extra `agentes` estos tests se saltan

# pytest pone tests/unit en sys.path (no hay __init__.py): los ayudantes del guion se reutilizan por su nombre.
from agentes_falsos import T0, BuscadorFalso, base_de_ejemplo, cliente_contra  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402
from langgraph.checkpoint.base import empty_checkpoint  # noqa: E402
from test_agentes_grafo import GLOSARIO, entiende, vio  # noqa: E402

from ccf.agentes.conversaciones import abrir_checkpointer, limpiar_inactivas, turnos_guardados  # noqa: E402
from ccf.agentes.grafo import construir_grafo  # noqa: E402
from ccf.agentes.guardrails import MENSAJES  # noqa: E402
from ccf.agentes.herramientas import Herramientas  # noqa: E402
from ccf.agentes.llm import ModeloFalso  # noqa: E402
from ccf.agentes.modelos import RespuestaAgente  # noqa: E402


@pytest.fixture(autouse=True)
def _proveedor_falso(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "falso")


@pytest.fixture
def herramientas():
    with cliente_contra(base_de_ejemplo()) as cliente:
        yield Herramientas(cliente, BuscadorFalso(), ahora=lambda: T0, glosario=GLOSARIO)


def _config(conversacion: str) -> dict:
    return {"configurable": {"thread_id": conversacion, "checkpoint_ns": ""}}


def _saludos(herramientas, checkpointer, preguntas: list[str], conversacion: str = "c1") -> ModeloFalso:
    """Una conversación de saludos: cada pregunta es un turno con una sola llamada al LLM."""
    llm = ModeloFalso(guion=[entiende("ayuda", pregunta=p) for p in preguntas])
    grafo = construir_grafo(llm, herramientas, checkpointer, GLOSARIO, lambda: T0)
    for p in preguntas:
        grafo.invoke({"pregunta": p}, config=_config(conversacion))
    return llm


def _checkpoint_a_mano(checkpointer, conversacion: str, cuando, mensajes=()) -> None:
    """Escribe un checkpoint con la fecha que queramos: el grafo siempre pone la hora real del reloj."""
    checkpoint = empty_checkpoint()
    checkpoint["ts"] = cuando.isoformat()
    checkpoint["channel_values"] = {"mensajes": list(mensajes)}
    checkpointer.put(_config(conversacion), checkpoint, {}, {})


def test_sobrevive_a_reiniciar(tmp_path, herramientas):
    ruta = str(tmp_path / "sin_crear" / "conversaciones.db")  # la carpeta no existe: abrir_checkpointer la crea
    checkpointer = abrir_checkpointer(ruta)
    _saludos(herramientas, checkpointer, ["Hola"])
    checkpointer.conn.close()  # el "reinicio": se cierra la base y se abre otra vez desde el fichero

    checkpointer = abrir_checkpointer(ruta)
    turnos = turnos_guardados(checkpointer, "c1")
    assert [t.pregunta for t in turnos] == ["Hola"]
    assert isinstance(turnos[0].respuesta, RespuestaAgente)  # vuelve como modelo, no como dict suelto
    assert turnos[0].respuesta.respuesta == MENSAJES["ayuda"] and turnos[0].respuesta.conversacion_id == "c1"
    llm = _saludos(herramientas, checkpointer, ["Gracias"])  # grafo nuevo, misma conversación
    assert "Hola" in vio(llm, 1)  # `entender` ve el turno de antes del reinicio
    checkpointer.conn.close()


def test_al_llm_llegan_tres_turnos(tmp_path, herramientas):
    preguntas = [f"Pregunta número {i}" for i in range(1, 7)]  # 5 turnos previos + el actual
    llm = _saludos(herramientas, abrir_checkpointer(str(tmp_path / "c.db")), preguntas)
    ultima = vio(llm, 6)
    assert all(p in ultima for p in preguntas[2:])  # los 3 turnos anteriores (3, 4, 5) y la pregunta actual
    assert preguntas[0] not in ultima and preguntas[1] not in ultima


def test_limpieza_solo_inactivas(tmp_path):
    checkpointer = abrir_checkpointer(str(tmp_path / "c.db"))
    _checkpoint_a_mano(checkpointer, "vieja", T0 - timedelta(days=8))
    _checkpoint_a_mano(checkpointer, "reciente", T0 - timedelta(hours=1))
    _checkpoint_a_mano(checkpointer, "activa", T0 - timedelta(days=8))  # empezó hace 8 días...
    _checkpoint_a_mano(checkpointer, "activa", T0)  # ...pero se ha usado ahora: cuenta su ÚLTIMO checkpoint
    assert limpiar_inactivas(checkpointer, 7, T0) == 1
    assert checkpointer.get_tuple(_config("vieja")) is None
    assert checkpointer.get_tuple(_config("reciente")) is not None
    assert checkpointer.get_tuple(_config("activa")) is not None


def test_turnos_guardados_none_si_no_existe(tmp_path):
    assert turnos_guardados(abrir_checkpointer(str(tmp_path / "c.db")), "no-existe") is None


def test_pregunta_sin_respuesta_se_omite(tmp_path):
    # Un corte a mitad de consulta deja la pregunta guardada sin su AIMessage final: no es un turno completo.
    respuesta = RespuestaAgente(conversacion_id="c1", respuesta="Hola", proveedor="falso", modelo="m", latencia_ms=1)
    checkpointer = abrir_checkpointer(str(tmp_path / "c.db"))
    mensajes = [HumanMessage("Hola"), AIMessage("Hola", additional_kwargs={"respuesta": respuesta.model_dump(mode="json")}),
                HumanMessage("¿Sigues ahí?")]
    _checkpoint_a_mano(checkpointer, "c1", T0, mensajes)
    assert [t.pregunta for t in turnos_guardados(checkpointer, "c1")] == ["Hola"]


def test_conversaciones_db_ignorada():
    # Se comprueba lo que hace git (hoy la cubre `data/*.db`), no que exista una línea concreta en .gitignore.
    raiz = Path(__file__).resolve().parents[2]
    assert subprocess.run(["git", "check-ignore", "-q", "data/conversaciones.db"], cwd=raiz).returncode == 0


def test_los_tipos_propios_se_recuperan_tal_cual_y_con_lista_explicita(herramientas, tmp_path):
    """T9 (2026-12-11): LangGraph avisaba "Deserializing unregistered type ccf.agentes.modelos.Comprension… will be
    blocked in a future version". Se registran los tipos propios en el serializador; con lista explícita, un tipo
    que faltara se bloquearía y la conversación volvería a medias: por eso se guarda y se relee un turno COMPLETO
    (datos y documentos) y se comprueba que cada objeto vuelve con su clase."""
    from test_agentes_grafo import BUSCA, TREN, pide

    from ccf.agentes.conversaciones import TIPOS_GUARDADOS
    from ccf.agentes.modelos import Comprension, ResultadoHerramienta

    assert TIPOS_GUARDADOS  # lista explícita, no "todo vale con aviso"
    ruta = str(tmp_path / "conversaciones.db")
    texto = "El 622 lleva 3 min de retraso [D1]. Tienes derecho a una indemnización [F1]."
    guion = [entiende("mixta"), pide(TREN), pide(BUSCA), AIMessage(content=texto)]
    checkpointer = abrir_checkpointer(ruta)
    grafo = construir_grafo(ModeloFalso(guion=guion), herramientas, checkpointer, GLOSARIO, lambda: T0)
    grafo.invoke({"pregunta": "¿Cómo va el 622 y qué me devuelven?"}, config=_config("t9"))
    checkpointer.conn.close()

    releido = abrir_checkpointer(ruta)  # como al reiniciar la API
    estado = releido.get_tuple(_config("t9")).checkpoint["channel_values"]
    releido.conn.close()
    assert isinstance(estado["comprension"], Comprension)
    assert all(isinstance(r, ResultadoHerramienta) for r in estado["resultados"])
    assert isinstance(estado["respuesta"], RespuestaAgente)
    assert estado["respuesta"].citas[0].marca == "F1"
    # Los fragmentos vuelven como diccionario (model_construct de LangGraph, ya era así): basta con que estén enteros.
    assert [f["fragmento"]["doc"] for r in estado["resultados"] for f in r.fragmentos] == ["rcf"]

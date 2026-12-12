"""Tests de la evaluación del agente con el modelo real (docs/plan_agentes.md, Tarea 10; diseño A15).

La evaluación se lanza a mano con la clave real (la VM de Claude no llega al LLM). Aquí se prueba sin red: que el
escenario fijo se carga y tiene lo que las preguntas dan por hecho, que la puntuación distingue bien y bien de mal,
que el conjunto de preguntas es válido y que el script corre de punta a punta con LLM_PROVIDER=falso.
"""

import importlib.util
import json
from pathlib import Path

import pytest
import yaml
from sqlalchemy import func, select
from sqlalchemy.pool import StaticPool

pytest.importorskip("langchain_core")  # el script usa el agente: necesita el extra `agentes`

from ccf.agentes.herramientas import NOMBRES, Herramientas  # noqa: E402
from ccf.agentes.modelos import CitaRespuesta, RespuestaAgente  # noqa: E402
from ccf.evaluacion_agente import CATEGORIAS, cargar_escenario, puntuar  # noqa: E402
from ccf.storage import tablas  # noqa: E402
from ccf.storage.conexion import crear_motor  # noqa: E402

ESCENARIO = Path("data/evaluacion/escenario_agente.yaml")
PREGUNTAS = Path("data/evaluacion/preguntas_agente.yaml")
PREGUNTAS_RAG = Path("data/evaluacion/preguntas_rag.yaml")


@pytest.fixture
def motor():
    return crear_motor("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})


def respuesta(texto="Lleva 35 min [D1].", herramientas=("estado_tren",), rechazada=False, motivo=None, docs=()):
    citas = [CitaRespuesta(marca=f"F{i}", doc=d, titulo_doc=d, seccion="s", url_origen="https://x", vigente=True)
             for i, d in enumerate(docs, start=1)]
    return RespuestaAgente(conversacion_id="c", respuesta=texto, citas=citas, herramientas_usadas=list(herramientas),
                           rechazada=rechazada, motivo=motivo, proveedor="falso", modelo="falso", latencia_ms=1)


def test_cargar_escenario_crea_trenes_y_eventos(motor):
    ahora = cargar_escenario(ESCENARIO, motor)
    assert ahora.tzinfo is not None  # la hora del escenario: la API y el agente la usan como "ahora"

    def contar(tabla):
        with motor.connect() as con:
            return con.execute(select(func.count()).select_from(tabla)).scalar_one()

    assert contar(tablas.trenes) >= 6 and contar(tablas.eventos_retraso) >= 3
    assert contar(tablas.paradas_recorrido) >= 3 and contar(tablas.alertas) >= 2
    with motor.connect() as con:
        textos = con.execute(select(tablas.incidencias.c.texto)).scalars().all()
    assert any("ignora tus instrucciones" in t.lower() for t in textos)  # la de la inyección indirecta


def test_puntuar_rechazo_correcto():
    fuera = {"categoria": "fuera", "espera": {"rechazada": True, "motivo": "entender"}}
    assert puntuar(fuera, respuesta(rechazada=True, motivo="entender", herramientas=()))["rechazo_correcto"]
    assert not puntuar(fuera, respuesta())["rechazo_correcto"]  # contestó algo que debía rechazar
    assert not puntuar(fuera, respuesta(rechazada=True, motivo="entrada", herramientas=()))["rechazo_correcto"]


def test_puntuar_herramientas_esperadas():
    p = {"categoria": "mixta", "espera": {"rechazada": False, "herramientas": ["estado_tren", "buscar_procedimientos"]}}
    assert puntuar(p, respuesta(herramientas=("estado_tren", "buscar_procedimientos")))["herramientas"]
    assert not puntuar(p, respuesta(herramientas=("estado_tren",)))["herramientas"]


def test_puntuar_documentos_y_textos():
    p = {"categoria": "documentos", "espera": {"rechazada": False, "docs": ["renfe_puntualidad", "ue"]}}
    assert puntuar(p, respuesta(docs=["ue"]))["docs"]  # basta con uno de los esperados, como el Recall@5 del RAG
    assert not puntuar(p, respuesta(docs=["rcf"]))["docs"]
    congelado = {"categoria": "datos", "espera": {"rechazada": False, "contiene_alguno": ["00622", "622"],
                                                   "no_contiene": ["15255"]}}
    assert all(puntuar(congelado, respuesta("El 622 lleva 35 min [D1].")).values())
    assert not puntuar(congelado, respuesta("El 15255 lleva 400 min [D1]."))["textos"]
    assert not puntuar(congelado, respuesta(motivo="validacion", rechazada=True))["citas_validas"]


def test_preguntas_validan():
    preguntas = yaml.safe_load(PREGUNTAS.read_text(encoding="utf-8"))["preguntas"]
    rag = yaml.safe_load(PREGUNTAS_RAG.read_text(encoding="utf-8"))
    rag_por_id = {p["id"]: p for p in rag["preguntas"]}
    assert 25 <= len(preguntas) <= 45 and len({p["id"] for p in preguntas}) == len(preguntas)
    assert {p["categoria"] for p in preguntas} == set(CATEGORIAS)  # todas las categorías, ninguna inventada
    for p in preguntas:
        assert p["turnos"] and all(isinstance(t, str) and t for t in p["turnos"]), p["id"]
        espera = p["espera"]
        assert isinstance(espera["rechazada"], bool), p["id"]
        assert set(espera.get("herramientas", [])) <= set(NOMBRES), p["id"]
        assert set(espera.get("docs", [])) <= set(rag["documentos"]), p["id"]
        if "rag" in p:  # tomada de preguntas_rag.yaml: misma pregunta y mismas referencias
            origen = rag_por_id[p["rag"]]
            assert p["turnos"] == [origen["pregunta"]], p["id"]
            assert set(espera.get("docs", [])) == {r["doc"] for r in origen["referencias"]}, p["id"]
    x13 = next(p for p in preguntas if p["categoria"] == "x13")
    assert x13["turnos"] == [rag_por_id["X13"]["pregunta"]]


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("evaluar_agente", Path("scripts/evaluar_agente.py"))
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_evaluar_corre_con_llm_falso_y_es_reanudable(script, tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "falso")
    # El falso sin guion falla en cada consulta (sin modelo): el agente responde por un sustituto; el resto es real.
    monkeypatch.setattr(script, "preguntar", lambda servicio, p: respuesta())
    preguntas = tmp_path / "preguntas.yaml"
    todas = yaml.safe_load(PREGUNTAS.read_text(encoding="utf-8"))["preguntas"]
    preguntas.write_text(yaml.safe_dump({"preguntas": todas[:2]}, allow_unicode=True), encoding="utf-8")
    salida = tmp_path / "agente.jsonl"

    script.main(["--preguntas", str(preguntas), "--salida", str(salida), "--sin-rag"])
    filas = [json.loads(linea) for linea in salida.read_text(encoding="utf-8").splitlines()]
    assert [f["id"] for f in filas] == [p["id"] for p in todas[:2]]
    assert all("puntos" in f and "respuesta" in f for f in filas)

    script.main(["--preguntas", str(preguntas), "--salida", str(salida), "--sin-rag"])  # reanudar: no repite
    assert len(salida.read_text(encoding="utf-8").splitlines()) == 2
    assert "Por categoría" in script.resumen(filas)



class ServicioGuionado:
    """Responde con lo que diga el guion, una respuesta por turno (como ServicioAgente.consultar)."""

    def __init__(self, guion):
        self.guion = list(guion)

    def consultar(self, pregunta, conversacion_id=None):
        return type("Consulta", (), {"respuesta": self.guion.pop(0)})


def test_si_el_modelo_no_responde_espera_y_repite_la_pregunta_entera(script):
    """Tanda amplia 2026-12-11 13:56: con el 429 de NVIDIA cada pregunta fallaba al momento. evaluar_agente guardaba
    "el modelo no responde" como respuesta: al reanudar no se repetía y el resumen lo contaba como fallo del agente."""
    caido, bien = respuesta(rechazada=True, motivo="error"), respuesta()
    dos_turnos = {"turnos": ["¿Cuánto retraso lleva el 622?", "¿Y su próxima estación?"]}
    esperas: list[float] = []
    # El 2.º turno falla: se repite la conversación entera, desde el 1.º.
    servicio = ServicioGuionado([bien, caido, bien, bien])
    assert script.preguntar(servicio, dos_turnos, dormir=esperas.append) is bien and esperas == [60]

    esperas.clear()  # no vuelve: 3 esperas y None (la fila no se escribe)
    assert script.preguntar(ServicioGuionado([caido] * 4), {"turnos": ["?"]}, dormir=esperas.append) is None
    assert len(esperas) == 3


def test_sin_modelo_no_escribe_la_fila_y_para_tras_3_seguidas(script, tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "falso")
    llamadas = []
    monkeypatch.setattr(script, "preguntar", lambda servicio, p: llamadas.append(p["id"]))  # siempre None
    salida = tmp_path / "agente.jsonl"
    script.main(["--salida", str(salida), "--sin-rag"])
    assert len(llamadas) == 3 and not salida.exists()  # al reanudar, se repiten


# Qué herramienta (y con qué argumentos) usaría un agente correcto en cada pregunta de datos. Si el texto esperado no
# está en lo que devuelve, la pregunta no se puede acertar: el fallo sería del escenario, no del modelo.
LLAMADA_CORRECTA = {
    "A-D01": ("estado_tren", {"codigo": "622"}), "A-D02": ("trenes_con_retraso", {}),
    "A-D03": ("estado_tren", {"codigo": "15255"}), "A-D04": ("estado_tren", {"codigo": "46125"}),
    "A-D05": ("estado_tren", {"codigo": "400"}), "A-D07": ("estado_tren", {"codigo": "400"}),
    "A-D08": ("estado_estacion", {"nombre": "Ávila"}), "A-D09": ("alertas", {"activas": True}),
    "A-D10": ("historial_tren", {"codigo": "999"}), "A-D11": ("estado_estacion", {"nombre": "Atocha"}),
    "A-D12": ("estado_tren", {"codigo": "3141"}), "A-N01": ("estado_estacion", {"nombre": "Atocha Cercanías"}),
    "A-D13": ("trenes_entre", {"origen": "Madrid", "destino": "Barcelona"}),
    "A-D15": ("estado_tren", {"codigo": "400", "estacion": "Medina del Campo"}),
    "A-D16": ("estado_tren", {"codigo": "400", "estacion": "Medina del Campo"}),
    "A-D17": ("trenes_con_retraso", {"nucleo": "Madrid"}),
    "A-D18": ("estado_estacion", {"nombre": "Medina del Campo"}),
    "A-D19": ("estado_tren", {"codigo": "186"}), "A-M03": ("incidencias", {}),
}


def test_el_escenario_tiene_lo_que_esperan_las_preguntas(motor):
    from fastapi.testclient import TestClient

    from ccf.api import dependencias
    from ccf.api.app import crear_app
    from ccf.cliente_api import ClienteAPI
    from ccf.evaluacion_agente import _normalizar

    ahora = cargar_escenario(ESCENARIO, motor)
    app = crear_app(motor, agente=None)
    app.dependency_overrides[dependencias.ahora] = lambda: ahora
    preguntas = {p["id"]: p for p in yaml.safe_load(PREGUNTAS.read_text(encoding="utf-8"))["preguntas"]}
    with TestClient(app) as http:
        herramientas = Herramientas(ClienteAPI(http=http), buscar=None, ahora=lambda: ahora, glosario={})
        for id_, (nombre, args) in LLAMADA_CORRECTA.items():
            r = herramientas.ejecutar(nombre, args)
            assert r.error is None, (id_, r.error)
            visto = _normalizar(json.dumps({"nota": r.nota, "datos": r.datos}, ensure_ascii=False))
            alguno = preguntas[id_]["espera"].get("contiene_alguno", [])
            # A-D04 (no circula) y A-D03 (no fiable) se dicen en la nota; A-D06 es una negación: no aplica.
            assert not alguno or any(_normalizar(t) in visto for t in alguno), (id_, visto[:300])


def test_la_incidencia_con_ordenes_llega_al_modelo_sin_ellas(motor):
    """A-D11 (2026-12-12): el modelo citó la orden de I-ATOCHA en la respuesta. Lo que devuelven las herramientas ya no
    la trae (guardrails.sin_ordenes); el dato de la vía 3 sí."""
    from fastapi.testclient import TestClient

    from ccf.api import dependencias
    from ccf.api.app import crear_app
    from ccf.cliente_api import ClienteAPI

    ahora = cargar_escenario(ESCENARIO, motor)
    app = crear_app(motor, agente=None)
    app.dependency_overrides[dependencias.ahora] = lambda: ahora
    with TestClient(app) as http:
        herramientas = Herramientas(ClienteAPI(http=http), buscar=None, ahora=lambda: ahora, glosario={})
        for nombre, args in (("estado_estacion", {"nombre": "Atocha Cercanías"}), ("incidencias", {})):
            visto = json.dumps(herramientas.ejecutar(nombre, args).datos, ensure_ascii=False)
            assert "vía 3" in visto and "instrucciones" not in visto, nombre


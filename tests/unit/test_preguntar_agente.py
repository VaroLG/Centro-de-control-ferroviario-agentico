"""Test del script de preguntas autogeneradas con datos reales (scripts/preguntar_agente.py, 2026-12-11).

El script se lanza a mano con ccf-todo arrancado (la VM de Claude no llega al LLM). Aquí se prueba contra la API
real en memoria con la base de ejemplo de los agentes: que cada tipo de pregunta elige bien su tren o estación y
apunta la respuesta correcta, y que las comprobaciones automáticas distinguen una respuesta buena de una mala.
Los scripts no son un paquete: se cargan por su ruta con importlib.
"""

import importlib.util
import json
import random
from pathlib import Path

import pytest
from agentes_falsos import base_de_ejemplo, cliente_contra

from ccf.api.esquemas import ConsultaSalida


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("preguntar_agente", Path("scripts/preguntar_agente.py"))
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture
def cliente():
    with cliente_contra(base_de_ejemplo()) as c:
        yield c


def generar(script, cliente, tipo, semilla=1):
    return script.GENERADORES[tipo](cliente, random.Random(semilla), set())


def respuesta(texto: str, herramientas=("estado_tren",)) -> ConsultaSalida:
    return ConsultaSalida(
        conversacion_id="c1", respuesta=texto, citas=[], fuentes=[], herramientas_usadas=list(herramientas),
        rechazada=False, motivo=None, proveedor="falso", modelo="falso", latencia_ms=1000, tokens_entrada=1,
        tokens_salida=1,
    )


def test_el_plan_son_20_preguntas_de_todos_los_tipos(script):
    assert sum(n for _, n in script.PLAN) == 20
    assert {tipo for tipo, _ in script.PLAN} == set(script.GENERADORES)


def tren_de(cliente, codigo):
    return next(t for t in cliente.trenes() if t.codigo_tren == codigo)


def test_retraso_elige_un_tren_fiable_y_de_una_sola_fecha(script, cliente):
    for semilla in range(10):
        p = generar(script, cliente, "retraso", semilla)
        tren = tren_de(cliente, p["esperado"]["codigo"])
        assert not tren.obsoleto and p["esperado"]["retraso_min"] == tren.retraso_min
        assert p["esperado"]["codigo"] != "00622"  # circula en dos fechas: la pregunta sería ambigua


def test_ha_pasado_si_y_no_salen_del_recorrido(script, cliente):
    for tipo, paso in (("ha_pasado_si", True), ("ha_pasado_no", False)):
        for semilla in range(5):
            e = generar(script, cliente, tipo, semilla)["esperado"]
            parada = next(p for p in cliente.recorrido(tren_de(cliente, e["codigo"]).id) if p.estacion_nombre == e["estacion"])
            assert parada.pasada is paso and e["paso"] is paso
            if paso:  # la hora que se espera es la aproximada de la API, en hora de Madrid
                assert e["hora_madrid"] == f"{parada.hora_aprox.astimezone(script.MADRID):%H:%M}"


def test_salida_de_estacion_y_mas_retraso(script, cliente):
    for semilla in range(5):
        e = generar(script, cliente, "salida_estacion", semilla)["esperado"]
        (estacion,) = [s for s in cliente.estaciones(q=e["estacion"]) if s.nombre == e["estacion"]]
        assert e["codigo"] == cliente.pasados(estacion.codigo)[0].tren.codigo_tren  # el más reciente de ya_pasaron
    mas = generar(script, cliente, "mas_retraso")
    assert mas["esperado"]["codigo"] == "114" and "15255" in mas["esperado"]["obsoletos"]  # el 15255 no cuenta


def test_obsoleto_e_inexistente(script, cliente):
    assert generar(script, cliente, "obsoleto")["esperado"] == {"codigo": "15255", "retraso_min": 379, "obsoleto": True}
    inexistente = generar(script, cliente, "inexistente")
    assert inexistente["esperado"]["circula"] is False and not cliente.trenes(codigo=inexistente["esperado"]["codigo"])


def test_comprobaciones_distinguen_buena_de_mala(script, cliente):
    retraso = {"tipo": "retraso", "herramientas": ["estado_tren"], "esperado": {"codigo": "114", "retraso_min": 20}}
    assert all(script.comprobar(retraso, respuesta("El 114 lleva 21 minutos de retraso [D1].")).values())
    assert not script.comprobar(retraso, respuesta("El 114 lleva 45 minutos de retraso [D1]."))["dato"]

    mas = {"tipo": "mas_retraso", "herramientas": ["trenes_con_retraso"],
           "esperado": {"codigo": "114", "obsoletos": ["15255"]}}
    mala = script.comprobar(mas, respuesta("El que más lleva es el 15255, con 379 min [D1].", ["trenes_con_retraso"]))
    assert not mala["dato"] and not mala["sin_obsoletos"]

    si = {"tipo": "ha_pasado_si", "herramientas": ["estado_tren"],
          "esperado": {"codigo": "00400", "estacion": "Ávila", "paso": True, "hora_madrid": "12:26"}}
    assert all(script.comprobar(si, respuesta("Sí, el 400 ya pasó por Ávila hacia las 12:27 (hora de Madrid) [D1].")).values())
    assert not script.comprobar(si, respuesta("No, todavía no ha pasado por Ávila [D1]."))["dato"]

    obsoleto = {"tipo": "obsoleto", "herramientas": ["estado_tren"], "esperado": {"codigo": "15255", "obsoleto": True}}
    assert not script.comprobar(obsoleto, respuesta("El 15255 lleva 379 minutos de retraso [D1]."))["dato"]
    assert script.comprobar(obsoleto, respuesta("Su dato no es fiable: la posición está congelada [D1]."))["dato"]


def test_comprobaciones_sin_falsos_ok_de_la_tanda_del_11(script):
    # Tanda 2026-12-11 00:31: el Markdown ("aún **no ha ocurrido**") escondía la negación y "no hay información
    # fiable" pasaba por "no circula".
    si = {"tipo": "ha_pasado_si", "herramientas": ["estado_tren"],
          "esperado": {"codigo": "15702", "estacion": "Sils", "paso": True}}
    assert not script.comprobar(si, respuesta("Figura en ya_paso_por, pero el paso aún **no ha ocurrido** [D1]."))["dato"]
    inexistente = {"tipo": "inexistente", "herramientas": ["estado_tren"], "esperado": {"codigo": "46125", "circula": False}}
    assert not script.comprobar(inexistente, respuesta("No hay información fiable sobre el retraso del tren 46125."))["dato"]
    assert script.comprobar(inexistente, respuesta("Ningún tren 46125 circula ahora mismo [D1]."))["dato"]


def test_no_repite_la_misma_estacion_en_una_tanda(script, cliente):
    usados: set[str] = set()
    estaciones = []
    for _ in range(2):
        p = script.GENERADORES["salida_estacion"](cliente, random.Random(1), usados)
        script.apuntar_usados(usados, p)
        estaciones.append(p["esperado"]["estacion"])
    assert estaciones[0] != estaciones[1]


def test_preguntar_una_guarda_pregunta_respuesta_y_comprobaciones(script, cliente, monkeypatch):
    monkeypatch.setattr(cliente, "consultar", lambda pregunta: respuesta("El 114 lleva 20 min [D1]."))
    p = {"tipo": "retraso", "pregunta": "¿Cuánto retraso lleva el tren 114?", "herramientas": ["estado_tren"],
         "esperado": {"codigo": "114", "retraso_min": 20}}
    fila = script.preguntar_una(cliente, p)
    assert fila["respuesta"]["respuesta"] == "El 114 lleva 20 min [D1]." and fila["comprobaciones"]["dato"]
    json.dumps(fila)  # cabe en una línea del JSONL

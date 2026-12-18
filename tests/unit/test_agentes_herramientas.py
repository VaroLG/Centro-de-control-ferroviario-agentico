"""Tests de las herramientas del agente (docs/plan_agentes.md, Tarea 4; diseño A4, A5).

Las herramientas leen la API REAL en memoria (TestClient) a través de `ClienteAPI`, con la base de ejemplo de
agentes_falsos.py. El RAG se sustituye por `BuscadorFalso`: aquí se prueba lo que la herramienta le pasa a
buscar() y cómo traduce su resultado, no la búsqueda en sí (eso ya lo prueban los tests del RAG).
"""

import re
from pathlib import Path

import pytest

pytest.importorskip("langchain_core")  # sin el extra `agentes` estos tests se saltan

# pytest pone tests/unit en sys.path (no hay __init__.py), así que el módulo se importa por su nombre.
from agentes_falsos import (  # noqa: E402
    AVILA,
    T0,
    TEXTO_LARGO,
    TREN_QUE_YA_LLEGO,
    BuscadorFalso,
    base_de_ejemplo,
    cliente_contra,
    cliente_sin_api,
)

from ccf.agentes.herramientas import MAX_ELEMENTOS, NOMBRES, Herramientas  # noqa: E402

GLOSARIO = {"LTV": "limitación temporal de velocidad"}
# `hora_del_dato` y no `hora`: es la del último dato del tren, no la de paso por una estación (el modelo las confundía).
CAMPOS_TREN = {
    "codigo_tren", "producto", "operador", "origen", "destino", "retraso_min", "proxima_estacion", "hora_del_dato", "fuente",
}


@pytest.fixture
def buscador():
    return BuscadorFalso()


@pytest.fixture
def herr(buscador):
    motor = base_de_ejemplo()
    with cliente_contra(motor) as cliente:
        yield Herramientas(cliente, buscador, lambda: T0, glosario=GLOSARIO)
    motor.dispose()


@pytest.fixture
def herr_sin_api(buscador):
    return Herramientas(cliente_sin_api(), buscador, lambda: T0, glosario=GLOSARIO)


# -------------------------------------------------------------------------------------
# Catálogo (A5): nombres y argumentos exactos, que es lo que ve el LLM con bind_tools
# -------------------------------------------------------------------------------------


def test_definiciones_con_nombres_y_argumentos_de_a5(herr):
    esperado = {
        "estado_tren": {"codigo", "estacion"},
        "trenes_con_retraso": {"segmento", "nucleo", "minimo"},
        "estado_estacion": {"nombre", "codigo"},
        "alertas": {"activas", "segmento", "nucleo", "tipo", "severidad_min", "desde", "hasta"},
        "incidencias": {"segmento", "nucleo"},
        "historial_tren": {"codigo", "desde"},
        "buscar_procedimientos": {"pregunta", "operador", "solo_vigentes"},
        "trenes_entre": {"origen", "destino"},  # T4 (2026-12-11)
    }
    definiciones = herr.definiciones()
    assert set(NOMBRES) == set(esperado) and len(NOMBRES) == 8
    assert {t.name: set(t.args) for t in definiciones} == esperado
    assert all(t.description for t in definiciones)  # el LLM elige la herramienta por su descripción


# -------------------------------------------------------------------------------------
# Una prueba por herramienta
# -------------------------------------------------------------------------------------


def test_resultado_compacto(herr):  # 15 trenes con retraso ≥ 5
    r = herr.ejecutar("trenes_con_retraso", {"minimo": 5})
    assert r.error is None
    assert len(r.datos) == MAX_ELEMENTOS == 10 and r.total == 15
    assert r.datos[0]["retraso_min"] >= r.datos[-1]["retraso_min"]
    assert set(r.datos[0]) <= CAMPOS_TREN
    # fuente/hora del resultado = las del dato más reciente (el de 20 min, ingerido un minuto después).
    assert r.datos[0]["retraso_min"] == 20 and r.fuente == "trenalia" and r.hora > T0


def test_trenes_con_retraso_minimo_por_defecto_y_sin_retraso_desconocido(herr):
    r = herr.ejecutar("trenes_con_retraso", {})
    assert r.total == 15  # mínimo por defecto 5: fuera el de 2 min, los de 0/3 min y el de retraso None


def test_trenes_con_retraso_avisa_de_que_van_ordenados(herr):
    # 2026-12-10: con solo "(y 434 más)" el modelo dudó de que el primero fuera el máximo ("podría haber otros").
    r = herr.ejecutar("trenes_con_retraso", {})  # 15 con ≥ 5 min: se muestran 10
    assert "mayor a menor" in r.nota and "el primero es el que más retraso lleva de toda la red" in r.nota
    assert "los 5 que no se muestran llevan menos" in r.nota
    pocos = herr.ejecutar("trenes_con_retraso", {"minimo": 19})  # 2 trenes: no falta ninguno
    assert pocos.total == 2 and "no se muestran" not in pocos.nota


def test_la_nota_de_trenes_con_retraso_describe_el_filtro(herr):
    # Con la lista filtrada decía "el que más retraso lleva de toda la red": falso (auditoría del 2026-12-11).
    cercanias = herr.ejecutar("trenes_con_retraso", {"segmento": "cercanias", "minimo": 0}).nota
    assert "de los trenes de Cercanías" in cercanias and "toda la red" not in cercanias
    nucleo = herr.ejecutar("trenes_con_retraso", {"nucleo": "Madrid", "minimo": 0}).nota
    assert "de los trenes del núcleo Madrid" in nucleo
    assert "de toda la red" in herr.ejecutar("trenes_con_retraso", {}).nota


def test_nucleo_por_su_nombre_y_error_con_la_lista_si_no_existe(herr):
    """Tanda amplia 2026-12-11: la descripción pedía el número ('10' = Madrid) pero se guardan nombres; para Bilbao el
    modelo mandó "20" (que es Asturias), salieron 0 trenes y contestó "no hay retrasos" con 22 circulando."""
    r = herr.ejecutar("trenes_con_retraso", {"nucleo": "20"})
    assert r.datos == [] and "Bilbao" in r.error and "Asturias" in r.error  # un número no vale: la lista de nombres
    assert herr.ejecutar("trenes_con_retraso", {"nucleo": "murcia"}).error is None  # una parte de "Murcia/Alicante"
    # Las incidencias de Renfe usan otra forma ("sevilla", "sansebastian"): la herramienta traduce.
    assert [i["titulo"] for i in herr.ejecutar("incidencias", {"nucleo": "Sevilla"}).datos] == ["Avería en Sevilla"]
    assert herr.ejecutar("alertas", {"nucleo": "Narnia"}).error is not None


def test_trenes_con_retraso_dice_cuantos_circulan(herr):
    # "¿Cómo van los Cercanías de X?": sin el total, "ninguno con retraso" no dice si circula alguno.
    r = herr.ejecutar("trenes_con_retraso", {"segmento": "cercanias", "minimo": 5})
    assert "Circulan ahora 2 trenes de Cercanías" in r.nota  # 15255 (obsoleto) y 20113


def test_trenes_con_retraso_con_minimo_0_distingue_los_que_van_en_hora(herr):
    # 2026-12-13 (chat, Cercanías de Madrid): con minimo=0 la nota decía "68 con al menos 0 min de retraso" y el
    # modelo contestó "68 registran algún retraso", contando los que van en hora.
    r = herr.ejecutar("trenes_con_retraso", {"segmento": "ld", "minimo": 0})
    con_retraso = herr.ejecutar("trenes_con_retraso", {"segmento": "ld", "minimo": 1}).total
    assert 0 < con_retraso < r.total
    assert f"de ellos, {con_retraso} con retraso y {r.total - con_retraso} en hora" in r.nota


def test_trenes_con_retraso_deja_fuera_los_de_dato_no_fiable(herr):
    # El 15255 (obsoleto: posición congelada, 379 min) salió como "el que más retraso lleva" (2026-12-10).
    r = herr.ejecutar("trenes_con_retraso", {})
    assert r.total == 15 and r.datos[0]["retraso_min"] == 20
    assert "15255" not in {d["codigo_tren"] for d in r.datos}
    assert "1 tren con dato no fiable" in r.nota


def test_estado_tren_con_varias_fechas_devuelve_todas(herr):
    r = herr.ejecutar("estado_tren", {"codigo": "622"})  # sin ceros: la API los rellena
    assert r.error is None and r.total == 2
    assert {d["fecha_salida"] for d in r.datos} == {"2026-12-08", "2026-12-09"}
    assert "observaciones" in r.datos[0]  # qué dice cada fuente


def test_estado_tren_dice_por_donde_ha_pasado_y_a_que_hora(herr):
    # 00400: Madrid 10:00 y Ávila 11:22 previstas, 4 min de retraso, próxima Medina → pasadas las dos primeras.
    (datos,) = herr.ejecutar("estado_tren", {"codigo": "400"}).datos
    assert datos["ya_paso_por_total"] == 2
    # Horas ya en hora de Madrid (+1 en invierno): el modelo las da tal cual, sin convertir (2026-12-11).
    assert [(p["estacion"], p["hora_paso"]) for p in datos["ya_paso_por"]] == [
        ("Madrid-Puerta de Atocha", "2026-12-09 11:04"), ("Ávila", "2026-12-09 12:26"),
    ]
    # "¿Dónde está?": entre su última estación y la próxima, no unas coordenadas (2026-12-11).
    assert (datos["ultima_estacion"], datos["proxima_estacion"]) == ("Ávila", "Medina del Campo")
    assert "lat" not in datos and "lon" not in datos
    assert datos["hora_del_dato"] == "2026-12-09 13:00"  # T0 = 12:00 UTC


def test_estado_tren_da_las_tres_proximas_paradas_y_el_destino(herr):
    """T3 (2026-12-11): "¿a qué hora llega el 605 a Pamplona?" no tenía respuesta: solo se daba la próxima parada.
    Por delante: Guadalajara, Calatayud, Zaragoza, Tudela y Pamplona → las 3 primeras + el destino, con la LLEGADA
    estimada (prevista + retraso actual, 3 min) en hora de Madrid."""
    r = herr.ejecutar("estado_tren", {"codigo": "605"})
    (datos,) = r.datos
    # Tanda amplia 2026-12-11: con una sola hora ("llegada_aprox") el modelo la tomaba por la del horario y sumaba el
    # retraso otra vez (transbordo con 9 min de margen en vez de 15). Ahora las dos, con nombre claro, y la nota.
    assert [(p["estacion"], p["llegada_prevista"], p["llegada_estimada"]) for p in datos["proximas_paradas"]] == [
        ("Guadalajara", "2026-12-09 09:30", "2026-12-09 09:33"), ("Calatayud", "2026-12-09 10:20", "2026-12-09 10:23"),
        ("Zaragoza-Delicias", "2026-12-09 11:00", "2026-12-09 11:03"),
        ("Pamplona/Iruña", "2026-12-09 12:40", "2026-12-09 12:43"),
    ]
    assert datos["proximas_paradas_total"] == 5  # Tudela no sale, pero se sabe que hay más
    assert "ya incluye" in r.nota and "no lo sumes" in r.nota


def test_estado_tren_por_una_parada_concreta(herr):
    """Con `estacion`, la parada pedida aunque no esté entre las mostradas: por nombre del catálogo (con alias) o
    por el nombre de la parada en el recorrido."""
    r = herr.ejecutar("estado_tren", {"codigo": "605", "estacion": "Tudela"})  # no está en el catálogo
    assert r.datos[0]["parada_pedida"] == {"estacion": "Tudela de Navarra", "ya_paso": False,
                                           "hora_prevista": "2026-12-09 11:50", "hora_estimada": "2026-12-09 11:53"}
    r = herr.ejecutar("estado_tren", {"codigo": "605", "estacion": "Madrid"})  # ya pasó: hora de paso (salida)
    assert r.datos[0]["parada_pedida"] == {"estacion": "Madrid-Puerta de Atocha", "ya_paso": True,
                                           "hora_prevista": "2026-12-09 09:00", "hora_estimada": "2026-12-09 09:03"}
    r = herr.ejecutar("estado_tren", {"codigo": "605", "estacion": "Sevilla"})
    assert r.datos[0]["parada_pedida"] is None and "no para en Sevilla" in r.nota


def test_estado_tren_por_parada_sin_recorrido_lo_dice(herr):
    r = herr.ejecutar("estado_tren", {"codigo": "622", "estacion": "Ávila"})  # sin recorrido (como Cercanías)
    assert [d["parada_pedida"] for d in r.datos] == [None, None] and "no tiene recorrido" in r.nota


def test_trenes_entre_dos_ciudades_cuenta_todas_sus_estaciones(herr):
    """T4 (2026-12-11): "¿qué trenes van de Madrid a Pamplona?" no tenía herramienta: el agente improvisaba con
    estado_estacion. Madrid = todas sus estaciones (el 00605 sale de Puerta de Atocha)."""
    r = herr.ejecutar("trenes_entre", {"origen": "Madrid", "destino": "Pamplona"})
    assert r.error is None and [d["codigo_tren"] for d in r.datos] == ["00605"]
    assert "circulan ahora" in r.nota and "siguen más allá" in r.nota  # no es el horario ni cuenta los de paso


def test_trenes_entre_da_la_salida_prevista_del_origen(herr):
    # "¿A qué hora sale el próximo tren de A a B?": la salida del horario está en el recorrido (solo LD).
    (d,) = herr.ejecutar("trenes_entre", {"origen": "Madrid", "destino": "Pamplona"}).datos
    assert d["salida_prevista"] == "2026-12-09 09:00"


def test_trenes_entre_una_estacion_concreta_solo_esa(herr):
    # "Puerta de Atocha" es un alias de 60000 (E3): de ahí sale el 00605; de Chamartín, ninguno a Pamplona.
    r = herr.ejecutar("trenes_entre", {"origen": "Puerta de Atocha", "destino": "Pamplona"})
    assert [d["codigo_tren"] for d in r.datos] == ["00605"]
    r = herr.ejecutar("trenes_entre", {"origen": "Chamartín", "destino": "Pamplona"})
    assert r.error is None and r.datos == [] and r.total == 0


def test_trenes_entre_incluye_los_que_ya_pasaron_por_el_origen(herr):
    """T4b (2026-12-18): "¿a qué hora salió el último tren de Zaragoza a Madrid?" no encontraba los AVE
    Barcelona → Madrid, que solo paran en Zaragoza. El 00402 sale de Ávila, pasa por Chamartín y acaba en Atocha."""
    r = herr.ejecutar("trenes_entre", {"origen": "Chamartín", "destino": "Puerta de Atocha"})
    (d,) = r.datos
    assert d["codigo_tren"] == "00402"
    assert d["salida_estimada"] == "2026-12-09 11:32"  # 10:32 prevista + 0 de retraso (UTC) -> hora de Madrid
    assert "salida_prevista" not in d  # la de su origen (Ávila, 09:00) se leería como la de Chamartín
    assert "el primero" in r.nota  # "¿cuál salió el último?"


def test_trenes_entre_el_que_sale_del_origen_trae_prevista_y_estimada(herr):
    # El 00605 empieza en Puerta de Atocha (Madrid) y ya salió: las dos horas, la del horario y la aproximada real.
    (d,) = herr.ejecutar("trenes_entre", {"origen": "Madrid", "destino": "Pamplona"}).datos
    assert (d["salida_prevista"], d["salida_estimada"]) == ("2026-12-09 09:00", "2026-12-09 09:03")


def test_trenes_entre_lugar_desconocido_es_error(herr):
    r = herr.ejecutar("trenes_entre", {"origen": "Narnia", "destino": "Pamplona"})
    assert r.datos == [] and "Narnia" in r.error


def test_estado_tren_da_anden_velocidad_material_y_accesible_si_los_hay(herr):
    # Tanda amplia 2026-12-11: "no tengo la vía" con el andén guardado en la base. Solo los que traen valor.
    (d,) = herr.ejecutar("estado_tren", {"codigo": "605"}).datos
    assert (d["anden_proximo"], d["velocidad_kmh"], d["material"], d["accesible"]) == ("3", 180, ["S-120"], True)
    (d,) = herr.ejecutar("estado_tren", {"codigo": "400"}).datos
    assert "anden_proximo" not in d and "velocidad_kmh" not in d and "material" not in d


def test_estado_tren_dice_si_renfe_publica_una_cancelacion(herr):
    """Tanda amplia 2026-12-11: "no está cancelado" solo porque circulaba, con 400 cancelaciones sin usar. La fecha
    del trip_id de Renfe no es la del tren: si el tren circula, la cancelación puede ser de otro día o parcial."""
    no_circula = herr.ejecutar("estado_tren", {"codigo": "777"})
    assert no_circula.datos == [] and "Renfe da el tren 00777 como cancelado" in no_circula.nota
    circula = herr.ejecutar("estado_tren", {"codigo": "622"})
    assert all(d["cancelacion_renfe"]["vigente_desde"] for d in circula.datos)
    assert "aparece circulando" in circula.nota and "otro día o parcial" in circula.nota
    al_dia = herr.ejecutar("estado_tren", {"codigo": "400"})  # su cancelación ya no está vigente
    assert al_dia.datos[0]["cancelacion_renfe"] is None and "cancel" not in al_dia.nota
    assert [c.codigo_tren for c in herr.cliente.cancelaciones()] == ["00622", "00777"]  # vigentes, por código
    assert [c.codigo_tren for c in herr.cliente.cancelaciones(codigo="777")] == ["00777"]


def test_estado_tren_sin_ultima_estacion_lo_dice(herr):
    # T5/T8 (2026-12-11): ~90 trenes (los que solo da Trenalia) no traen última estación: que no parezca un fallo.
    assert "no se sabe su última estación" in herr.ejecutar("estado_tren", {"codigo": "622"}).nota
    assert "última estación" not in herr.ejecutar("estado_tren", {"codigo": "605"}).nota  # la tiene (Madrid)


def test_estado_tren_sin_recorrido_no_inventa_paradas(herr):
    r = herr.ejecutar("estado_tren", {"codigo": "622"})  # el 00622 no tiene recorrido (circula dos días)
    assert r.total == 2 and all(d["ya_paso_por"] == [] and d["ya_paso_por_total"] == 0 for d in r.datos)
    assert all(d["proximas_paradas"] == [] for d in r.datos)


def test_estado_tren_desconocido_no_es_error(herr):
    r = herr.ejecutar("estado_tren", {"codigo": "4242"})
    assert r.error is None and r.datos == [] and r.total == 0
    # Sin nota, el modelo contestaba "no hay información fiable" en vez de "no circula" (2026-12-11).
    assert "Ningún tren con el código 4242 circula ahora" in r.nota


def test_estado_tren_avisa_si_el_dato_no_es_fiable(herr):
    # El 75530 (obsoleto) salía como "lleva 7 minutos de retraso", sin avisar (2026-12-11).
    r = herr.ejecutar("estado_tren", {"codigo": "15255"})
    assert "15255" in r.nota and "no fiable" in r.nota
    assert "no fiable" not in herr.ejecutar("estado_tren", {"codigo": "400"}).nota  # dato al día: sin ese aviso


def test_estacion_ambigua_devuelve_candidatos(herr):
    r = herr.ejecutar("estado_estacion", {"nombre": "Madrid"})
    assert r.error is None
    assert {d["nombre"] for d in r.datos} == {"Madrid-Chamartín", "Madrid-Puerta de Atocha", "Madrid - Atocha Cercanías"}
    assert all("trenes" not in d for d in r.datos)  # candidatos para que el agente pregunte, sin trenes


def test_nombre_exacto_contenido_en_otra_estacion_pregunta_cual(herr):
    """E6 (2026-12-11, decidido por Álvaro): "Delicias" se resolvía sin avisar a la de Madrid, cuando casi siempre se
    pregunta por Zaragoza - Delicias. Si otra estación contiene el nombre como palabra entera, se pregunta siempre
    ("Ávila" y "Ávila-Norte"). Una palabra a medias no cuenta ("Tol" no está en "Tolosa")."""
    r = herr.ejecutar("estado_estacion", {"nombre": "avila"})
    assert {d["codigo"] for d in r.datos} == {AVILA, "37201"} and "pregunta" in r.nota
    from ccf.agentes.herramientas import contiene_palabra

    assert contiene_palabra("Zaragoza - Delicias", "Delicias") and contiene_palabra("Ávila-Norte", "avila")
    assert not contiene_palabra("Tolosa", "Tol")


def test_estacion_elegida_trae_trenes_incidencias_y_alertas(herr):
    r = herr.ejecutar("estado_estacion", {"codigo": AVILA})
    assert r.error is None and len(r.datos) == 1
    estado = r.datos[0]
    assert estado["estacion"]["codigo"] == AVILA
    assert estado["trenes_total"] == 4 and {t["codigo_tren"] for t in estado["trenes"]} == {"00622", "301", "00403"}
    # Los que ya pasaron por ella, del más reciente al más antiguo: así "¿cuál acaba de salir de…?" tiene respuesta.
    # LD con recorrido: hora de paso aproximada. 300 (sin recorrido): por su última estación, sin hora, al final.
    # Fuera: 00403 (Ávila es su próxima) y 301 (en el andén: última y próxima = Ávila, aún no ha pasado).
    assert estado["ya_pasaron_total"] == 3
    assert [(t["codigo_tren"], t["hora_paso"]) for t in estado["ya_pasaron"]] == [
        ("00400", "2026-12-09 12:26"), ("00402", "2026-12-09 10:00"), ("300", None),  # hora de Madrid
    ]
    assert [i["titulo"] for i in estado["incidencias"]] == ["Obras en Ávila"]  # la de Sevilla, fuera
    assert [a["titulo"] for a in estado["alertas"]] == ["Retraso en Ávila"]


def test_estacion_resultado_compacto(herr, monkeypatch):
    """T7 (2026-12-11): Chamartín o Sants daban ~6.000 caracteres (~2.000 tokens, más latencia). Sin lo repetido (la
    próxima estación de los que llegan es la consultada; hora y fuente ya van en el resultado; vacíos) y menos trenes
    por lista, con el total para el "y N más"."""
    from ccf.agentes import herramientas as modulo

    assert modulo.MAX_TRENES_ESTACION == 5
    monkeypatch.setattr(modulo, "MAX_TRENES_ESTACION", 2)  # Ávila tiene 4 que llegan y 3 que ya pasaron
    estado = herr.ejecutar("estado_estacion", {"codigo": AVILA}).datos[0]
    assert (len(estado["trenes"]), estado["trenes_total"]) == (2, 4)
    assert (len(estado["ya_pasaron"]), estado["ya_pasaron_total"]) == (2, 3)
    llega, paso = estado["trenes"][0], estado["ya_pasaron"][0]
    assert not {"proxima_estacion", "hora_del_dato", "fuente"} & set(llega) and None not in llega.values()
    assert not {"hora_del_dato", "fuente"} & set(paso) and "proxima_estacion" in paso  # a dónde va tras pasar


def test_estacion_complejo_junta_las_dos_de_atocha(herr):
    # E2 (2026-12-11): "Atocha" son dos estaciones (Cercanías y Alta Velocidad) y el agente preguntaba siempre cuál.
    (d,) = herr.ejecutar("estado_estacion", {"nombre": "Atocha"}).datos
    assert d["estacion"]["complejo"] == "Atocha"
    assert {e["codigo"] for e in d["estacion"]["estaciones"]} == {"60000", "18000"}
    # Próxima parada en cualquiera de las dos: 20113 (Atocha Cercanías) y 00402 (Puerta de Atocha).
    assert {t["codigo_tren"] for t in d["trenes"]} == {"20113", "00402"}
    # Por Puerta de Atocha, del más reciente al más antiguo: 00403 a las 12:32, 00400 a las 11:04 y 00605 a las 09:03.
    assert [(t["codigo_tren"], t["hora_paso"]) for t in d["ya_pasaron"]] == [
        ("00403", "2026-12-09 12:32"), ("00400", "2026-12-09 11:04"), ("00605", "2026-12-09 09:03"),
    ]


def test_estacion_con_nombre_repetido_se_elige_por_codigo(herr):
    # E1 (2026-12-11): dos "Cartagena" en el catálogo; solo con el nombre, el agente preguntaba "¿cuál?" en bucle.
    r = herr.ejecutar("estado_estacion", {"nombre": "Cartagena"})
    assert {d["codigo"] for d in r.datos} == {"05951", "61307"} and "codigo" in r.nota
    (d,) = herr.ejecutar("estado_estacion", {"codigo": "61307"}).datos
    assert (d["estacion"]["codigo"], d["estacion"]["ciudad"]) == ("61307", "Cartagena")
    assert herr.ejecutar("estado_estacion", {}).error  # hace falta el nombre o el código


def test_estacion_da_la_accesibilidad_de_radar_sin_traducirla(herr):
    # Radar no documenta qué es cada nivel (0-2): se da tal cual y la nota pide no traducirlo a "adaptada".
    r = herr.ejecutar("estado_estacion", {"codigo": AVILA})
    assert r.datos[0]["estacion"]["accesibilidad_radar"] == "nivel 2 de 2"
    assert "no documenta" in r.nota


def test_estacion_inexistente_es_error(herr):
    assert herr.ejecutar("estado_estacion", {"nombre": "Atlántida"}).error


def test_alertas_sin_evidencia(herr):
    r = herr.ejecutar("alertas", {"activas": True})
    assert r.error is None and r.total == 2
    assert all("evidencia" not in a for a in r.datos)  # pesa mucho y el LLM no la necesita


def test_incidencias_recortadas_y_sin_url(herr):
    r = herr.ejecutar("incidencias", {"segmento": "ld"})
    assert r.error is None and r.total == 2
    obras = next(i for i in r.datos if i["titulo"] == "Obras en Ávila")
    assert len(obras["texto"]) <= 300 < len(TEXTO_LARGO)
    assert all("url" not in i for i in r.datos)  # A7: el LLM nunca escribe URLs
    assert r.fuente == "ADIF"


def test_historial_de_un_tren_que_ya_no_circula(herr):
    r = herr.ejecutar("historial_tren", {"codigo": TREN_QUE_YA_LLEGO})
    assert r.error is None and r.total == 12
    retrasos = [e["retraso_min"] for e in r.datos]
    assert retrasos == list(range(2, 12))  # los 10 últimos, en orden cronológico
    # Tanda amplia 2026-12-11: con el código, la respuesta decía "aparece en la estación 78604".
    assert {e["proxima_estacion"] for e in r.datos} == {"Ávila"} and "proxima_estacion_codigo" not in r.datos[0]


def test_historial_desde_sin_zona_es_hora_de_madrid(herr):
    # 13:05 en Madrid = 12:05 UTC → eventos de los minutos 5 a 11.
    r = herr.ejecutar("historial_tren", {"codigo": TREN_QUE_YA_LLEGO, "desde": "2026-12-09T13:05:00"})
    assert r.error is None and [e["retraso_min"] for e in r.datos] == list(range(5, 12))


def test_historial_de_tren_desconocido_no_es_error(herr):
    r = herr.ejecutar("historial_tren", {"codigo": "4242"})
    assert r.error is None and r.datos == []


def test_buscar_expande_siglas_y_pasa_operador(herr, buscador):
    r = herr.ejecutar("buscar_procedimientos", {"pregunta": "¿Qué es una LTV?", "operador": "Iryo"})
    pregunta, k, filtros = buscador.llamadas[0]
    assert "limitación temporal de velocidad" in pregunta  # A9: siglas expandidas ANTES de buscar()
    assert k == 5 and filtros.operador == "Iryo" and filtros.solo_vigentes is False
    assert r.error is None and len(r.fragmentos) == 1 and r.rag_rechazado is False


def test_buscar_marca_el_rechazo(buscador):
    rechazo = BuscadorFalso(rechazar=True)
    r = Herramientas(cliente_sin_api(), rechazo, lambda: T0, glosario=GLOSARIO).ejecutar(
        "buscar_procedimientos", {"pregunta": "¿Cuánto mide la luna?"}
    )
    assert r.error is None and r.rag_rechazado is True and r.fragmentos == []


def test_buscar_que_falla_es_resultado_de_error():
    def roto(pregunta, k, filtros):
        raise RuntimeError("Qdrant bloqueado por otro proceso")

    r = Herramientas(cliente_sin_api(), roto, lambda: T0, glosario=GLOSARIO).ejecutar(
        "buscar_procedimientos", {"pregunta": "¿Qué es una LTV?"}
    )
    assert r.error is not None


# -------------------------------------------------------------------------------------
# Errores: nunca una excepción (foco de revisión 2)
# -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("nombre", "args"),
    [
        ("estado_tren", {"codigo": "622"}),
        ("trenes_con_retraso", {}),
        ("estado_estacion", {"nombre": "avila"}),
        ("alertas", {"activas": True}),
        ("incidencias", {}),
        ("historial_tren", {"codigo": "622"}),
    ],
)
def test_api_caida_es_resultado_de_error(herr_sin_api, nombre, args):
    assert herr_sin_api.ejecutar(nombre, args).error is not None


def test_herramienta_inexistente_o_args_invalidos(herr):
    assert herr.ejecutar("borrar_todo", {}).error
    assert herr.ejecutar("estado_tren", {"codigo": 123, "extra": 1}).error  # sin excepción
    assert herr.ejecutar("alertas", {"severidad_min": "apocaliptica"}).error


def test_agentes_no_importa_storage():
    # A4: el "solo lectura" lo garantiza la arquitectura; ccf.agentes solo llega a los datos por HTTP.
    # Se miran las líneas de import (no cualquier texto: un comentario puede nombrar ccf.storage).
    importa_storage = re.compile(r"^\s*(from|import)\s+ccf\.storage", re.MULTILINE)
    for f in Path("src/ccf/agentes").rglob("*.py"):
        assert not importa_storage.search(f.read_text(encoding="utf-8")), f

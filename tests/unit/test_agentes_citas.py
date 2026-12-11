"""Tests de las citas obligatorias y comprobables (src/ccf/agentes/citas.py; diseno_agentes A7).

Numeración [F]/[D], validador determinista de la respuesta (capa 3 de A6) y conversión de marcas en
`citas`/`fuentes`, donde la URL la pone el código y nunca el LLM.
"""

from datetime import UTC, datetime

import pytest

from ccf.agentes.citas import marcas_en, numerar, respuesta_con_datos, separar, validar
from ccf.agentes.modelos import CitaRespuesta, FuenteDato, ResultadoHerramienta
from ccf.rag.modelos import Fragmento, FragmentoEncontrado

T0 = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def encontrado(seccion: str, vigente: bool = True) -> FragmentoEncontrado:
    frag = Fragmento(
        id=f"rcf:{seccion}#0", doc="rcf", titulo_doc="Reglamento de Circulación Ferroviaria", ruta=f"RCF › {seccion}",
        seccion=seccion, ambito="circulacion", vigente=vigente, url_origen="https://www.boe.es/eli/es/rd/2015/07/10/664",
        texto="Texto de la norma.",
    )
    return FragmentoEncontrado(fragmento=frag, puntuacion=0.9, puntuacion_fusion=0.1)


def rag(*fragmentos: FragmentoEncontrado) -> ResultadoHerramienta:
    return ResultadoHerramienta(herramienta="buscar_procedimientos", fragmentos=list(fragmentos))


def datos(herramienta: str = "estado_tren") -> ResultadoHerramienta:
    return ResultadoHerramienta(herramienta=herramienta, datos=[{"codigo": "03141", "retraso_min": 12}], total=1,
                                fuente="radar", hora=T0)


@pytest.fixture
def citables():
    return numerar([rag(encontrado("2.1.5.7"), encontrado("2.1.2.7")), datos()])


# ------------------------------------------------------------------ numerar


def test_numerar_fragmentos_y_datos(citables):
    assert list(citables) == ["F1", "F2", "D1"]
    assert isinstance(citables["F1"], CitaRespuesta) and citables["F1"].seccion == "2.1.5.7"
    assert isinstance(citables["D1"], FuenteDato) and citables["D1"].fuente == "radar" and citables["D1"].hora == T0


def test_numerar_salta_errores_y_rag_rechazado_pero_no_los_vacios():
    caida = ResultadoHerramienta(herramienta="alertas", error="API caída")
    rechazado = ResultadoHerramienta(herramienta="buscar_procedimientos", rag_rechazado=True)
    vacio = ResultadoHerramienta(herramienta="alertas", datos=[], total=0, fuente="api", hora=T0)  # "no hay alertas"
    assert list(numerar([caida, rechazado, vacio])) == ["D1"]


# ------------------------------------------------------------------ marcas


def test_marcas_en_admite_listas_entre_corchetes():
    assert marcas_en("Dice [F1] y [D2], también [F1, D1]. No [X1] ni F3") == {"F1", "D2", "D1"}


# ------------------------------------------------------------------ validar


def test_validar(citables):
    rechazado = numerar([ResultadoHerramienta(herramienta="buscar_procedimientos", rag_rechazado=True)])
    derogado = numerar([rag(encontrado("2.1.5.7"), encontrado("1.1", vigente=False))])
    assert validar("Según [F9]…", citables, False, True)  # marca inexistente → error
    assert validar("Sin marcas", citables, False, True)  # hubo herramientas y no hay marcas → error
    assert validar("Dice [F1]", rechazado, True, True)  # RAG rechazado y cita fragmento → error
    assert validar("Dice [F2]", derogado, False, True)  # derogado sin decirlo → error
    assert validar("El RCF (derogado) [F2]…", derogado, False, True) == []
    assert validar("Lleva 12 min [D1] y la norma dice [F1].", citables, False, True) == []


def test_validar_rag_rechazado_exige_la_frase_fija():
    rechazado = numerar([ResultadoHerramienta(herramienta="buscar_procedimientos", rag_rechazado=True)])
    assert validar("No lo sé.", rechazado, True, False)  # sin la frase → error
    assert validar("No hay información fiable en los documentos sobre eso.", rechazado, True, False) == []
    assert validar("NO HAY INFORMACION FIABLE.", rechazado, True, False) == []  # sin tildes ni mayúsculas, vale


def test_validar_derogado_lejos_de_la_marca_no_cuenta():
    derogado = numerar([rag(encontrado("1.1", vigente=False))])
    texto = "Hubo una norma derogada hace tiempo." + " relleno" * 40 + " Y esto dice [F1]."
    assert validar(texto, derogado, False, True)


def test_validar_sin_herramientas_ni_marcas_es_valido():
    assert validar("Hola, soy el asistente del centro de control.", {}, False, False) == []


# ------------------------------------------------------------------ separar


def test_separar_pone_url_del_fragmento_y_no_del_texto(citables):
    citas, fuentes = separar("Según [F2] (https://malo.example/phish) y [D1].", citables)
    assert [c.marca for c in citas] == ["F2"] and citas[0].url_origen == "https://www.boe.es/eli/es/rd/2015/07/10/664"
    assert [f.marca for f in fuentes] == ["D1"]  # F1 no se usó: no sale


# ------------------------------------------------------------------ respuesta_con_datos (2026-12-11)


def test_respuesta_con_datos_pasa_la_validacion_por_construccion():
    """El respaldo cuando el LLM no cita bien: todo lo consultado con su marca, y lo que `validar` exige (derogado
    junto a su marca, la frase fija si una búsqueda no encontró nada)."""
    resultados = [
        rag(encontrado("2.1.5.7"), encontrado("2.1.2.7", vigente=False)),
        datos(),
        ResultadoHerramienta(herramienta="alertas", error="API caída"),  # los errores no se citan ni se muestran
    ]
    citables = numerar(resultados)
    texto = respuesta_con_datos(resultados, citables)
    assert validar(texto, citables, rag_rechazado=False, hubo_herramientas=True) == []
    assert "[D1] estado_tren" in texto and "codigo: 03141 · retraso min: 12" in texto and "[F2]" in texto
    assert "API caída" not in texto

    resultados = [ResultadoHerramienta(herramienta="buscar_procedimientos", rag_rechazado=True), datos()]
    citables = numerar(resultados)
    texto = respuesta_con_datos(resultados, citables)
    assert validar(texto, citables, rag_rechazado=True, hubo_herramientas=True) == []


def test_respuesta_con_datos_sin_nada_citable_es_none():
    assert respuesta_con_datos([ResultadoHerramienta(herramienta="alertas", error="API caída")], {}) is None

"""Tests del chat con el agente en la UI (docs/plan_agentes.md, Tarea 9; diseño A12; foco de revisión 4).

Dos niveles:
- La lógica pura (`ccf.ui.chat_logica`) se prueba sin Streamlit: corre también en la CI, que no instala `ui`.
- La página se prueba con `AppTest` y el `ClienteFalso` de falsos_ui (ver test_ui_app.py). Esos tests se saltan
  sin el extra `ui`: el `importorskip` va dentro del ayudante `_app`, no arriba del módulo.
"""

from pathlib import Path

import pytest

# pytest pone tests/unit en sys.path (no hay __init__.py), así que el módulo se importa por su nombre.
from falsos_ui import ClienteFalso, cita_falsa, consulta_falsa

from ccf.api.esquemas import ConversacionSalida, TurnoSalida
from ccf.cliente_api import ErrorAPI
from ccf.ui.chat_logica import citas_en_markdown, conversacion_inicial, resumen_tecnico

RUTA_APP = str(Path(__file__).resolve().parents[2] / "src/ccf/ui/app.py")
PAGINA_CHAT = "paginas/chat.py"
PAGINA_PANEL = "paginas/panel.py"


def _con_turno(conversacion_id: str = "c1") -> ClienteFalso:
    """Cliente falso con una conversación guardada de un turno (con una cita y una herramienta)."""
    respuesta = consulta_falsa(
        conversacion_id=conversacion_id, respuesta="El 622 va con 3 min [D1].", citas=[cita_falsa("F1")],
        herramientas_usadas=["estado_tren"],
    )
    turno = TurnoSalida(pregunta="¿Cómo va el 622?", respuesta=respuesta)
    return ClienteFalso(conversaciones={conversacion_id: ConversacionSalida(conversacion_id=conversacion_id, turnos=[turno])})


# --- Lógica pura -----------------------------------------------------------------------------------------------


def test_citas_en_markdown_marca_derogadas():
    citas = [cita_falsa("F1"), cita_falsa("F2", vigente=False, titulo_doc="Ley 39/2003", url_origen="https://boe.es/x")]
    lineas = citas_en_markdown(citas).splitlines()
    assert len(lineas) == 2  # una cita por línea
    assert "[F1]" in lineas[0] and "(https://www.boe.es/rcf)" in lineas[0] and "derogado" not in lineas[0]
    assert "[F2]" in lineas[1] and "Ley 39/2003" in lineas[1] and "(https://boe.es/x)" in lineas[1]
    assert "(derogado)" in lineas[1]
    assert citas_en_markdown([]) == ""  # sin citas no se pinta nada


def test_resumen_tecnico():
    salida = consulta_falsa(
        herramientas_usadas=["estado_tren", "buscar_procedimientos"], modelo="nvidia/nemotron-3-ultra",
        latencia_ms=4520, tokens_entrada=1200, tokens_salida=150,
    )
    texto = resumen_tecnico(salida)
    for trozo in ("estado_tren", "buscar_procedimientos", "nvidia/nemotron-3-ultra", "4,5 s", "1200", "150"):
        assert trozo in texto, trozo
    assert "ninguna" in resumen_tecnico(consulta_falsa(herramientas_usadas=[]))


def test_conversacion_inicial_inexistente_da_id_nuevo_y_aviso(monkeypatch):
    monkeypatch.setenv("CONVERSACIONES_RETENCION_DIAS", "3")
    id_nuevo, turnos, aviso = conversacion_inicial(ClienteFalso(), "borrada")
    assert id_nuevo != "borrada" and len(id_nuevo) == 32  # uuid4().hex, como el servicio
    assert turnos == []
    assert "ya no existe" in aviso and "3 días" in aviso


def test_conversacion_inicial_existente_y_sin_id():
    cliente = _con_turno("c1")
    assert conversacion_inicial(cliente, "c1") == ("c1", cliente.conversaciones["c1"].turnos, None)
    id_nuevo, turnos, aviso = conversacion_inicial(cliente, None)
    assert len(id_nuevo) == 32 and turnos == [] and aviso is None
    assert [llamada[0] for llamada in cliente.llamadas] == ["conversacion"]  # sin id no se pregunta a la API


# --- Página (AppTest) ------------------------------------------------------------------------------------------


def _app(cliente: ClienteFalso, conversacion: str | None = None):
    """Abre la app (empieza en el panel) y salta al chat. `switch_page` exige un `run()` antes (ver AppTest)."""
    AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
    at = AppTest.from_file(RUTA_APP, default_timeout=10)
    at.session_state["_cliente_api"] = cliente  # inyección: conexion.obtener_cliente() la respeta
    if conversacion is not None:
        at.query_params["conversacion"] = conversacion
    at.run()
    return at.switch_page(PAGINA_CHAT).run()


def _textos_chat(at) -> str:
    """Todo el markdown dentro de los mensajes del chat."""
    return "\n".join(str(m.value) for mensaje in at.chat_message for m in mensaje.markdown)


def _llamadas(cliente: ClienteFalso, metodo: str) -> list[tuple]:
    return [llamada for llamada in cliente.llamadas if llamada[0] == metodo]


def test_chat_repinta_con_query_param():
    at = _app(_con_turno("c1"), conversacion="c1")
    assert not at.exception
    assert len(at.chat_message) == 2  # la pregunta y la respuesta
    textos = _textos_chat(at)
    assert "¿Cómo va el 622?" in textos and "El 622 va con 3 min" in textos and "[F1]" in textos
    assert at.query_params["conversacion"] == "c1"
    assert len(at.expander) == 1  # el desplegable técnico bajo la respuesta
    assert not at.warning


def test_chat_conversacion_borrada_avisa_sin_error():
    cliente = ClienteFalso()
    at = _app(cliente, conversacion="borrada")
    assert not at.exception
    assert any("ya no existe" in str(w.value) for w in at.warning)
    nuevo = at.query_params["conversacion"]
    assert nuevo != "borrada" and len(nuevo) == 32
    at.run()  # una recarga más no vuelve a consultar ni a avisar: el id de la URL ya es el de la sesión
    assert len(_llamadas(cliente, "conversacion")) == 1 and not at.warning


def test_boton_nueva_conversacion_cambia_id():
    cliente = _con_turno("c1")
    at = _app(cliente, conversacion="c1")
    at.button(key="nueva_conversacion").click().run()
    nuevo = at.query_params["conversacion"]
    assert nuevo != "c1" and len(nuevo) == 32
    assert not at.chat_message and not at.warning  # vacía y sin aviso falso de "ya no existe"
    assert len(_llamadas(cliente, "conversacion")) == 1  # el id nuevo no se busca en la API


def test_preguntar_anade_el_turno_con_el_id_de_la_url():
    cliente = ClienteFalso()
    at = _app(cliente)
    id_url = at.query_params["conversacion"]  # sin ?conversacion= la página crea uno y lo pone en la URL
    at.chat_input[0].set_value("¿Hay incidencias?").run()
    assert not at.exception
    assert _llamadas(cliente, "consultar") == [("consultar", "¿Hay incidencias?", id_url)]
    assert "Respuesta a: ¿Hay incidencias?" in _textos_chat(at)


@pytest.mark.parametrize("ajuste", [{"caida": True}, {"error_consulta": ErrorAPI(503, "El asistente no está configurado")}])
def test_errores_de_la_api_dan_aviso_sin_excepcion(ajuste):
    at = _app(ClienteFalso())
    at.session_state["_cliente_api"] = ClienteFalso(**ajuste)  # la API falla a partir de ahora
    at.chat_input[0].set_value("hola").run()
    assert not at.exception
    assert at.error or at.warning


def test_panel_sigue_funcionando():
    cliente = _con_turno("c1")
    at = _app(cliente, conversacion="c1")
    at.switch_page(PAGINA_PANEL).run()  # ida y vuelta: el panel es una página más
    assert not at.exception
    assert any("Centro de control ferroviario" in str(t.value) for t in at.subheader)
    assert _llamadas(cliente, "salud")  # el panel sigue pidiendo sus datos

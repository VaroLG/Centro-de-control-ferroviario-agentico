"""Página del chat con el agente (fase 7, Tarea 9; diseño A12). La registra `ccf/ui/app.py`.

Qué conversación se pinta (foco de revisión 4):
- El id vive en dos sitios: en `st.session_state` (lo ya pintado en esta sesión del navegador) y en la URL
  (`?conversacion=…`), que permite recargar o compartir el enlace y volver a ver la misma conversación.
- Solo se pregunta a la API cuando el id de la URL no es el de la sesión: al abrir la página o al pegar otro
  enlace. El botón "Nueva conversación" pone el mismo id en los dos sitios, así que un id recién creado no se
  busca (daría 404 y un aviso falso de "ya no existe").
- Los turnos se cargan una vez y después crecen en `session_state` con cada respuesta: no hay un GET por recarga.
"""

from uuid import uuid4

import streamlit as st

from ccf.api.esquemas import ConsultaSalida, TurnoSalida
from ccf.cliente_api import APINoDisponible, ErrorAPI
from ccf.ui.chat_logica import citas_en_markdown, conversacion_inicial, resumen_tecnico
from ccf.ui.conexion import obtener_cliente
from ccf.ui.estado import CLAVE_CONVERSACION, CLAVE_TURNOS

PARAMETRO_URL = "conversacion"

cliente = obtener_cliente()


def _nueva_conversacion() -> None:
    """Callback del botón. Un `on_click` se ejecuta ANTES de la recarga: la página ya se dibuja con el id nuevo."""
    st.session_state[CLAVE_CONVERSACION] = uuid4().hex
    st.session_state[CLAVE_TURNOS] = []
    st.query_params[PARAMETRO_URL] = st.session_state[CLAVE_CONVERSACION]


def _pintar_respuesta(salida: ConsultaSalida) -> None:
    """Texto del agente, sus citas como enlaces y el desplegable técnico (va dentro de un `st.chat_message`)."""
    st.markdown(salida.respuesta)
    if salida.citas:
        st.markdown(citas_en_markdown(salida.citas))
    with st.expander("Detalles técnicos"):
        st.markdown(resumen_tecnico(salida))


cabecera, boton = st.columns([3, 1])
with cabecera:
    st.title("Asistente del centro de control")
with boton:
    st.button("Nueva conversación", key="nueva_conversacion", icon=":material/add:", on_click=_nueva_conversacion)

# --- Qué conversación se pinta ----------------------------------------------------------------------------------
id_url = st.query_params.get(PARAMETRO_URL)
if id_url is None:
    # Al volver desde el panel la URL llega sin el parámetro: se sigue con la conversación de la sesión, si la hay.
    id_url = st.session_state.get(CLAVE_CONVERSACION)
if id_url is None or id_url != st.session_state.get(CLAVE_CONVERSACION):
    try:
        conversacion_id, turnos, aviso = conversacion_inicial(cliente, id_url)
    except (APINoDisponible, ErrorAPI) as error:
        # No se fija el id en la sesión: en la próxima interacción se vuelve a intentar cargar.
        st.error(f"No se pudo cargar la conversación: {error}")
        st.stop()
    st.session_state[CLAVE_CONVERSACION] = conversacion_id
    st.session_state[CLAVE_TURNOS] = list(turnos)
    if aviso:
        st.warning(aviso)
st.query_params[PARAMETRO_URL] = st.session_state[CLAVE_CONVERSACION]  # la URL siempre lleva el id en uso

# --- Turnos ya hechos y pregunta nueva --------------------------------------------------------------------------
for turno in st.session_state[CLAVE_TURNOS]:
    with st.chat_message("user"):
        st.markdown(turno.pregunta)
    with st.chat_message("assistant"):
        _pintar_respuesta(turno.respuesta)

# `st.chat_input` devuelve el texto solo en la ejecución en que el usuario lo envía; en las demás, None.
if pregunta := st.chat_input("Pregunta por un tren, una estación, las alertas o la normativa"):
    with st.chat_message("user"):
        st.markdown(pregunta)
    with st.chat_message("assistant"):
        try:
            # `st.status` deja un indicador visible mientras se espera: el agente puede tardar hasta 3 minutos.
            with st.status("Consultando al asistente (puede tardar hasta 3 minutos)…") as estado:
                salida = cliente.consultar(pregunta, st.session_state[CLAVE_CONVERSACION])
                estado.update(label="Respuesta recibida", state="complete")
        except (APINoDisponible, ErrorAPI) as error:  # API caída, 503 sin agente…: aviso, nunca una excepción
            st.error(f"El asistente no pudo responder: {error}")
        else:
            _pintar_respuesta(salida)
            st.session_state[CLAVE_TURNOS].append(TurnoSalida(pregunta=pregunta, respuesta=salida))

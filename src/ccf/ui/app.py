"""Entrada de la UI del centro de control (Streamlit). Se arranca con `uv run ccf-ui`.

La UI tiene dos páginas: el panel de estado y el chat con el agente (fase 7, A12). `st.navigation` recibe la
lista de páginas, dibuja el menú en la barra lateral y devuelve la página elegida; `.run()` ejecuta su script.
Este archivo se ejecuta en cada interacción ANTES que la página: aquí va solo lo común a las dos.
"""

import streamlit as st

from ccf.config import ui_chat
from ccf.ui.aforo import comprobar_aforo

# `set_page_config` debe ser la primera orden de Streamlit; al ir aquí vale para las dos páginas.
st.set_page_config(page_title="Centro de control ferroviario", layout="wide")

comprobar_aforo()  # antes de dibujar nada: una visita que no cabe no debe gastar CPU ni pedir datos

# Las rutas de `st.Page` son relativas a este archivo. El panel es la página por defecto (la de la URL raíz);
# el chat queda en /chat, y su conversación en ?conversacion=… (ver paginas/chat.py).
paginas = [st.Page("paginas/panel.py", title="Panel", icon=":material/monitoring:", default=True)]
if ui_chat():  # una página que no está en la lista tampoco se puede abrir escribiendo /chat a mano
    paginas.append(st.Page("paginas/chat.py", title="Asistente", icon=":material/chat:"))
st.navigation(paginas).run()

# Pie común a las dos páginas: el crédito que piden las licencias de los datos y del mapa (ADR 0007 §4).
st.caption(
    "Origen de los datos: Renfe Operadora (CC BY 4.0) y Adif · Datos vía [RadarDeTrenes](https://radardetrenes.com) · "
    "Trenalia ([trenalia.org](https://trenalia.org)), a partir de datos públicos de Renfe y ADIF (CC BY 4.0) · "
    "Mapa: © colaboradores de [OpenStreetMap](https://www.openstreetmap.org/copyright), © CARTO  \n"
    "Proyecto no oficial, sin relación con Renfe, Adif ni otros operadores. Información orientativa."
)

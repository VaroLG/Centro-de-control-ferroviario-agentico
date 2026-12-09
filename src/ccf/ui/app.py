"""Entrada de la UI del centro de control (Streamlit). Se arranca con `uv run ccf-ui`.

La UI tiene dos páginas: el panel de estado y el chat con el agente (fase 7, A12). `st.navigation` recibe la
lista de páginas, dibuja el menú en la barra lateral y devuelve la página elegida; `.run()` ejecuta su script.
Este archivo se ejecuta en cada interacción ANTES que la página: aquí va solo lo común a las dos.
"""

import streamlit as st

# `set_page_config` debe ser la primera orden de Streamlit; al ir aquí vale para las dos páginas.
st.set_page_config(page_title="Centro de control ferroviario", layout="wide")

# Las rutas de `st.Page` son relativas a este archivo. El panel es la página por defecto (la de la URL raíz);
# el chat queda en /chat, y su conversación en ?conversacion=… (ver paginas/chat.py).
pagina = st.navigation(
    [
        st.Page("paginas/panel.py", title="Panel", icon=":material/monitoring:", default=True),
        st.Page("paginas/chat.py", title="Asistente", icon=":material/chat:"),
    ]
)
pagina.run()

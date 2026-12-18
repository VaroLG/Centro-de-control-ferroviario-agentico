"""Página del panel de estado (mapa, retrasos, incidencias, alertas). La registra `ccf/ui/app.py`.

Es el contenido que antes tenía app.py, sin cambios de comportamiento (Tarea 9 de la fase 7). Con `st.navigation`
cada página es un script aparte que Streamlit ejecuta ENTERO, de arriba abajo, en cada interacción del usuario. Lo
único que persiste entre ejecuciones es `st.session_state`. Por eso el script es corto y delega en vistas.
"""

import streamlit as st

from ccf.ui.conexion import REFRESCO_S, obtener_cliente
from ccf.ui.estado import CLAVE_PESTANA, PESTANA_CERCANIAS, PESTANA_LD, inicializar
from ccf.ui.vistas.alertas import mostrar_alertas
from ccf.ui.vistas.barra_lateral import mostrar_barra_lateral
from ccf.ui.vistas.pestana import mostrar_pestana
from ccf.ui.vistas.salud import mostrar_salud

inicializar(st.session_state)  # crea la selección inicial sin pisar la que ya exista
cliente = obtener_cliente()


@st.fragment(run_every=REFRESCO_S)
def _fragmento_salud() -> None:
    """Un fragmento es una parte de la página que se vuelve a ejecutar sola cada `run_every` segundos,
    sin re-ejecutar el resto del script (ni la barra lateral). Así el indicador se mantiene al día."""
    mostrar_salud(cliente)


# Barra lateral FUERA de cualquier fragmento (D5): escribir en ella no se pierde con el refresco.
filtros = mostrar_barra_lateral(cliente)

# Cabecera compacta (fase 11): con `st.title` el título y su margen ocupaban un sexto de la pantalla y empujaban
# el mapa y las alertas hacia abajo. `vertical_alignment` alinea el indicador de salud con el título.
cabecera, indicador = st.columns([3, 1], vertical_alignment="center")
with cabecera:
    st.subheader("Centro de control ferroviario")
with indicador:
    _fragmento_salud()

# Pestañas PEREZOSAS (D8): `st.tabs` dibuja siempre todas las pestañas, pero con `key` y
# `on_change="rerun"` cada tab sabe si es la abierta (`.open`). Solo se ejecuta el contenido de la
# abierta, así cada refresco pide a la API únicamente el segmento visible. Cambiar de pestaña desde
# código (p. ej. al saltar desde una alerta) es escribir en `st.session_state[CLAVE_PESTANA]` antes.
tab_ld, tab_cercanias = st.tabs([PESTANA_LD, PESTANA_CERCANIAS], key=CLAVE_PESTANA, on_change="rerun")
with tab_ld:
    if tab_ld.open:
        mostrar_pestana(cliente, "ld", filtros)
with tab_cercanias:
    if tab_cercanias.open:
        mostrar_pestana(cliente, "cercanias", filtros)

# Zona de alertas COMÚN a las dos redes, debajo de las pestañas (D17). Su botón "Ver en el mapa" cambia la
# pestaña y el tren desde fuera de ellas: el mecanismo está explicado en `alertas.ir_al_tren`.
st.divider()
mostrar_alertas(cliente, filtros.mostrar_info)

"""Indicador "● datos hace N s": estado de los datos según `/health` (diseño 5.10, D21).

Esta vista no decide cuándo refrescarse: la llama un fragmento de `app.py` cada pocos segundos.
Ningún fallo de red se propaga: se convierte en un mensaje y la página sigue viva.
"""

import streamlit as st

from ccf.cliente_api import APINoDisponible, ClienteAPI, ErrorAPI


def formatear_antiguedad(segundos: float | None) -> str:
    """Texto corto para una antigüedad: 'hace 8 s', 'hace 5 min', 'hace 3 h'."""
    if segundos is None:
        return "hace un tiempo desconocido"
    if segundos < 60:
        return f"hace {round(segundos)} s"
    if segundos < 3600:
        return f"hace {round(segundos / 60)} min"
    return f"hace {round(segundos / 3600)} h"


def mostrar_salud(cliente: ClienteAPI) -> bool:
    """Dibuja el estado de los datos. Devuelve False si la API no responde (True en cualquier otro caso)."""
    try:
        salud = cliente.salud()
    except APINoDisponible as error:
        st.error(f"No se puede conectar con la API en {error.url}. Se reintentará en el siguiente refresco.")
        return False
    except ErrorAPI as error:
        # Solo el código: el detalle no aporta nada al operador aquí.
        st.error(f"La API respondió con un error ({error.codigo}). Se reintentará en el siguiente refresco.")
        return False

    antiguedad = formatear_antiguedad(salud.antiguedad_s)
    if salud.estado == "ok":
        # ":green[...]" es la sintaxis de color de Markdown de Streamlit.
        st.markdown(f":green[●] datos {antiguedad}")
    elif salud.estado == "datos_antiguos":
        st.warning(f"Datos antiguos: la última actualización fue {antiguedad}.")
    elif salud.estado == "sin_datos":
        st.warning("Todavía no hay datos: el sondeo aún no ha escrito.")
    else:  # "error": la API vive pero su base de datos no responde (HTTP 503 de /health)
        st.error("La API no puede leer su base de datos.")
    return True

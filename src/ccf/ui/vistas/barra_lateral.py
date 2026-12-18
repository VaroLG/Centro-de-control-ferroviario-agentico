"""Barra lateral: filtros de vista y umbrales vigentes, solo lectura (diseño 5.9, D5; D20 cambiada en la fase 11).

La barra lateral va FUERA de los fragmentos que se refrescan solos (D5): si estuviera dentro, cada
refresco la volvería a dibujar y el operador perdería lo que estuviera escribiendo.
"""

from dataclasses import dataclass

import streamlit as st

from ccf.cliente_api import APINoDisponible, ClienteAPI, ErrorAPI
from ccf.processing.modelos import Segmento
from ccf.ui.estado import PESTANA_CERCANIAS, PESTANA_LD

_SEGMENTOS: tuple[tuple[Segmento, str], ...] = (("ld", PESTANA_LD), ("cercanias", PESTANA_CERCANIAS))


@dataclass(frozen=True)
class Filtros:
    """Lo que el operador ha elegido en la barra lateral y usan las demás vistas."""

    retraso_min: int | None  # None = sin filtro
    mostrar_info: bool  # mostrar también las alertas de severidad "info"


def mostrar_barra_lateral(cliente: ClienteAPI) -> Filtros:
    """Dibuja la barra lateral y devuelve los filtros elegidos."""
    with st.sidebar:
        st.header("Filtros")
        retraso = st.number_input("Retraso ≥ (min)", min_value=0, value=0, step=5, help="0 = sin filtro")
        mostrar_info = st.checkbox("Mostrar alertas info", value=False)

        st.header("Umbrales de retraso")
        _umbrales_vigentes(cliente)

    # `or None`: el 0 del número significa "sin filtro" y la API espera que no se envíe el parámetro.
    return Filtros(retraso_min=int(retraso) or None, mostrar_info=mostrar_info)


def _umbrales_vigentes(cliente: ClienteAPI) -> None:
    """Enseña los umbrales con los que trabaja el detector, SOLO LECTURA (fase 11, cambia D20).

    Antes aquí había un formulario que pedía la clave de la API para cambiarlos: en la pantalla de un operador
    despistaba ("¿qué API?") y no es tarea suya. Ahora se cambian fuera de la UI: de forma permanente, en
    `UMBRALES_POR_DEFECTO` (ccf/detection/modelos.py); en caliente, con `PUT /umbrales` de la API (con clave).
    """
    try:
        actuales = cliente.umbrales()
    except (APINoDisponible, ErrorAPI):
        st.warning("No se pueden cargar los umbrales ahora mismo.")
        return
    for segmento, nombre in _SEGMENTOS:
        umbral = actuales.get(segmento)
        if umbral is None:
            continue
        # "por defecto" = los del código; si no, alguien los cambió por la API y mandan sobre los del código.
        origen = "por defecto" if umbral.por_defecto else "cambiados por la API"
        st.markdown(f"**{nombre}**: aviso {umbral.aviso_min} · grave {umbral.grave_min} min")
        st.caption(origen)

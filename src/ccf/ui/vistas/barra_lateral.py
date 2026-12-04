"""Barra lateral: filtros de vista y editor de umbrales protegido por clave (diseño 5.9, D5, D20).

La barra lateral va FUERA de los fragmentos que se refrescan solos (D5): si estuviera dentro, cada
refresco la volvería a dibujar y el operador perdería lo que estuviera escribiendo.
"""

from dataclasses import dataclass

import streamlit as st

from ccf.cliente_api import APINoDisponible, ClienteAPI, ErrorAPI
from ccf.processing.modelos import Segmento
from ccf.ui.estado import CLAVE_API, PESTANA_CERCANIAS, PESTANA_LD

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

        st.header("Umbrales")
        # `key=CLAVE_API`: Streamlit guarda lo escrito en `st.session_state[CLAVE_API]`, en memoria del
        # servidor y por sesión. No se escribe en disco ni en logs ni en mensajes (D20).
        st.text_input("Clave de la API", type="password", key=CLAVE_API, help="Necesaria para cambiar umbrales")
        _editor_umbrales(cliente)

    # `or None`: el 0 del número significa "sin filtro" y la API espera que no se envíe el parámetro.
    return Filtros(retraso_min=int(retraso) or None, mostrar_info=mostrar_info)


def _editor_umbrales(cliente: ClienteAPI) -> None:
    """Un formulario por segmento con los umbrales actuales."""
    try:
        actuales = cliente.umbrales()
    except (APINoDisponible, ErrorAPI):
        st.warning("No se pueden cargar los umbrales ahora mismo.")
        return

    clave = st.session_state.get(CLAVE_API) or ""
    for segmento, nombre in _SEGMENTOS:
        umbral = actuales.get(segmento)
        if umbral is None:
            continue
        # `st.form` agrupa widgets: no se re-ejecuta el script al tocar cada número, solo al pulsar el
        # botón de envío. Así se puede editar aviso y grave juntos antes de validar.
        with st.form(f"form_{segmento}"):
            origen = " (por defecto)" if umbral.por_defecto else ""
            st.caption(f"{nombre}{origen}")
            aviso = st.number_input("Aviso (min)", 1, 1440, umbral.aviso_min, key=f"aviso_{segmento}")
            grave = st.number_input("Grave (min)", 1, 1440, umbral.grave_min, key=f"grave_{segmento}")
            # Sin clave el botón está deshabilitado: ni se intenta la petición.
            enviado = st.form_submit_button("Guardar", key=f"guardar_{segmento}", disabled=not clave)
        if enviado:
            _guardar(cliente, segmento, nombre, int(aviso), int(grave), clave)


def _guardar(cliente: ClienteAPI, segmento: Segmento, nombre: str, aviso: int, grave: int, clave: str) -> None:
    """Valida y guarda; traduce cada respuesta a un mensaje. La clave nunca aparece en ellos."""
    if grave <= aviso:  # validación previa: se ahorra la petición (la API también la haría)
        st.error("El umbral grave debe ser mayor que el de aviso.")
        return
    try:
        cliente.guardar_umbrales(segmento, aviso, grave, clave)
    except APINoDisponible as error:
        st.error(f"No se puede conectar con la API en {error.url}.")
    except ErrorAPI as error:
        if error.codigo == 401:
            st.error("La clave no es correcta.")
        elif error.codigo == 503:
            st.error("La API no tiene clave configurada: no admite cambios de umbrales.")
        elif error.codigo == 422:
            st.error(f"La API rechaza esos valores: {error.detalle}")
        else:
            st.error(f"La API respondió con un error ({error.codigo}).")
    else:
        st.toast(f"Umbrales de {nombre} guardados. Se aplicarán en la siguiente vuelta del sondeo (≤ 10 s).")

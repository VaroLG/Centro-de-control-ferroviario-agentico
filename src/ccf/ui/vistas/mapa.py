"""Mapa pydeck de la pestaña: trenes coloreados por retraso, anillo del tren elegido e incidencias (diseño 5.5).

pydeck es la librería de mapas que usa Streamlit. Un mapa se compone de CAPAS (`Layer`) puestas una
encima de otra sobre un mapa base; cada capa recibe una lista de diccionarios (una fila por punto) y
dice qué columna es la posición, cuál el color, etc. La lógica que prepara esas filas (colores,
tooltips) está en `ccf.ui.mapa_logica` y no depende de Streamlit; aquí solo se dibuja.
"""

from collections.abc import MutableMapping, Sequence
from typing import Any

import pydeck as pdk
import streamlit as st

from ccf.api.esquemas import IncidenciaSalida, TrenSalida, UmbralesSalida
from ccf.ui.estado import seleccionar_tren
from ccf.ui.mapa_logica import Vista, filas_incidencias, filas_trenes

# Ids de capa FIJOS. Streamlit devuelve la selección agrupada por id de capa, así que un id que cambiara
# entre ejecuciones rompería la lectura del evento (y exige que las capas tengan id si hay `on_select`).
CAPA_TRENES = "trenes"
CAPA_SELECCIONADO = "seleccionado"
CAPA_INCIDENCIAS = "incidencias"

# Blanco: el tema de la UI es oscuro (lanzador.py) y Streamlit pinta entonces el mapa base oscuro; un anillo
# negro (el color hasta la fase 11) no se veía.
_COLOR_ANILLO = [255, 255, 255, 255]
_COLOR_INCIDENCIA = [190, 90, 255, 255]  # morado claro: no se confunde con la escala de retraso y se ve en el mapa oscuro


def construir_deck(
    trenes: Sequence[TrenSalida],
    incidencias: Sequence[IncidenciaSalida],
    umbral: UmbralesSalida,
    vista: Vista,
    tren_id: str | None,
) -> pdk.Deck:
    """Monta el `Deck` (mapa + capas). Función aparte de `mostrar_mapa` para poder probarla sin Streamlit."""
    filas = filas_trenes(trenes, umbral)

    # El anillo es una capa propia con (como mucho) una fila: el tren elegido, si sigue en los datos
    # actuales. Si el tren desapareció o el filtro lo oculta, la lista queda vacía y no se dibuja nada.
    filas_elegido = [f for f in filas if f["id"] == tren_id] if tren_id else []

    # Orden de la lista = orden de dibujo (la última queda encima): incidencias abajo, trenes y anillo arriba.
    capas = [
        # TextLayer escribe un carácter en cada posición: un "▲" por estación afectada (D13). Es pickable
        # solo para que salga su tooltip; un clic en ella no selecciona nada (ver `al_elegir_en_mapa`).
        pdk.Layer(
            "TextLayer",
            id=CAPA_INCIDENCIAS,
            data=[{**f, "simbolo": "▲"} for f in filas_incidencias(incidencias)],
            get_position="[lon, lat]",
            get_text="simbolo",
            get_size=20,
            get_color=_COLOR_INCIDENCIA,
            pickable=True,
        ),
        # ScatterplotLayer = un círculo por fila. Cadenas como "[lon, lat]" o "color" son expresiones
        # que pydeck evalúa en el navegador contra cada fila. El radio se acota en PÍXELES para que los
        # puntos se vean con cualquier zoom. Es la ÚNICA capa que se puede elegir con el ratón.
        pdk.Layer(
            "ScatterplotLayer",
            id=CAPA_TRENES,
            data=filas,
            get_position="[lon, lat]",
            get_fill_color="color",
            get_radius=1000,
            radius_min_pixels=5,
            radius_max_pixels=14,
            pickable=True,
            auto_highlight=True,
        ),
        # Anillo: círculo sin relleno (`filled=False`) y solo contorno. No es pickable, así el clic
        # "atraviesa" el anillo y llega al punto del tren de debajo.
        pdk.Layer(
            "ScatterplotLayer",
            id=CAPA_SELECCIONADO,
            data=filas_elegido,
            get_position="[lon, lat]",
            get_line_color=_COLOR_ANILLO,
            filled=False,
            stroked=True,
            get_radius=1000,
            radius_min_pixels=11,
            radius_max_pixels=20,
            line_width_min_pixels=3,
            pickable=False,
        ),
    ]
    return pdk.Deck(
        layers=capas,
        initial_view_state=pdk.ViewState(latitude=vista.lat, longitude=vista.lon, zoom=vista.zoom),
        tooltip={"text": "{texto}"},  # `texto` es la columna que preparan filas_trenes/filas_incidencias
    )


def al_elegir_en_mapa(estado: MutableMapping[str, Any], evento: Any) -> None:
    """Copia al estado el tren que el usuario ha pulsado en el mapa (función pura, sin Streamlit).

    El evento tiene la forma `{"selection": {"objects": {"trenes": [{...fila del tren...}]}}}`. Si no hay
    objeto (clic en el vacío, o en otra capa) no se toca nada: así un clic perdido no borra la selección.
    """
    if not evento:
        return
    try:
        objetos = evento["selection"]["objects"].get(CAPA_TRENES) or []
    except (KeyError, TypeError, AttributeError):
        return
    if objetos:
        seleccionar_tren(estado, objetos[0]["id"])


def mostrar_mapa(
    trenes: Sequence[TrenSalida],
    incidencias: Sequence[IncidenciaSalida],
    umbral: UmbralesSalida,
    vista: Vista,
    tren_id: str | None,
    *,
    clave: str,
) -> None:
    """Dibuja el mapa y engancha el clic a la selección de tren.

    `clave` (p. ej. "mapa-ld-todos") va en el `key` del widget y DEBE incluir lo que define la vista.
    Dos cosas, comprobadas a mano, mantienen el zoom del usuario entre refrescos: que el widget tenga
    `key` y que `initial_view_state` sea idéntico de una ejecución a otra. Cuando la vista tenga que
    cambiar (otro núcleo), la clave cambia, Streamlit crea un mapa nuevo y la cámara salta.
    """

    def _al_elegir() -> None:
        # Los callbacks de widget no reciben argumentos: el evento se lee de `session_state[clave]`,
        # donde Streamlit ya lo ha dejado. Se ejecuta ANTES de volver a dibujar el fragmento.
        al_elegir_en_mapa(st.session_state, st.session_state.get(clave))

    st.pydeck_chart(
        construir_deck(trenes, incidencias, umbral, vista, tren_id),
        key=clave,
        on_select=_al_elegir,
        selection_mode="single-object",
    )

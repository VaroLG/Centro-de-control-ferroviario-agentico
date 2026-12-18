"""Tablas de la pestaña: retrasos (con selección de fila) e incidencias activas (diseño 5.7, D16)."""

from collections.abc import MutableMapping, Sequence
from typing import Any

import pandas as pd
import streamlit as st

from ccf.api.esquemas import IncidenciaSalida, TrenSalida
from ccf.ui.estado import seleccionar_tren
from ccf.ui.vistas.alertas import fecha_hora_local
from ccf.ui.vistas.panel_tren import SIN_DATO


def ordenar_por_retraso(trenes: Sequence[TrenSalida]) -> list[TrenSalida]:
    """De más a menos retraso; los trenes sin dato de retraso, al final."""
    # La clave es una tupla: primero "¿no tiene dato?" (False va antes que True) y luego el retraso en negativo.
    return sorted(trenes, key=lambda t: (t.retraso_min is None, -(t.retraso_min or 0)))


def al_elegir_fila(estado: MutableMapping[str, Any], evento: Any, ids_en_pantalla: Sequence[str]) -> None:
    """Selecciona el tren de la fila pulsada (función pura, sin Streamlit).

    El evento de `st.dataframe` trae los NÚMEROS de fila (`selection.rows`); `ids_en_pantalla` es la lista
    de ids en el mismo orden en que se dibujó la tabla. Una fila fuera de rango (la tabla cambió en un
    refresco) o sin selección no cambia nada.
    """
    try:
        filas = evento["selection"]["rows"]
    except (KeyError, TypeError):
        return
    if filas and 0 <= filas[0] < len(ids_en_pantalla):
        seleccionar_tren(estado, ids_en_pantalla[filas[0]])


def tabla_retrasos(trenes: Sequence[TrenSalida], *, clave: str = "tabla_retrasos") -> None:
    """Tabla de trenes por retraso; pulsar una fila elige ese tren (igual que pulsarlo en el mapa)."""
    ordenados = ordenar_por_retraso(trenes)
    ids = [t.id for t in ordenados]
    tabla = pd.DataFrame(
        {
            "Código": [t.codigo_tren for t in ordenados],
            "Línea": [t.linea or t.producto for t in ordenados],
            "Origen → destino": [
                f"{t.origen_nombre or t.origen_codigo} → {t.destino_nombre or SIN_DATO}" for t in ordenados
            ],
            # "Int64" (con I mayúscula) es el entero de pandas que admite huecos: sin él, un None convertiría
            # toda la columna a decimales con NaN ("12.0", "nan"). Así se ve "12" y la celda vacía.
            "Retraso (min)": pd.array([t.retraso_min for t in ordenados], dtype="Int64"),
            "Próxima estación": [t.proxima_estacion_nombre or "" for t in ordenados],
        }
    )

    def _al_elegir() -> None:
        # Sin argumentos, como todos los callbacks de widget: el evento está en `session_state[clave]`.
        al_elegir_fila(st.session_state, st.session_state.get(clave), ids)

    st.dataframe(
        tabla,
        hide_index=True,
        height=250,  # unas 6 filas (fase 11): la tabla larga empujaba la zona de alertas fuera de la pantalla
        key=clave,
        on_select=_al_elegir,
        selection_mode="single-row",
    )


def tabla_incidencias(incidencias: Sequence[IncidenciaSalida]) -> None:
    """Tabla de incidencias activas, con la fuente original como atribución."""
    tabla = pd.DataFrame(
        {
            "Nivel": [i.nivel for i in incidencias],
            "Título": [i.titulo for i in incidencias],
            "Líneas": [", ".join(i.lineas) for i in incidencias],
            # Hora de Madrid, igual que el panel y las alertas (el dato llega en UTC).
            "Desde": [fecha_hora_local(i.inicio or i.primera_vez_vista) for i in incidencias],
            "Fuente": [i.fuente_original for i in incidencias],
        }
    )
    st.dataframe(tabla, hide_index=True)

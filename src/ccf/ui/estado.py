"""Selección compartida del panel: pestaña, núcleo, tren y alerta elegidos.

Streamlit vuelve a ejecutar el script entero en cada interacción; lo único que sobrevive entre
ejecuciones es `st.session_state`, un diccionario. El mapa, las alertas y (fase 7) el chat leen y
escriben aquí para que elegir un tren en uno se refleje en los demás.

Las funciones trabajan con cualquier `MutableMapping`, así que se prueban con un `dict` normal y no
hace falta importar Streamlit.
"""

from collections.abc import MutableMapping
from typing import Any

PESTANA_LD = "LD/MD"
PESTANA_CERCANIAS = "Cercanías"

CLAVE_PESTANA = "pestana"
CLAVE_NUCLEO = "nucleo"  # el núcleo elegido: lo escriben el selector (vía espejo) y el salto desde las alertas
CLAVE_SELECTOR_NUCLEO = "_selector_nucleo"  # key del selectbox; es un espejo desechable de CLAVE_NUCLEO
CLAVE_VISTA_MAPA = "_vista_mapa"  # (clave del mapa, Vista) con el encuadre ya calculado (ver pestana.py)
CLAVE_TREN = "tren_id"
CLAVE_ALERTA = "alerta_id"
CLAVE_API = "clave_api"  # la clave de la API vive solo aquí, en memoria (D20)
CLAVE_CONVERSACION = "conversacion_id"  # id de la conversación del chat (también va en la URL: ?conversacion=)
CLAVE_TURNOS = "turnos_chat"  # turnos ya pintados (list[TurnoSalida]): se cargan una vez y crecen con cada respuesta

# Los ids de tren son '{segmento}-{codigo}-{fecha}': el prefijo dice a qué pestaña pertenece.
_PREFIJO_CERCANIAS = "cercanias-"


def inicializar(estado: MutableMapping[str, Any]) -> None:
    """Pone los valores iniciales sin pisar los que ya existan (con `setdefault`).

    Se llama al principio de cada ejecución del script: la primera vez crea las claves; las siguientes
    no hace nada, así la selección del usuario no se pierde.
    """
    estado.setdefault(CLAVE_PESTANA, PESTANA_LD)
    estado.setdefault(CLAVE_NUCLEO, None)
    estado.setdefault(CLAVE_TREN, None)
    estado.setdefault(CLAVE_ALERTA, None)
    estado.setdefault(CLAVE_API, None)


def pestana_de(tren_id: str) -> str:
    """Pestaña a la que pertenece un tren, deducida del prefijo de su id."""
    return PESTANA_CERCANIAS if tren_id.startswith(_PREFIJO_CERCANIAS) else PESTANA_LD


def seleccionar_tren(estado: MutableMapping[str, Any], tren_id: str, nucleo: str | None = None) -> None:
    """Selecciona un tren y lleva el panel a su pestaña.

    Un tren de larga distancia no tiene núcleo, así que no se toca el que hubiera. En Cercanías el
    núcleo solo se cambia si se da uno (si no, se conserva el filtro actual).
    """
    pestana = pestana_de(tren_id)
    estado[CLAVE_PESTANA] = pestana
    estado[CLAVE_TREN] = tren_id
    if pestana == PESTANA_CERCANIAS and nucleo is not None:
        estado[CLAVE_NUCLEO] = nucleo


def quitar_tren(estado: MutableMapping[str, Any]) -> None:
    """Deja de haber un tren seleccionado."""
    estado[CLAVE_TREN] = None

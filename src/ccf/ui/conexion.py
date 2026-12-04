"""Cliente de la API compartido por todas las vistas del panel.

Streamlit vuelve a ejecutar el script entero en cada interacción y cada 10 s por el refresco. Si
cada ejecución creara un `ClienteAPI` nuevo, se abriría una conexión HTTP nueva cada vez. Por eso el
cliente se guarda con `st.cache_resource`: un decorador que ejecuta la función UNA vez y devuelve
siempre el mismo objeto (a diferencia de `st.cache_data`, que copia el resultado y sirve para datos).
Es el sitio adecuado para recursos "vivos" como conexiones (D6).
"""

import streamlit as st

from ccf.cliente_api import ClienteAPI
from ccf.config import ui_refresco_s

# Clave de `session_state` donde los tests dejan un cliente falso. Nunca la escribe la app.
CLAVE_CLIENTE_INYECTADO = "_cliente_api"


# Cada cuántos segundos se refrescan los fragmentos de datos (salud, pestañas). `max(1.0, ...)`: si alguien
# pone CCF_UI_REFRESCO_S=0 (o negativo), un fragmento se re-ejecutaría sin pausa y saturaría la API; con
# 1 s como mínimo el peor caso sigue siendo razonable.
REFRESCO_S = max(1.0, ui_refresco_s())


@st.cache_resource
def _cliente_compartido() -> ClienteAPI:
    """Un único `ClienteAPI` para todo el proceso (usa `CCF_API_URL`)."""
    return ClienteAPI()


def obtener_cliente() -> ClienteAPI:
    """Devuelve el cliente inyectado (tests) o, si no lo hay, el compartido."""
    inyectado = st.session_state.get(CLAVE_CLIENTE_INYECTADO)
    return inyectado if inyectado is not None else _cliente_compartido()

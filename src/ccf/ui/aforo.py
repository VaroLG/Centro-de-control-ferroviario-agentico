"""Aforo del panel: cuántas visitas se atienden a la vez cuando está publicado en internet (ADR 0015).

Streamlit dibuja el panel de TODOS los visitantes en un solo proceso, que usa un núcleo. Si entra más gente de la
que ese núcleo puede refrescar, no falla para los últimos: se atasca para todos. Con aforo, los que ya están
dentro siguen viendo el panel fluido y al resto se le pide que vuelva en unos minutos.

"Sesión" en Streamlit = una pestaña del navegador conectada. `cache_resource(scope="session")` guarda un valor por
sesión y llama a `on_release` cuando la sesión termina: justo un sitio que se ocupa al entrar y se libera al salir.
"""

from collections import Counter
from threading import Lock

import streamlit as st

from ccf.config import ui_max_sesiones

# Pestañas por IP. Detrás de una misma IP puede haber varias personas (una casa, una oficina): por eso no es 1.
MAX_POR_IP = 5

_dentro: Counter[str | None] = Counter()  # IP -> pestañas abiertas (None = IP desconocida)
_cerrojo = Lock()  # cada sesión corre en su hilo: sin cerrojo, dos podrían ocupar el último sitio a la vez


class PanelLleno(Exception):
    """No queda sitio, en total o para esa IP."""


def entrar(ip: str | None, maximo: int) -> str | None:
    """Ocupa un sitio y devuelve la IP (lo que `salir` necesita para liberarlo)."""
    with _cerrojo:
        if _dentro.total() >= maximo or (ip and _dentro[ip] >= MAX_POR_IP):
            raise PanelLleno
        _dentro[ip] += 1
    return ip


def salir(ip: str | None) -> None:
    with _cerrojo:
        _dentro[ip] -= 1
        if _dentro[ip] <= 0:
            del _dentro[ip]  # si no, el contador guardaría para siempre todas las IP que han pasado


# Si `entrar` lanza PanelLleno, Streamlit no guarda nada: al recargar la página se vuelve a intentar.
@st.cache_resource(scope="session", on_release=salir, show_spinner=False)
def _sitio(maximo: int) -> str | None:
    # Cloudflare pone la IP real del visitante en esta cabecera; sin Cloudflare delante (en local) no está.
    return entrar(st.context.headers.get("Cf-Connecting-Ip"), maximo)


def comprobar_aforo() -> None:
    """Si el panel está lleno, lo dice y corta la página ahí. Sin CCF_UI_MAX_SESIONES no hay límite."""
    maximo = ui_max_sesiones()
    if not maximo:
        return
    try:
        _sitio(maximo)
    except PanelLleno:
        st.warning("El panel está lleno ahora mismo. Vuelve a cargar la página en unos minutos.")
        st.stop()

"""Punto de entrada de `uv run ccf-ui`: arranca el panel Streamlit (src/ccf/ui/app.py).

Streamlit se ejecuta con su propia orden, `streamlit run <script>`: no se importa el script como un
módulo, sino que Streamlit lo vuelve a ejecutar entero en cada interacción del usuario. Este lanzador
solo evita tener que recordar esa orden y la ruta del script, y carga antes el `.env` (igual que `ccf-api`).
"""

import os
import sys
from pathlib import Path

from ccf.config import cargar_env

# Ruta del script de la UI, calculada respecto a este fichero: funciona desde cualquier directorio.
RUTA_APP = Path(__file__).resolve().parent / "app.py"

# Aspecto de la UI (fase 11). Streamlit lee cualquier opción de su configuración de una variable STREAMLIT_*
# (`theme.primaryColor` -> STREAMLIT_THEME_PRIMARY_COLOR). Se ponen aquí y no en un .streamlit/config.toml
# porque ese archivo solo se lee desde el directorio de trabajo, y así valen igual en local que en Docker.
# - Tema oscuro fijo: un centro de control se mira muchas horas, y el mapa base oscuro hace resaltar los trenes.
# - Acento azul: el rojo por defecto de Streamlit (pestaña activa, botones) se confundía con "retraso grave".
# - Barra de herramientas mínima: quita el botón "Deploy", que no pinta nada en un panel de operación.
ASPECTO = {
    "STREAMLIT_THEME_BASE": "dark",
    "STREAMLIT_THEME_PRIMARY_COLOR": "#4C8BF5",
    "STREAMLIT_CLIENT_TOOLBAR_MODE": "minimal",
}


def main() -> None:
    """Punto de entrada de `uv run ccf-ui`; los argumentos extra pasan tal cual a Streamlit.

    Ejemplo: `uv run ccf-ui --server.port 8600`.
    """
    cargar_env()  # .env -> variables de entorno (CCF_API_URL, CCF_UI_REFRESCO_S) antes de arrancar
    for variable, valor in ASPECTO.items():
        os.environ.setdefault(variable, valor)  # setdefault: si alguien la fija en el .env o el compose, manda esa
    # Se importa aquí y no arriba: streamlit es un extra opcional (`ui`); así importar este módulo
    # (por ejemplo en los tests o con `ccf-api`) no exige tenerlo instalado.
    from streamlit.web import cli as streamlit_cli

    # `main` de Streamlit es una orden de `click` que lee sys.argv; se lo preparamos como si el usuario
    # hubiera escrito `streamlit run <app.py> <argumentos extra>`.
    sys.argv = ["streamlit", "run", str(RUTA_APP), *sys.argv[1:]]
    streamlit_cli.main()


if __name__ == "__main__":
    main()

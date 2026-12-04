"""Punto de entrada de `uv run ccf-ui`: arranca el panel Streamlit (src/ccf/ui/app.py).

Streamlit se ejecuta con su propia orden, `streamlit run <script>`: no se importa el script como un
módulo, sino que Streamlit lo vuelve a ejecutar entero en cada interacción del usuario. Este lanzador
solo evita tener que recordar esa orden y la ruta del script, y carga antes el `.env` (igual que `ccf-api`).
"""

import sys
from pathlib import Path

from ccf.config import cargar_env

# Ruta del script de la UI, calculada respecto a este fichero: funciona desde cualquier directorio.
RUTA_APP = Path(__file__).resolve().parent / "app.py"


def main() -> None:
    """Punto de entrada de `uv run ccf-ui`; los argumentos extra pasan tal cual a Streamlit.

    Ejemplo: `uv run ccf-ui --server.port 8600`.
    """
    cargar_env()  # .env -> variables de entorno (CCF_API_URL, CCF_UI_REFRESCO_S) antes de arrancar
    # Se importa aquí y no arriba: streamlit es un extra opcional (`ui`); así importar este módulo
    # (por ejemplo en los tests o con `ccf-api`) no exige tenerlo instalado.
    from streamlit.web import cli as streamlit_cli

    # `main` de Streamlit es una orden de `click` que lee sys.argv; se lo preparamos como si el usuario
    # hubiera escrito `streamlit run <app.py> <argumentos extra>`.
    sys.argv = ["streamlit", "run", str(RUTA_APP), *sys.argv[1:]]
    streamlit_cli.main()


if __name__ == "__main__":
    main()

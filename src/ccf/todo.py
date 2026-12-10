"""Punto de entrada de `uv run ccf-todo`: sondeo, API y UI con un solo comando (2026-12-10).

Cómo funciona:
- Arranca los tres como procesos hijos con el MISMO Python del entorno (`python -m <módulo>`), así no depende de
  que `ccf-sondeo`, `ccf-api` y `ccf-ui` estén en el PATH. Cada uno carga el `.env` por su cuenta, como siempre.
- Sus logs salen mezclados en esta terminal (heredan la salida); cada línea JSON lleva su `modulo`.
- Ctrl+C: la terminal se lo manda también a los hijos (en Windows y en Linux) y se paran solos; aquí se espera a
  que acaben y, si alguno no lo hace en ESPERA_AL_PARAR_S, se mata.
- Si uno se cae (p. ej. la API sin una migración aplicada: comprobar_esquema), se avisa de cuál y se paran los
  demás: una UI hablando con una API muerta, o un sondeo sin nadie que lo mire, solo confunde.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import time
from collections.abc import Callable

from ccf.config import api_url, cargar_env
from ccf.observability.logs import configurar_logging

log = logging.getLogger(__name__)

PROCESOS: dict[str, list[str]] = {
    "sondeo": [sys.executable, "-m", "ccf.ingestion.bucle"],
    "api": [sys.executable, "-m", "ccf.api.app"],
    "ui": [sys.executable, "-m", "ccf.ui.lanzador"],
}
ESPERA_AL_PARAR_S = 10


def _parar(procesos: dict[str, subprocess.Popen]) -> None:
    for p in procesos.values():
        if p.poll() is None:
            p.terminate()  # Linux: SIGTERM (uvicorn y Streamlit cierran limpios); Windows: lo termina sin más
    for p in procesos.values():
        try:
            p.wait(ESPERA_AL_PARAR_S)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def supervisar(
    comandos: dict[str, list[str]],
    lanzar: Callable[[list[str]], subprocess.Popen] = subprocess.Popen,
    intervalo: float = 0.5,
) -> int:
    """Lanza los procesos y espera. Devuelve el código del primero que acabe (0 si se paró con Ctrl+C)."""
    procesos = {nombre: lanzar(comando) for nombre, comando in comandos.items()}
    try:
        while True:
            for nombre, p in procesos.items():
                if p.poll() is not None:
                    log.error(
                        "%s terminó con código %s: se paran los demás", nombre, p.returncode,
                        extra={"evento": "proceso_terminado", "proceso": nombre, "codigo": p.returncode},
                    )
                    return p.returncode
            time.sleep(intervalo)
    except KeyboardInterrupt:  # Ctrl+C: lo ha pedido el usuario, no es un error
        return 0
    finally:  # en los dos casos: que no quede ningún proceso suelto
        _parar(procesos)


def main() -> None:
    """Punto de entrada de `uv run ccf-todo`."""
    cargar_env()  # solo para mostrar la dirección de la API; los hijos lo cargan por su cuenta
    configurar_logging()
    log.info(
        "arrancando sondeo, API (%s) y UI (http://localhost:8501); Ctrl+C para todo", api_url(),
        extra={"evento": "inicio_todo"},
    )
    sys.exit(supervisar(PROCESOS))


if __name__ == "__main__":
    main()

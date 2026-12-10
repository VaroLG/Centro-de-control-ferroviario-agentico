"""Punto de entrada de `uv run ccf-todo`: sondeo, API y UI con un solo comando (2026-12-10).

Cómo funciona:
- Arranca los tres como procesos hijos con el MISMO Python del entorno (`python -m <módulo>`), así no depende de
  que `ccf-sondeo`, `ccf-api` y `ccf-ui` estén en el PATH. Cada uno carga el `.env` por su cuenta, como siempre.
- Sus logs salen mezclados en esta terminal y, además, en data/logs/ccf-AAAA-MM-DD.log (fuera de git): una línea
  JSON por línea de salida, {"proceso": ..., "linea": ...}. Se copia TODA la salida, no solo el logging del proyecto:
  así quedan también un 429 o una traza de error (2026-12-11: el 429 de Radar y dos sondeos a la vez no quedaron en
  ningún sitio).
- Ctrl+C: la terminal se lo manda también a los hijos (en Windows y en Linux) y se paran solos; aquí se espera a
  que acaben y, si alguno no lo hace en ESPERA_AL_PARAR_S, se mata.
- Si uno se cae (p. ej. la API sin una migración aplicada: comprobar_esquema), se avisa de cuál y se paran los
  demás: una UI hablando con una API muerta, o un sondeo sin nadie que lo mire, solo confunde.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import IO

from ccf.config import api_url, cargar_env
from ccf.observability.logs import configurar_logging

log = logging.getLogger(__name__)

PROCESOS: dict[str, list[str]] = {
    "sondeo": [sys.executable, "-m", "ccf.ingestion.bucle"],
    "api": [sys.executable, "-m", "ccf.api.app"],
    "ui": [sys.executable, "-m", "ccf.ui.lanzador"],
}
ESPERA_AL_PARAR_S = 10
CARPETA_LOGS = Path("data/logs")
_escribiendo = threading.Lock()  # tres hilos escriben en el mismo archivo: una línea entera cada vez


def _lanzar(comando: list[str]) -> subprocess.Popen:
    """Hijo con su salida (y sus errores) en una tubería, para copiarla a la consola y al log."""
    # PYTHONUNBUFFERED: sin él, con la salida en una tubería, Python la guarda en bloques y llega con retraso.
    entorno = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.Popen(
        comando, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        env=entorno,
    )


def _copiar_salida(nombre: str, salida: IO[str], carpeta: Path) -> None:
    """Cada línea del hijo, a la consola y al log del día. Acaba sola cuando el hijo cierra su salida."""
    carpeta.mkdir(parents=True, exist_ok=True)
    for linea in salida:
        texto = linea.rstrip("\n")
        with _escribiendo:
            print(texto, flush=True)
            # El nombre del archivo se calcula en cada línea: pasada la medianoche, empieza el del día siguiente.
            with (carpeta / f"ccf-{date.today():%Y-%m-%d}.log").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"proceso": nombre, "linea": texto}, ensure_ascii=False) + "\n")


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
    lanzar: Callable[[list[str]], subprocess.Popen] = _lanzar,
    intervalo: float = 0.5,
    carpeta_logs: Path = CARPETA_LOGS,
) -> int:
    """Lanza los procesos y espera. Devuelve el código del primero que acabe (0 si se paró con Ctrl+C)."""
    procesos = {nombre: lanzar(comando) for nombre, comando in comandos.items()}
    copias = [  # un hilo por proceso con tubería (un `lanzar` sin ella, como en un test, no lo necesita)
        threading.Thread(target=_copiar_salida, args=(nombre, p.stdout, carpeta_logs), daemon=True)
        for nombre, p in procesos.items() if p.stdout is not None
    ]
    for hilo in copias:
        hilo.start()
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
        for hilo in copias:
            hilo.join(timeout=2)  # lo último que escribieron (p. ej. el motivo de la caída), que no se pierda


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

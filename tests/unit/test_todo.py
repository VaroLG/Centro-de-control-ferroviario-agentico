"""Tests de `uv run ccf-todo` (src/ccf/todo.py): sondeo, API y UI con un solo comando; si cae uno, se paran todos."""

import importlib.util
import json
import subprocess
import sys
import time

from ccf.todo import PROCESOS, supervisar

DORMIR = [sys.executable, "-c", "import time; time.sleep(60)"]  # un proceso que no acaba solo


def test_si_cae_uno_se_paran_los_demas_y_devuelve_su_codigo():
    lanzados: list[subprocess.Popen] = []

    def lanzar(comando):  # Popen de verdad, pero apuntando cada proceso para comprobar que se paró
        proceso = subprocess.Popen(comando)
        lanzados.append(proceso)
        return proceso

    inicio = time.monotonic()
    codigo = supervisar(
        {"sondeo": DORMIR, "api": [sys.executable, "-c", "raise SystemExit(3)"], "ui": DORMIR},
        lanzar=lanzar, intervalo=0.05,
    )
    assert codigo == 3  # el de la API, la que cayó
    assert len(lanzados) == 3 and all(p.poll() is not None for p in lanzados)  # nadie se queda corriendo
    assert time.monotonic() - inicio < 15  # no esperó a que los otros acabaran solos (60 s)


def test_la_salida_de_cada_proceso_va_tambien_al_log_del_dia(tmp_path):
    # Los logs solo salían por la consola: el 429 de Radar y los dos sondeos a la vez no quedaron en ningún sitio.
    habla = [sys.executable, "-c", "print('vuelta con acentos: Ávila'); raise SystemExit(0)"]
    assert supervisar({"sondeo": habla, "ui": DORMIR}, intervalo=0.05, carpeta_logs=tmp_path) == 0
    (archivo,) = tmp_path.glob("ccf-*.log")
    lineas = [json.loads(linea) for linea in archivo.read_text(encoding="utf-8").splitlines()]
    assert {"proceso": "sondeo", "linea": "vuelta con acentos: Ávila"} in lineas


def test_lanza_los_tres_modulos_con_el_python_del_entorno():
    assert set(PROCESOS) == {"sondeo", "api", "ui"}
    for comando in PROCESOS.values():
        assert comando[:2] == [sys.executable, "-m"]  # no depende de que ccf-sondeo… estén en el PATH
        assert importlib.util.find_spec(comando[2]) is not None  # el módulo existe (una errata rompería aquí)

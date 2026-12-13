"""Tests de lo que entra en las imágenes de Docker (fase 9): .dockerignore y el torch de CPU del pyproject.

Docker no deja ver qué metió en una imagen hasta que ya está construida (y quizá subida a un registro). Estos
tests protegen lo que no debe colarse nunca:
- secretos (.env) y bases con datos (data/*.db);
- los textos de Renfe, Ouigo e Iryo, que no permiten redistribución (data/knowledge_base/README.md);
- y que en Linux torch salga de la rueda de CPU (la de PyPI arrastra varios GB de CUDA que aquí no se usan).
"""

import tomllib
from fnmatch import fnmatch
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]


def _reglas_dockerignore() -> list[str]:
    """Líneas útiles del .dockerignore (sin comentarios ni vacías), en orden."""
    lineas = (RAIZ / ".dockerignore").read_text(encoding="utf-8").splitlines()
    return [linea.strip() for linea in lineas if linea.strip() and not linea.strip().startswith("#")]


def _entra_en_la_imagen(ruta: str, reglas: list[str]) -> bool:
    """Imita cómo decide Docker si un archivo entra en el contexto de construcción.

    Reglas de Docker: cada patrón excluye lo que casa con él (y todo lo que cuelga, si es una carpeta); un
    patrón con "!" delante lo vuelve a incluir; si casan varios, MANDA EL ÚLTIMO. Es una aproximación con
    fnmatch (su "*" también cruza "/"), suficiente para las reglas sencillas que usamos.
    """
    entra = True  # sin ninguna regla, Docker lo manda todo
    for regla in reglas:
        incluye = regla.startswith("!")
        patron = regla.removeprefix("!").rstrip("/")
        if fnmatch(ruta, patron) or ruta.startswith(patron + "/"):
            entra = incluye
    return entra


@pytest.mark.parametrize("ruta", [
    "pyproject.toml", "uv.lock", "README.md",  # README.md: lo pide el pyproject (readme) al instalar el paquete
    "alembic.ini", "migraciones/env.py", "src/ccf/api/app.py",
    "data/knowledge_base/siglas.yaml", "data/estaciones_alias.json",  # los lee la API en marcha
])
def test_entra_lo_que_necesitan_los_contenedores(ruta):
    assert _entra_en_la_imagen(ruta, _reglas_dockerignore())


@pytest.mark.parametrize("ruta", [
    ".env",  # secretos: llegan al contenedor por env_file al arrancar, nunca dentro de la imagen
    "data/ccf.db", "data/ccf.db-wal", "data/conversaciones.db",  # datos: van en volúmenes
    "data/knowledge_base/renfe/condiciones.pdf",  # no se pueden redistribuir: ccf-indexar los monta
    "data/knowledge_base/ouigo/condiciones.pdf",
    "data/knowledge_base/iryo/condiciones.pdf",
    "data/vectorstore/collection/x", "data/raw/opendata/x.csv", "data/logs/ccf.log",
    ".venv/bin/python", ".git/config", "tests/unit/test_docker.py", "notebooks/02.ipynb",
])
def test_no_entra_lo_secreto_ni_lo_que_no_se_puede_redistribuir(ruta):
    assert not _entra_en_la_imagen(ruta, _reglas_dockerignore())


def test_torch_de_cpu_en_linux():
    """En Linux (las imágenes), torch sale del índice de CPU de PyTorch; en Windows sigue el de PyPI (ya es CPU)."""
    pyproject = tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))
    uv = pyproject["tool"]["uv"]
    indices = {indice["name"]: indice for indice in uv["index"]}
    (fuente,) = uv["sources"]["torch"]
    assert indices[fuente["index"]]["url"] == "https://download.pytorch.org/whl/cpu"
    assert indices[fuente["index"]]["explicit"] is True  # solo torch sale de ahí; el resto, de PyPI
    assert fuente["marker"] == "sys_platform == 'linux'"

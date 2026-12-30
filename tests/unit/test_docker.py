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


# --- docker-compose.yml de la raíz (fase 9, paso 2) ---------------------------------------------------------------

def _compose(ruta: str = "docker-compose.yml") -> dict:
    yaml = pytest.importorskip("yaml")  # PyYAML viene con el extra `rag` (la CI lo instala)
    return yaml.safe_load((RAIZ / ruta).read_text(encoding="utf-8"))


@pytest.mark.parametrize("ruta", ["docker-compose.yml", "monitoring/docker-compose.yml"])
def test_los_puertos_solo_escuchan_en_este_ordenador(ruta):
    """"127.0.0.1:8000:8000" abre el puerto solo para este equipo; "8000:8000" lo abriría a toda la red local."""
    for nombre, servicio in _compose(ruta)["services"].items():
        for puerto in servicio.get("ports", []):
            assert str(puerto).startswith("127.0.0.1:"), f"{nombre}: {puerto}"


def test_cada_servicio_construye_una_etapa_que_existe_en_el_dockerfile():
    dockerfile = (RAIZ / "docker" / "Dockerfile").read_text(encoding="utf-8")
    etapas = {linea.split()[-1] for linea in dockerfile.splitlines() if linea.startswith("FROM ") and " AS " in linea}
    construidos = {n: s["build"] for n, s in _compose()["services"].items() if "build" in s}
    assert {"migraciones", "sondeo", "api", "ui"} <= construidos.keys()
    for nombre, build in construidos.items():
        assert build["dockerfile"] == "docker/Dockerfile", nombre
        assert build["target"] in etapas, nombre
        # `docker compose pull` descarga `image`: tiene que ser la de la misma etapa que construye `build`.
        assert _compose()["services"][nombre]["image"] == (
            f"ghcr.io/varolg/ccf-{build['target']}:${{CCF_VERSION:-latest}}"  # la misma versión en todos los servicios
        ), nombre


def test_la_api_lee_los_modelos_que_descarga_el_servicio_modelos():
    """`modelos` escribe en hf-modelos y la API lee ese MISMO volumen, sin poder escribir (solo lectura)."""
    servicios = _compose()["services"]
    assert "hf-modelos:/hf" in servicios["modelos"]["volumes"]
    assert "hf-modelos:/hf:ro" in servicios["api"]["volumes"]
    assert "modelos" not in servicios["api"].get("depends_on", {})  # la API arranca sin esperar la descarga


def test_la_api_espera_a_que_qdrant_acepte_conexiones():
    servicios = _compose()["services"]
    assert "healthcheck" in servicios["qdrant"]
    assert servicios["api"]["depends_on"]["qdrant"]["condition"] == "service_healthy"


def test_grafana_arranca_sin_contrasena_pero_nunca_con_la_de_serie():
    """Sin `:?` (bloqueaba todo Compose si faltaba la variable) y con contraseña al azar si no se da."""
    grafana = _compose("monitoring/docker-compose.yml")["services"]["grafana"]
    assert ":?" not in grafana["environment"]["GF_SECURITY_ADMIN_PASSWORD"]
    assert "/dev/urandom" in " ".join(grafana["entrypoint"])


def test_sondeo_migraciones_y_api_comparten_la_misma_base():
    """El sondeo escribe, las migraciones crean las tablas y la API lee: si apuntaran a bases distintas, la API
    serviría una base vacía sin dar ningún error."""
    servicios = _compose()["services"]
    urls = {n: servicios[n]["environment"]["DATABASE_URL"] for n in ("migraciones", "sondeo", "api")}
    assert len(set(urls.values())) == 1, urls
    (url,) = set(urls.values())
    carpeta = url.removeprefix("sqlite:///").rsplit("/", 1)[0]  # sqlite:////datos/ccf.db -> /datos
    for nombre in urls:
        assert f"datos:{carpeta}" in servicios[nombre]["volumes"], nombre  # el MISMO volumen con nombre


def test_la_ficha_del_indice_rag_vive_en_el_volumen_de_la_api():
    """`ccf-indexar` (un `run` del servicio api) escribe la ficha del índice (indice.json) en VECTORSTORE_RUTA y la
    API la lee antes de cada búsqueda. Tiene que estar en el volumen: dentro de la imagen no se puede escribir (es de
    root) y, aunque se pudiera, el contenedor de usar y tirar del indexado se lleva sus cambios al borrarse
    (2026-12-14: PermissionError 'data/vectorstore' tras 21 min de embeddings)."""
    api = _compose()["services"]["api"]
    ruta = api["environment"]["VECTORSTORE_RUTA"]
    assert any(ruta.startswith(m.split(":")[1] + "/") for m in api["volumes"] if m.startswith("datos:")), ruta

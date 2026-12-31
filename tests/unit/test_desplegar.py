"""scripts/desplegar.sh con un `docker` y un `curl` falsos: qué hace con una versión nueva, repetida o que falla."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "desplegar.sh"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="el script es para el servidor (Linux)")

# Apunta cada llamada en $REGISTRO. `inspect` contesta con el commit "aprobado"; `up` falla si se le pide.
DOCKER_FALSO = """#!/bin/bash
echo "$CCF_VERSION docker $*" >> "$REGISTRO"
case "$*" in
  "image inspect"*) echo "$APROBADO" ;;
  *" up -d "*) exit "${FALLA_UP:-0}" ;;
esac
"""


def _git(carpeta: Path, *args: str) -> str:
    identidad = ["-c", "user.name=t", "-c", "user.email=t@t"]
    return subprocess.run(["git", *identidad, *args], cwd=carpeta, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def servidor(tmp_path):
    """Un "GitHub" con dos commits y el clon del servidor. Devuelve (clon, commits, desplegar)."""
    github, clon, bin_falso = tmp_path / "github", tmp_path / "clon", tmp_path / "bin"
    (github / "scripts").mkdir(parents=True)
    (github / "scripts" / "desplegar.sh").write_bytes(SCRIPT.read_bytes())
    _git(github, "init", "-q")
    commits = []
    for version in ("uno", "dos"):
        (github / "docker-compose.yml").write_text(version)
        _git(github, "add", ".")
        _git(github, "commit", "-qm", version)
        commits.append(_git(github, "rev-parse", "HEAD"))
    _git(tmp_path, "clone", "-q", str(github), str(clon))

    bin_falso.mkdir()
    for nombre, texto in {"docker": DOCKER_FALSO, "curl": "#!/bin/bash\nexit 0\n"}.items():
        (bin_falso / nombre).write_text(texto)
        (bin_falso / nombre).chmod(0o755)
    registro = tmp_path / "registro"

    def desplegar(aprobado: str, **entorno: str) -> tuple[int, str]:
        registro.write_text("")
        env = {**os.environ, "PATH": f"{bin_falso}:{os.environ['PATH']}", "REGISTRO": str(registro), "APROBADO": aprobado}
        fin = subprocess.run(["bash", "scripts/desplegar.sh"], cwd=clon, env=env | entorno, capture_output=True)
        return fin.returncode, registro.read_text()

    return clon, commits, desplegar


def test_despliega_el_commit_aprobado_y_no_el_ultimo(servidor):
    clon, (uno, _dos), desplegar = servidor
    codigo, llamadas = desplegar(uno)
    assert codigo == 0
    assert (clon / "docker-compose.yml").read_text() == "uno"  # los archivos de Compose son los de ese commit...
    assert f"sha-{uno[:7]} docker compose -f docker-compose.yml -f docker-compose.publico.yml up -d sondeo ui tunel" in llamadas  # ...y las imágenes


def test_si_ya_esta_desplegado_no_toca_nada(servidor):
    _clon, (_uno, dos), desplegar = servidor
    desplegar(dos)
    codigo, llamadas = desplegar(dos)
    assert codigo == 0
    assert "compose" not in llamadas


def test_si_falla_lo_reintenta_la_proxima_vez(servidor):
    _clon, (_uno, dos), desplegar = servidor
    assert desplegar(dos, FALLA_UP="1")[0] != 0
    codigo, llamadas = desplegar(dos)
    assert codigo == 0
    assert " up -d " in llamadas


def test_sin_un_commit_valido_no_despliega(servidor):
    _clon, _commits, desplegar = servidor
    codigo, llamadas = desplegar("")
    assert codigo != 0
    assert "compose" not in llamadas

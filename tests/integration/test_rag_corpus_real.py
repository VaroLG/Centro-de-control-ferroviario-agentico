"""Prueba de los cargadores y el troceado con los 7 documentos REALES (diseno_rag R11, R13).

Marcada `lento` y saltada si faltan los archivos: los de Renfe, Ouigo e Iryo solo existen en local
(licencia), así que en la CI no se ejecuta. Comprueba lo que los tests unitarios no pueden: que cada
documento real da secciones, que los ids son únicos y que las referencias del YAML de evaluación existen.
"""

import re
from pathlib import Path

import pytest

from ccf.rag.cargadores import cargar_documento
from ccf.rag.catalogo import CARPETA_KNOWLEDGE_BASE, DOCUMENTOS
from ccf.rag.troceado import TAMANO_MAXIMO, trocear

pytestmark = pytest.mark.lento
RAIZ = Path(__file__).resolve().parents[2]
YAML = RAIZ / "data" / "evaluacion" / "preguntas_rag.yaml"


def _referencias(doc: str) -> set[str]:
    # Lectura simple con una expresión regular: basta para las referencias {doc: x, seccion: "y"}.
    return set(re.findall(rf'doc: {doc}, seccion: "([^"]+)"', YAML.read_text(encoding="utf-8")))


@pytest.mark.parametrize("clave", list(DOCUMENTOS))
def test_documento_real(clave):
    ficha = DOCUMENTOS[clave]
    archivo = RAIZ / CARPETA_KNOWLEDGE_BASE / ficha.archivo
    if not archivo.exists():
        pytest.skip(f"{ficha.archivo} no está (solo en local)")
    pytest.importorskip("pypdf")
    secciones = cargar_documento(ficha, RAIZ / CARPETA_KNOWLEDGE_BASE)
    assert len(secciones) >= 10
    ids = [s.seccion for s in secciones]
    assert len(ids) == len(set(ids)), "identificadores de sección repetidos"

    fragmentos = trocear(secciones, ficha)
    assert all(len(f.texto) <= TAMANO_MAXIMO for f in fragmentos)
    assert len({f.id for f in fragmentos}) == len(fragmentos)

    # Toda referencia del YAML de evaluación tiene que ser una sección real (ids alineados el 2026-12-04, R9).
    assert sorted(_referencias(clave) - set(ids)) == []

"""Cargadores del RAG: uno por formato (docs/diseno_rag.md R3, R10). Cada uno lee un archivo y devuelve
la lista de `Seccion` del documento, en orden de lectura y sin cortar por tamaño (eso es troceado.py).

- `boe_xml`: XML de legislación consolidada del BOE (RCF, LSF).
- `pdf_numerado`: PDF con apartados numerados (UE, Renfe condiciones, Ouigo, Iryo).
- `renfe_html`: web del compromiso de puntualidad de Renfe (desplegables).

`cargar_documento(ficha)` elige el cargador según el formato de la ficha del catálogo.
"""

from __future__ import annotations

from pathlib import Path

from ccf.rag.catalogo import CARPETA_KNOWLEDGE_BASE
from ccf.rag.modelos import Documento, Seccion


def cargar_documento(ficha: Documento, carpeta: Path = CARPETA_KNOWLEDGE_BASE) -> list[Seccion]:
    """Lee el archivo de una ficha del catálogo con el cargador de su formato."""
    archivo = carpeta / ficha.archivo
    if not archivo.exists():
        raise FileNotFoundError(f"Falta {archivo} ({ficha.clave}); ver data/knowledge_base/README.md")
    # Imports dentro: cada cargador solo carga sus librerías (pypdf, bs4…) cuando de verdad se usa.
    if ficha.formato == "boe_xml":
        from ccf.rag.cargadores.boe_xml import cargar_boe_xml

        return cargar_boe_xml(archivo, ficha.clave)
    if ficha.formato == "pdf_numerado":
        from ccf.rag.cargadores.pdf_numerado import cargar_pdf_numerado

        if ficha.extractor is None:
            raise ValueError(f"La ficha {ficha.clave} es un PDF pero no dice qué extractor usar")
        return cargar_pdf_numerado(archivo, ficha.clave, ficha.extractor)
    from ccf.rag.cargadores.renfe_html import cargar_renfe_html

    return cargar_renfe_html(archivo, ficha.clave)

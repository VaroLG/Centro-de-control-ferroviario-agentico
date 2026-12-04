"""Cargador de la web del compromiso de puntualidad de Renfe (docs/diseno_rag.md R3).

La página se guardó entera (2026-12-04) porque su texto está en desplegables que Ctrl+P no imprime
(docs/no_repetir.md). Cada desplegable es un componente web `<rf-item label="…">`; algunos tienen otros
dentro (p. ej. "¿Cuál es nuestro compromiso…?" contiene "Servicios Comerciales", "Billetes integrados"…).

Reglas:
- Una sección por `<rf-item>`. Su identificador es el título del desplegable sin el guion inicial que
  la web pone a los anidados ("- Servicios Comerciales" → "Servicios Comerciales"), igual que en el YAML.
- El nivel se marca con la ruta: un desplegable anidado lleva en su ruta el título del que lo contiene.
- El texto de un desplegable NO incluye el de los que tiene dentro (cada uno es su propia sección).
- Las tablas se pasan a una línea por fila con las celdas separadas por " | " (como en el BOE).
"""

from __future__ import annotations

import copy
import logging
from pathlib import Path

from ccf.rag.modelos import Seccion

log = logging.getLogger(__name__)


ELEMENTOS_BLOQUE = ["p", "div", "li", "ul", "ol", "table", "h1", "h2", "h3", "h4", "h5", "h6", "section"]


def _limpiar_titulo(label: str) -> str:
    return " ".join(label.split()).lstrip("-–— ").strip()


def _texto(elemento) -> str:
    """Texto visible de un elemento, sin los desplegables anidados, una línea por bloque."""
    propio = copy.copy(elemento)  # copia: quitar los anidados no debe tocar el árbol original
    for anidado in propio.find_all("rf-item"):
        anidado.decompose()
    for basura in propio.find_all(["script", "style", "template"]):
        basura.decompose()
    for fila in propio.find_all("tr"):
        celdas = [" ".join(c.get_text(" ").split()) for c in fila.find_all(["td", "th"])]
        fila.replace_with(" | ".join(c for c in celdas if c) + "\n")
    # Salto de línea solo tras los elementos de BLOQUE: así una negrita o un enlace en mitad de una frase
    # ("Todos nuestros <strong>servicios comerciales</strong> (AVE…)") no la parte en tres líneas.
    for salto in propio.find_all("br"):
        salto.replace_with("\n")
    for bloque in propio.find_all(ELEMENTOS_BLOQUE):
        bloque.insert(0, "\n")  # antes y después del bloque
        bloque.append("\n")
    lineas = (" ".join(linea.split()) for linea in propio.get_text().splitlines())
    return "\n".join(linea for linea in lineas if linea)


def secciones_desde_html(html: str, doc: str) -> list[Seccion]:
    """Lee el HTML (texto) y devuelve una sección por desplegable con texto, en orden de aparición."""
    from bs4 import BeautifulSoup

    sopa = BeautifulSoup(html, "html.parser")
    secciones: list[Seccion] = []
    for item in sopa.find_all("rf-item"):
        titulo = _limpiar_titulo(item.get("label", ""))
        if not titulo:
            continue
        # Ruta = títulos de los desplegables que lo contienen, del más externo al más interno.
        ruta = [_limpiar_titulo(p.get("label", "")) for p in reversed(item.find_parents("rf-item"))]
        texto = _texto(item)
        if not texto:
            log.warning("%s: el desplegable «%s» no tiene texto propio; se omite", doc, titulo)
            continue
        secciones.append(Seccion(doc=doc, seccion=titulo, ruta=ruta, texto=texto))
    return secciones


def cargar_renfe_html(archivo: Path, doc: str) -> list[Seccion]:
    return secciones_desde_html(archivo.read_text(encoding="utf-8"), doc)

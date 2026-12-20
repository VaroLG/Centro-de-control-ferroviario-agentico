"""Alias de estaciones: cómo las nombra una persona → códigos del catálogo (data/estaciones_alias.json).

Revisión anticipada del agente (2026-12-11, E2-E4): "Gerona", "Lérida", "Orense", "La Coruña" o "Puerta de Atocha"
no encontraban nada (el catálogo de Radar usa los nombres oficiales o abreviados) y "Atocha" eran dos estaciones.
Un alias con VARIOS códigos es un complejo: la API lo marca en `complejo` y estado_estacion junta sus datos.

JSON y no YAML a propósito: PyYAML es del extra `rag` y la API tiene que funcionar sin él.
"""

from __future__ import annotations

import json
import re
import unicodedata
from functools import cache
from pathlib import Path

RUTA_ALIAS = Path("data/estaciones_alias.json")  # relativa a la raíz del repo, como el glosario de siglas


def normalizar(texto: str) -> str:
    """Sin tildes, mayúsculas ni signos: "Puerta de Atocha" = "puerta de atocha" = "PUERTA-DE-ATOCHA"."""
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+", sin_tildes))


@cache
def _alias() -> dict[str, list[str]]:
    # Limitación conocida: se lee una vez por proceso; tras editar el JSON hay que reiniciar la API.
    return json.loads(RUTA_ALIAS.read_text(encoding="utf-8"))["alias"]


def codigos(q: str) -> list[str] | None:
    """Códigos del alias que coincide entero con `q`, o None si `q` no es un alias."""
    return next((cods for nombre, cods in _alias().items() if normalizar(nombre) == normalizar(q)), None)


def complejo(codigo: str) -> str | None:
    """Nombre del complejo (el primer alias de varias estaciones que incluye `codigo`), o None."""
    return next((nombre for nombre, cods in _alias().items() if len(cods) > 1 and codigo in cods), None)

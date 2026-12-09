"""Glosario de siglas ferroviarias (docs/diseno_agentes.md A9; abierto en el ADR 0011).

El RAG no relaciona "LTV" con "limitación temporal de velocidad": el embedding de una sigla se parece poco al
de su forma larga. Por eso, antes de llamar a buscar(), se añade la forma larga junto a la sigla
("¿Qué es una LTV (limitación temporal de velocidad)?"). Es determinista: se prueba en la CI sin LLM.
"""

from __future__ import annotations

import re
from pathlib import Path

RUTA_GLOSARIO = Path("data/knowledge_base/siglas.yaml")  # relativa a la raíz del repo, como el catálogo


def cargar_glosario(ruta: Path = RUTA_GLOSARIO) -> dict[str, str]:
    """{"LTV": "limitación temporal de velocidad", ...} con las siglas en mayúsculas."""
    import yaml  # import dentro: PyYAML es del extra `rag`, como en rag/evaluacion.py

    datos = yaml.safe_load(Path(ruta).read_text(encoding="utf-8"))
    return {str(sigla).upper(): str(larga) for sigla, larga in datos.items()}


def expandir_siglas(texto: str, glosario: dict[str, str]) -> str:
    """Añade "(forma larga)" tras la PRIMERA aparición de cada sigla, como palabra completa y sin distinguir
    mayúsculas ("Adif", "ltv"). No toca "ALTVOZ" ni repite si la forma larga ya está en el texto."""
    for sigla, larga in glosario.items():
        if larga.casefold() in texto.casefold():
            continue
        # \b = frontera de palabra; re.escape por si una sigla llevara algún carácter especial.
        patron = re.compile(rf"\b{re.escape(sigla)}\b", re.IGNORECASE)
        texto = patron.sub(lambda m, larga=larga: f"{m.group(0)} ({larga})", texto, count=1)
    return texto

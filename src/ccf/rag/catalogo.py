"""Catálogo de los 7 documentos del corpus (docs/diseno_rag.md R2; origen y licencia en data/knowledge_base/README.md).

Es el único sitio donde se dice qué documentos hay, dónde está cada archivo, qué cargador lo lee y qué
datos comunes llevan todos sus fragmentos (ámbito, operador, URL). Añadir un documento = añadir una ficha
aquí (y, si su formato es nuevo, un cargador).

`fecha_version`: para el BOE es la de la última modificación que recoge el consolidado (cada sección lleva
además la suya propia, sacada del XML); para el resto, la de entrada en vigor o, si no la publica, la de descarga.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from ccf.rag.modelos import Documento

# Relativa a la raíz del repo, como data/ccf.db (los comandos se lanzan desde ahí).
CARPETA_KNOWLEDGE_BASE = Path("data/knowledge_base")

_FICHAS = [
    Documento(
        clave="rcf",
        titulo="Reglamento de Circulación Ferroviaria (RD 664/2015)",
        titulo_corto="RCF",
        archivo="boe/BOE-A-2015-8042.xml",
        formato="boe_xml",
        ambito="circulacion",
        fecha_version=date(2023, 10, 12),
        url_origen="https://www.boe.es/buscar/act.php?id=BOE-A-2015-8042",
    ),
    Documento(
        clave="lsf",
        titulo="Ley 38/2015 del Sector Ferroviario",
        titulo_corto="LSF",
        archivo="boe/BOE-A-2015-10440.xml",
        formato="boe_xml",
        ambito="sector",
        fecha_version=date(2024, 8, 22),
        url_origen="https://www.boe.es/buscar/act.php?id=BOE-A-2015-10440",
    ),
    Documento(
        clave="ue",
        titulo="Reglamento (UE) 2021/782 sobre los derechos y obligaciones de los viajeros de ferrocarril",
        titulo_corto="Reglamento (UE) 2021/782",
        archivo="ue/DOUE-L-2021-172_reglamento-2021-782.pdf",
        formato="pdf_numerado",
        extractor="pypdf",
        ambito="viajeros",
        fecha_version=date(2023, 6, 7),  # fecha de aplicación (art. 42)
        url_origen="https://eur-lex.europa.eu/eli/reg/2021/782/oj?locale=es",
    ),
    Documento(
        clave="renfe_ccgt",
        titulo="Condiciones Generales de los Contratos de Transporte de Renfe Viajeros",
        titulo_corto="Renfe (condiciones generales)",
        archivo="renfe/renfe_condiciones-generales_2026-09.pdf",
        formato="pdf_numerado",
        extractor="pypdf",
        ambito="viajeros",
        operador="Renfe",
        fecha_version=date(2026, 9, 1),
        url_origen="https://www.renfe.com/content/dam/renfe-viajeros/ayuda/condiciones-generales/ccgt-2026-sep.pdf",
    ),
    Documento(
        clave="renfe_puntualidad",
        titulo="Compromiso de puntualidad de Renfe",
        titulo_corto="Renfe (compromiso de puntualidad)",
        archivo="renfe/renfe_compromiso-puntualidad_2026-12-04.html",
        formato="renfe_html",
        ambito="viajeros",
        operador="Renfe",
        fecha_version=date(2026, 12, 4),  # fecha de descarga: la web no publica fecha
        url_origen="https://www.renfe.com/es/es/ayuda/compromiso-puntualidad.html",
    ),
    Documento(
        clave="ouigo_cgt",
        titulo="Condiciones Generales de Transporte de Particulares de Ouigo España",
        titulo_corto="Ouigo (condiciones generales)",
        archivo="ouigo/ouigo_condiciones-generales-transporte_2026-11.pdf",
        formato="pdf_numerado",
        extractor="pypdf",
        ambito="viajeros",
        operador="Ouigo",
        fecha_version=date(2026, 11, 16),
        url_origen="https://www.ouigo.com/es/condiciones-generales-de-transporte-ouigo",
    ),
    Documento(
        clave="iryo_cgt",
        titulo="Condiciones generales del contrato de transporte de Iryo",
        titulo_corto="Iryo (condiciones generales)",
        archivo="iryo/iryo_condiciones-generales-transporte_2026-10.pdf",
        formato="pdf_numerado",
        extractor="pdfplumber",
        ambito="viajeros",
        operador="Iryo",
        fecha_version=date(2026, 10, 26),
        url_origen="https://iryo.eu/es/legal/condiciones-generales-del-contrato-de-transportes",
    ),
]

# Acceso por clave: DOCUMENTOS["rcf"].
DOCUMENTOS: dict[str, Documento] = {ficha.clave: ficha for ficha in _FICHAS}

# Textos de operadores que no permiten redistribuirlos: no están en git ni en la imagen Docker, cada uno los
# descarga (data/knowledge_base/README.md). El índice puede ir sin ellos; sin uno de los libres (BOE, UE), no.
SOLO_LOCAL = frozenset({"renfe_ccgt", "renfe_puntualidad", "ouigo_cgt", "iryo_cgt"})

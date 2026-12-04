"""Cargador de PDF con apartados numerados: UE, Renfe (condiciones), Ouigo e Iryo (docs/diseno_rag.md R3).

Se hace en dos pasos, y cada uno se prueba por separado:

1. `extraer_paginas(archivo, extractor)` → lista con el texto de cada página. Es lo único que toca el PDF.
   Ninguna librería sirve para los cuatro (comprobado el 2026-12-04 contra pdftotext): pypdf para UE,
   Renfe y Ouigo; pdfplumber para Iryo, porque es la única que no desordena sus títulos.
2. `secciones_desde_paginas(paginas, doc, reglas)` → lista de `Seccion`. Trabaja solo con texto, así que
   los tests usan texto sintético con la misma estructura y no hace falta subir los PDF de los operadores.

Cada documento tiene sus `ReglasPdf`: dónde empieza y acaba el texto útil, qué líneas son cabeceras o
pies de página, y un DETECTOR de encabezados (función que mira una línea, y si hace falta la siguiente, y
dice si ahí empieza un apartado). El motor común (`secciones_desde_paginas`) hace el resto:
- mantiene la pila de niveles para la ruta ("Título IX › Capítulo 2 › 2.4 Garantía de enlace"),
- acumula el texto de cada apartado y la página donde empieza,
- deshace los saltos de línea del PDF (une las líneas de un mismo párrafo y las palabras partidas).

Identificadores (formato del YAML de evaluación, decidido con Álvaro el 2026-12-04):
UE "art. 19", "anexo I art. 3", "anexo II", "considerando 12" · Renfe "Título IX", "Título IX · 2",
"Título IX · 2.4" · Ouigo e Iryo "3.2.5", "13.3".
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ccf.rag.modelos import ExtractorPdf, Seccion

log = logging.getLogger(__name__)

# pypdf ("Ignoring wrong pointing object…", PDF de Renfe) y pdfminer, que usa pdfplumber ("Could not get
# FontBBox…", PDF de Iryo), avisan de defectos internos de los PDF que no afectan al texto extraído
# (comprobado contra pdftotext el 2026-12-04). Solo se dejan pasar sus errores.
for _ruidoso in ("pypdf", "pdfminer"):
    logging.getLogger(_ruidoso).setLevel(logging.ERROR)


# =====================================================================================
# 1 · Extracción (lo único que lee el PDF)
# =====================================================================================


def extraer_paginas(archivo: Path, extractor: ExtractorPdf) -> list[str]:
    """Texto de cada página, normalizado a NFKC (deshace ligaduras: "ﬁ" → "fi").

    Los imports van dentro: son del extra `rag` y así el resto del paquete no los necesita.
    """
    if extractor == "pypdf":
        from pypdf import PdfReader

        paginas = [pagina.extract_text() or "" for pagina in PdfReader(archivo).pages]
    elif extractor == "pdfplumber":
        import pdfplumber

        with pdfplumber.open(archivo) as pdf:
            paginas = [pagina.extract_text() or "" for pagina in pdf.pages]
    else:
        raise ValueError(f"Extractor desconocido: {extractor}")
    return [unicodedata.normalize("NFKC", texto) for texto in paginas]


# =====================================================================================
# 2 · Motor común: texto → secciones
# =====================================================================================


@dataclass(frozen=True)
class Encabezado:
    """Lo que devuelve un detector cuando encuentra un apartado."""

    nivel: int  # profundidad: 0 = el más general (Título, Anexo…); los niveles mayores van dentro
    seccion: str  # identificador ("Título IX · 2.4")
    titulo: str = ""  # título propio ("Garantía de enlace")
    # Cuántas líneas ocupa (número y título pueden ir en líneas distintas). 0 = el texto del apartado
    # empieza en la misma línea del número ("(12) El viajero…"): esa línea pasa al apartado.
    lineas: int = 1

    @property
    def en_ruta(self) -> str:
        """Cómo aparece en la ruta de los apartados que tiene dentro."""
        return f"{self.seccion} {self.titulo}".strip()


# Un detector recibe las líneas limpias, la posición y el estado del documento (lo que necesite recordar,
# p. ej. la última numeración vista) y devuelve un Encabezado o None.
Detector = Callable[[list[str], int, dict], Encabezado | None]


@dataclass(frozen=True)
class ReglasPdf:
    detector: Detector
    inicio: re.Pattern | None = None  # se empieza a leer EN la primera línea que case (antes: portada, índice…)
    fin: re.Pattern | None = None  # se deja de leer en la primera línea que case (después: menús de la web…)
    quitar: tuple[re.Pattern, ...] = ()  # líneas sueltas que se tiran (cabeceras, pies, números de página)
    corte_pagina: re.Pattern | None = None  # desde esta línea se tira el resto de la página (notas al pie)
    saltos: tuple[tuple[re.Pattern, re.Pattern], ...] = ()  # (desde, hasta): tramos que se tiran (firmas)
    seccion_inicial: str | None = None  # dónde va el texto anterior al primer apartado (None = se tira)


@dataclass
class _Pendiente:
    seccion: str
    titulo: str
    ruta: list[str]
    pagina: int
    lineas: list[str] = field(default_factory=list)


def _lineas_utiles(paginas: list[str], reglas: ReglasPdf) -> list[tuple[str, int]]:
    """(línea, página) del texto útil: sin cabeceras, pies, notas ni tramos saltados, de inicio a fin."""
    salida: list[tuple[str, int]] = []
    empezado = reglas.inicio is None
    saltando: re.Pattern | None = None  # patrón de "hasta" del salto en curso
    for numero, texto in enumerate(paginas, start=1):
        for bruta in texto.splitlines():
            linea = " ".join(bruta.split())  # espacios repetidos y finales fuera
            if not linea:
                continue
            if not empezado:
                empezado = bool(reglas.inicio.search(linea))
                if not empezado:
                    continue
            if reglas.fin is not None and reglas.fin.search(linea):
                return salida
            if reglas.corte_pagina is not None and reglas.corte_pagina.search(linea):
                break  # el resto de esta página son notas al pie
            if saltando is not None:
                if saltando.search(linea):
                    saltando = None  # la línea de "hasta" se conserva (suele ser el encabezado siguiente)
                else:
                    continue
            if any(desde.search(linea) for desde, _ in reglas.saltos):
                saltando = next(hasta for desde, hasta in reglas.saltos if desde.search(linea))
                continue
            if any(patron.search(linea) for patron in reglas.quitar):
                continue
            salida.append((linea, numero))
    return salida


# Una línea que empieza así abre un elemento de lista: no se une a la anterior.
RE_INICIO_LISTA = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s|[a-zñ]\)\s|[ivx]+\)\s|[•▪·–—-]\s?|\(\d+\)\s)")


def unir_lineas(lineas: list[str]) -> str:
    """Deshace los saltos de línea del PDF: une las líneas de un mismo párrafo y las palabras partidas.

    Una línea empieza párrafo nuevo si la anterior acaba en punto, dos puntos o punto y coma, o si ella
    misma abre un elemento de lista ("1. ", "a) ", "• ").
    """
    parrafos: list[str] = []
    for linea in lineas:
        if not parrafos:
            parrafos.append(linea)
            continue
        anterior = parrafos[-1]
        if anterior.endswith(("-", "­", "￾")) and linea[:1].islower():
            # Palabra partida a final de línea ("modifica-" + "ción"): se pega sin guion.
            parrafos[-1] = anterior.rstrip("-­￾") + linea
        elif anterior.endswith((".", ":", ";")) or RE_INICIO_LISTA.match(linea):
            parrafos.append(linea)
        else:
            parrafos[-1] = f"{anterior} {linea}"
    return "\n".join(parrafos)


def secciones_desde_paginas(paginas: list[str], doc: str, reglas: ReglasPdf) -> list[Seccion]:
    """Recorre el texto útil, abre un apartado en cada encabezado y devuelve las secciones con texto."""
    lineas = _lineas_utiles(paginas, reglas)
    solo_texto = [linea for linea, _ in lineas]
    estado: dict = {}
    pila: list[Encabezado] = []  # encabezados abiertos, del más general al más concreto
    pendientes: list[_Pendiente] = []
    if reglas.seccion_inicial and lineas:
        pendientes.append(_Pendiente(reglas.seccion_inicial, "", [], lineas[0][1]))

    i = 0
    while i < len(lineas):
        encabezado = reglas.detector(solo_texto, i, estado)
        if encabezado is None:
            if pendientes:
                pendientes[-1].lineas.append(solo_texto[i])
            i += 1
            continue
        # Cerrar los niveles iguales o más concretos y abrir este.
        while pila and pila[-1].nivel >= encabezado.nivel:
            pila.pop()
        ruta = [e.en_ruta for e in pila]
        pila.append(encabezado)
        pendientes.append(_Pendiente(encabezado.seccion, encabezado.titulo, ruta, lineas[i][1]))
        if encabezado.lineas == 0:
            pendientes[-1].lineas.append(solo_texto[i])
            i += 1
        else:
            i += encabezado.lineas

    secciones: list[Seccion] = []
    vistos: set[str] = set()
    for p in pendientes:
        if not p.lineas:
            continue  # encabezado sin texto propio (un Capítulo seguido directamente de su artículo)
        if p.seccion in vistos:
            log.warning("%s: %s aparece dos veces; se descarta la segunda", doc, p.seccion)
            continue
        vistos.add(p.seccion)
        secciones.append(
            Seccion(doc=doc, seccion=p.seccion, titulo=p.titulo, ruta=p.ruta, texto=unir_lineas(p.lineas), pagina=p.pagina)
        )
    return secciones


# =====================================================================================
# 3 · Utilidades para los detectores
# =====================================================================================


def _siguiente(lineas: list[str], i: int) -> str:
    return lineas[i + 1] if i + 1 < len(lineas) else ""


def _es_siguiente_numero(numero: list[int], actual: list[int]) -> bool:
    """¿Puede `numero` venir justo después de `actual` en un índice numerado?

    Desde 3.2.5 valen: 3.2.5.1 (bajar un nivel), 3.2.6, 3.3 o 4 (seguir en ese nivel o en uno superior).
    Así un "1." de una lista dentro de 3.2.5 no se toma por un apartado nuevo.
    """
    candidatos = [actual + [1]] + [actual[:k] + [actual[k] + 1] for k in range(len(actual))]
    return numero in candidatos or (not actual and numero == [1])


def _numeros(texto: str) -> list[int]:
    return [int(n) for n in texto.strip(".").split(".")]


# Un título de apartado es corto y no acaba en punto (los elementos de lista sí: "4. No dispone de un Billete.").
MAX_LARGO_TITULO = 90


def _parece_titulo(texto: str) -> bool:
    # Excepción: los títulos que la web de Iryo corta con "…" (tras NFKC, "...").
    recortado = texto.endswith("...")
    return 0 < len(texto) <= MAX_LARGO_TITULO and (recortado or not texto.endswith((".", ",", ";", ":")))


# =====================================================================================
# 4 · Reglas de cada documento
# =====================================================================================

# ---------------------------------------------------------------- Reglamento (UE) 2021/782 (pypdf)
RE_UE_ARTICULO = re.compile(r"^Artículo (\d+)$")
RE_UE_ANEXO = re.compile(r"^ANEXO ([IVX]+)$")
RE_UE_NIVEL = re.compile(r"^(TÍTULO|CAPÍTULO) ([IVX]+)$")
RE_UE_CONSIDERANDO = re.compile(r"^\((\d+)\) (\S.*)$")


def detector_ue(lineas: list[str], i: int, estado: dict) -> Encabezado | None:
    """Considerandos "(12) …" (solo antes del art. 1), "Artículo N" + título en la línea siguiente,
    "ANEXO II" + título y, como niveles de ruta, "TÍTULO I"/"CAPÍTULO III" + título.

    Los artículos del Anexo I (extracto de las reglas CIV) se numeran otra vez desde el 3: llevan el prefijo
    del anexo ("anexo I art. 3") para no confundirse con los del reglamento (R3).
    """
    linea = lineas[i]
    if m := RE_UE_ARTICULO.match(linea):
        estado["en_articulado"] = True
        prefijo = f"anexo {estado['anexo']} " if estado.get("anexo") else ""
        return Encabezado(3, f"{prefijo}art. {m[1]}", _siguiente(lineas, i), lineas=2)
    if m := RE_UE_ANEXO.match(linea):
        estado["anexo"] = m[1]
        return Encabezado(0, f"anexo {m[1]}", _siguiente(lineas, i).capitalize(), lineas=2)
    if m := RE_UE_NIVEL.match(linea):
        nivel = 1 if m[1] == "TÍTULO" else 2
        return Encabezado(nivel, f"{m[1].capitalize()} {m[2]}", _siguiente(lineas, i).capitalize(), lineas=2)
    if not estado.get("en_articulado") and (m := RE_UE_CONSIDERANDO.match(linea)):
        # El texto del considerando empieza en la misma línea: se quita el "(12)" de la línea y se
        # devuelve lineas=0, para que el motor la use como primera línea del apartado.
        lineas[i] = m[2]
        return Encabezado(3, f"considerando {m[1]}", lineas=0)
    return None


REGLAS_UE = ReglasPdf(
    detector=detector_ue,
    inicio=re.compile(r"^Considerando lo siguiente"),
    # Cabecera del DOUE ("ES 17.5.2021 Diario Oficial de la Unión Europea L 172/13"): pypdf la pone al
    # final del cuerpo de la página y después vienen las notas al pie, que tampoco se indexan.
    corte_pagina=re.compile(r"Diario Oficial de la Unión Europea L 172/\d+"),
    quitar=(re.compile(r"^Considerando lo siguiente"),),
    saltos=((re.compile(r"^Hecho en Bruselas"), re.compile(r"^ANEXO I$")),),  # firmas
)

# ---------------------------------------------------------------- Renfe, condiciones generales (pypdf)
RE_RENFE_TITULO = re.compile(r"^Título (Preliminar|[IVX]+)$")
RE_RENFE_CAPITULO = re.compile(r"^Capítulo (\d+)\.?$")
RE_RENFE_APARTADO = re.compile(r"^(\d+)\.(\d+)\.? (\S.*)$")
RE_RENFE_ANEXO = re.compile(r"^Anexo ([IVX]+)$")


def detector_renfe(lineas: list[str], i: int, estado: dict) -> Encabezado | None:
    """"Título IX" + título, "Capítulo 2." + título y apartados "2.4 Garantía de enlace" del capítulo en curso.

    Un apartado solo vale si su primer número es el del capítulo abierto: así "1.1." dentro del 3.1
    (una lista) no se toma por apartado.
    """
    linea = lineas[i]
    if m := RE_RENFE_TITULO.match(linea):
        estado["titulo"], estado["capitulo"] = f"Título {m[1]}", None
        return Encabezado(0, estado["titulo"], _siguiente(lineas, i), lineas=2)
    if m := RE_RENFE_ANEXO.match(linea):
        estado["titulo"], estado["capitulo"] = f"anexo {m[1]}", None
        return Encabezado(0, estado["titulo"], _siguiente(lineas, i), lineas=2)
    if (m := RE_RENFE_CAPITULO.match(linea)) and estado.get("titulo"):
        estado["capitulo"] = m[1]
        return Encabezado(1, f"{estado['titulo']} · {m[1]}", _siguiente(lineas, i), lineas=2)
    if (m := RE_RENFE_APARTADO.match(linea)) and m[1] == estado.get("capitulo") and _parece_titulo(m[3]):
        return Encabezado(2, f"{estado['titulo']} · {m[1]}.{m[2]}", m[3])
    return None


REGLAS_RENFE = ReglasPdf(
    detector=detector_renfe,
    inicio=RE_RENFE_TITULO,  # antes: portada e índice (el índice escribe "TÍTULO IX." en mayúsculas)
    fin=re.compile(r"^Para más$"),  # contraportada
    quitar=(re.compile(r"^\d{1,2}$"),),  # números de página
)

# ---------------------------------------------------------------- Ouigo (pypdf; web impresa de archive.org)
RE_NUMERADO = re.compile(r"^(\d+(?:\.\d+)*)(\.?) (\S.*)$")
# Cabecera y pie que pone el navegador al imprimir ("4/12/26, 12:59 …" y la URL con "1/12").
RE_CABECERA_NAVEGADOR = re.compile(r"^\d{1,2}/\d{1,2}/\d{2}, \d{1,2}:\d{2} ")


def detector_numerado(lineas: list[str], i: int, estado: dict) -> Encabezado | None:
    """Apartados "3.2.5.1. Título" con la numeración en orden (ver `_es_siguiente_numero`).

    Un apartado de un solo número además tiene que parecer un título (corto y sin punto final), porque
    las listas también empiezan por "8. …". Excepción: sin punto tras el número ("4 Accesibilidad…
    reducida.") es siempre apartado: en Ouigo las listas llevan siempre "N.".
    """
    m = RE_NUMERADO.match(lineas[i])
    if not m:
        return None
    numero, actual = _numeros(m[1]), estado.get("numero", [])
    if not _es_siguiente_numero(numero, actual):
        return None
    if len(numero) == 1 and m[2] == "." and not _parece_titulo(m[3]):
        return None
    estado["numero"] = numero
    return Encabezado(len(numero) - 1, m[1], m[3].rstrip("."))


REGLAS_OUIGO = ReglasPdf(
    detector=detector_numerado,
    inicio=re.compile(r"^1\. Disposiciones generales$"),  # antes: menús y avisos de la web
    fin=re.compile(r"^Recibe nuestras últimas ofertas"),  # después: newsletter, cookies, pie de la web
    quitar=(RE_CABECERA_NAVEGADOR, re.compile(r"^https://web\.archive\.org/")),
    # La copia de archive.org imprime encima de cada página el aviso de cookies y, en la primera, el menú
    # de la cuenta: se tira desde su primera línea hasta la cabecera del navegador.
    saltos=(
        (re.compile(r"^MI CUENTA$"), RE_CABECERA_NAVEGADOR),
        (re.compile(r"^With your agreement, we and our partners use cookies"), RE_CABECERA_NAVEGADOR),
    ),
)

# ---------------------------------------------------------------- Iryo (pdfplumber; web impresa)
RE_SOLO_NUMERO = re.compile(r"^(\d+)\.$")
RE_SUBAPARTADO = re.compile(r"^(\d+)\.(\d+)\.? (\S.*)$")


def detector_iryo(lineas: list[str], i: int, estado: dict) -> Encabezado | None:
    """En la web de Iryo los apartados principales salen como "Canales de compra" + "5." en la línea
    siguiente (título ANTES que el número); los subapartados, en una línea: "13.3 Retrasos"."""
    siguiente = RE_SOLO_NUMERO.match(_siguiente(lineas, i))
    if siguiente and _parece_titulo(lineas[i]) and int(siguiente[1]) == estado.get("principal", 0) + 1:
        estado["principal"] = int(siguiente[1])
        return Encabezado(0, siguiente[1], lineas[i], lineas=2)
    m = RE_SUBAPARTADO.match(lineas[i])
    if m and int(m[1]) == estado.get("principal") and _parece_titulo(m[3]):
        return Encabezado(1, f"{m[1]}.{m[2]}", m[3])
    return None


REGLAS_IRYO = ReglasPdf(
    detector=detector_iryo,
    inicio=re.compile(r"^Las presentes Condiciones Generales del contrato de transporte"),
    # Al final la web enlaza las versiones anteriores ("… anteriores al 26/10/2026"): no se indexan.
    fin=re.compile(r"^Condiciones Generales del Contrato de Transporte$"),
    quitar=(
        RE_CABECERA_NAVEGADOR,
        re.compile(r"^https://iryo\.eu/"),
        re.compile(r"^(DESTINOS PRODUCTOS Y SERVICIOS|Gestiona tu reserva|ES REGISTRO ACCEDER|Inicio)$"),
    ),
    seccion_inicial="introducción",
)

# Reglas por clave de documento (catalogo.py).
REGLAS: dict[str, ReglasPdf] = {
    "ue": REGLAS_UE,
    "renfe_ccgt": REGLAS_RENFE,
    "ouigo_cgt": REGLAS_OUIGO,
    "iryo_cgt": REGLAS_IRYO,
}


def cargar_pdf_numerado(archivo: Path, doc: str, extractor: ExtractorPdf) -> list[Seccion]:
    """Extrae el texto del PDF y lo trocea en apartados con las reglas de su documento."""
    if doc not in REGLAS:
        raise ValueError(f"No hay reglas de PDF para el documento «{doc}»")
    return secciones_desde_paginas(extraer_paginas(archivo, extractor), doc, REGLAS[doc])

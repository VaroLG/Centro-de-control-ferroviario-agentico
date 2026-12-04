"""Troceado: de `Seccion` (unidad estructural completa) a `Fragmento` (lo que se indexa) (diseno_rag R3, R4).

La estructura ya la han puesto los cargadores (un artículo, un apartado, un desplegable = una sección).
Aquí solo se resuelve el TAMAÑO: una sección corta da un fragmento; una larga se subdivide con
solapamiento, para que una idea partida entre dos trozos esté entera en al menos uno de ellos.

Cómo se corta una sección larga (de más a menos preferible):
1. por párrafos (los cargadores ya los separan con "\\n");
2. un párrafo que no cabe, por frases;
3. una frase que no cabe (tablas muy largas), por palabras.
Las piezas se juntan en trozos de hasta TAMANO_MAXIMO caracteres, y cada trozo nuevo empieza repitiendo
las últimas piezas del anterior hasta SOLAPAMIENTO caracteres.

Tamaño provisional, en CARACTERES (decidido con Álvaro el 2026-12-04): el tokenizador de bge-m3 se
descarga de Hugging Face y desde el entorno de Claude no se llega. El notebook 06 §1 mide las longitudes
en tokens y fija el valor definitivo. Como orientación, en español 1 token ≈ 4 caracteres.

La ruta ("RCF › Libro segundo › … › 2.1.2.7 Parada") NO se mete en `texto`: va en su campo y se antepone
al calcular el embedding y el índice léxico (`texto_para_indexar`). Así ayuda a encontrar el trozo sin
ensuciar lo que se muestra al citar.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from ccf.rag.modelos import SEPARADOR_RUTA, Documento, Fragmento, Seccion

TAMANO_MAXIMO = 1500  # caracteres por trozo (provisional, ver arriba)
SOLAPAMIENTO = 200  # caracteres que se repiten al empezar el trozo siguiente

# Fin de frase: punto, punto y coma o dos puntos seguidos de espacio y de algo que puede empezar una
# frase (mayúscula, número, viñeta, paréntesis). Las abreviaturas que van seguidas de número ("art. 19",
# "pág. 3", "núm. 2", "apdo. 4") no cuentan como fin de frase.
RE_FIN_FRASE = re.compile(r"(?<!\bart\.)(?<!\bpág\.)(?<!\bnúm\.)(?<!\bapdo\.)(?<=[.;:])\s+(?=[A-ZÁÉÍÓÚÑ¿¡•▪–—(\d])")


def _piezas(texto: str, maximo: int) -> list[str]:
    """Parte el texto en piezas que quepan en `maximo`: párrafos, si no frases, si no grupos de palabras."""
    piezas: list[str] = []
    for parrafo in texto.split("\n"):
        if len(parrafo) <= maximo:
            piezas.append(parrafo)
            continue
        for frase in RE_FIN_FRASE.split(parrafo):
            if len(frase) <= maximo:
                piezas.append(frase)
                continue
            # Frase enorme (p. ej. una tabla aplanada): grupos de palabras.
            actual = ""
            for palabra in frase.split(" "):
                if actual and len(actual) + 1 + len(palabra) > maximo:
                    piezas.append(actual)
                    actual = palabra
                else:
                    actual = f"{actual} {palabra}".strip()
            if actual:
                piezas.append(actual)
    return [p for p in piezas if p.strip()]


def dividir_texto(texto: str, maximo: int = TAMANO_MAXIMO, solapamiento: int = SOLAPAMIENTO) -> list[str]:
    """Divide un texto en trozos de hasta `maximo` caracteres con solapamiento (ver docstring del módulo)."""
    if solapamiento >= maximo:
        raise ValueError("El solapamiento tiene que ser menor que el tamaño máximo")
    if len(texto) <= maximo:
        return [texto]

    piezas = _piezas(texto, maximo)
    trozos: list[list[str]] = []
    actual: list[str] = []
    for pieza in piezas:
        largo = len("\n".join([*actual, pieza]))
        if actual and largo > maximo:
            trozos.append(actual)
            # El trozo siguiente arranca con las últimas piezas del anterior que quepan en el solapamiento
            # (nunca todas: tiene que haber avance) y que, junto con la pieza nueva, no se pasen del máximo.
            repetidas: list[str] = []
            for previa in reversed(actual[1:]):
                candidato = [previa, *repetidas]
                if len("\n".join(candidato)) > solapamiento or len("\n".join([*candidato, pieza])) > maximo:
                    break
                repetidas = candidato
            actual = [*repetidas, pieza]
        else:
            actual.append(pieza)
    if actual:
        trozos.append(actual)
    return ["\n".join(t) for t in trozos]


def ruta_legible(documento: Documento, seccion: Seccion) -> str:
    """"RCF › ANEXO I… › LIBRO SEGUNDO… › 2.1.2.7 Parada"."""
    return SEPARADOR_RUTA.join([documento.titulo_corto, *seccion.ruta, seccion.encabezado])


def trocear(
    secciones: Iterable[Seccion],
    documento: Documento,
    maximo: int = TAMANO_MAXIMO,
    solapamiento: int = SOLAPAMIENTO,
) -> list[Fragmento]:
    """Convierte las secciones de un documento en fragmentos listos para indexar."""
    fragmentos: list[Fragmento] = []
    for seccion in secciones:
        trozos = dividir_texto(seccion.texto, maximo, solapamiento)
        for n, trozo in enumerate(trozos):
            fragmentos.append(
                Fragmento(
                    id=f"{documento.clave}:{seccion.seccion}#{n}",
                    doc=documento.clave,
                    titulo_doc=documento.titulo,
                    ruta=ruta_legible(documento, seccion),
                    seccion=seccion.seccion,
                    pagina=seccion.pagina,
                    ambito=documento.ambito,
                    operador=documento.operador,
                    vigente=seccion.vigente,
                    fecha_version=seccion.fecha_version or documento.fecha_version,
                    url_origen=documento.url_origen,
                    parte=n,
                    total_partes=len(trozos),
                    texto=trozo,
                )
            )
    return fragmentos


def texto_para_indexar(fragmento: Fragmento) -> str:
    """Lo que ven el modelo de embeddings y el índice léxico: la ruta delante del texto (R3)."""
    return f"{fragmento.ruta}\n{fragmento.texto}"

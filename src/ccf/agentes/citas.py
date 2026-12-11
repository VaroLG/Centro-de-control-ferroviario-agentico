"""Citas obligatorias y comprobables (docs/diseno_agentes.md A7; capa 3 de A6).

Flujo:
1. `numerar()` da una marca a cada cosa citable de esta consulta: `F1, F2…` por fragmento del RAG y `D1, D2…`
   por resultado de datos de la API. Las marcas van en el prompt de `redactar` junto a cada resultado.
2. El LLM escribe la respuesta marcando cada afirmación: "Lleva 12 min [D1]; el RCF dice… [F1]".
3. `validar()` comprueba la respuesta SIN LLM. Si hay errores, el grafo pide otra redacción con ellos.
4. `separar()` convierte las marcas usadas en `citas` y `fuentes` con los datos del fragmento: la URL la
   pone el código, así que una URL inventada (o maliciosa) en el texto nunca llega como cita.
"""

from __future__ import annotations

import re

from ccf.agentes.guardrails import normalizar
from ccf.agentes.modelos import CitaRespuesta, FuenteDato, ResultadoHerramienta

Citables = dict[str, CitaRespuesta | FuenteDato]

# Lo que debe decir la respuesta si buscar() rechazó (A7c). El prompt de `redactar` pide esta frase literal.
FRASE_SIN_INFORMACION = "no hay información fiable"
DISTANCIA_DEROGADO = 200  # caracteres alrededor de la marca en los que debe aparecer "derogad(o/a)"

# "[F1]", "[D2]" y también listas "[F1, D1]" (el LLM a veces agrupa). Cualquier otra cosa entre corchetes no cuenta.
_GRUPO = re.compile(r"\[\s*([FD]\d+(?:\s*,\s*[FD]\d+)*)\s*\]")


def numerar(resultados: list[ResultadoHerramienta]) -> Citables:
    """Marca cada fragmento (F) y cada resultado de datos (D), en orden. Errores y rechazos del RAG no se citan.

    Un resultado correcto pero vacío (p. ej. "no hay alertas activas") SÍ lleva D: que no haya nada es un dato.
    """
    citables: Citables = {}
    f = d = 0
    for r in resultados:
        if r.error is not None or r.rag_rechazado:
            continue
        if r.fragmentos:
            for encontrado in r.fragmentos:
                f += 1
                cita, fragmento = encontrado.cita, encontrado.fragmento
                citables[f"F{f}"] = CitaRespuesta(
                    marca=f"F{f}", doc=cita.doc, titulo_doc=cita.titulo_doc, seccion=cita.seccion,
                    url_origen=cita.url_origen, vigente=fragmento.vigente,
                )
        else:
            d += 1
            citables[f"D{d}"] = FuenteDato(marca=f"D{d}", herramienta=r.herramienta, fuente=r.fuente, hora=r.hora)
    return citables


def _apariciones(texto: str) -> list[tuple[str, int]]:
    """(marca, posición del corchete) de cada marca del texto, en orden."""
    return [
        (marca.strip(), m.start()) for m in _GRUPO.finditer(texto) for marca in m.group(1).split(",")
    ]


def marcas_en(texto: str) -> set[str]:
    return {marca for marca, _ in _apariciones(texto)}


def validar(texto: str, citables: Citables, rag_rechazado: bool, hubo_herramientas: bool) -> list[str]:
    """Errores de la respuesta (vacía = válida). Se le pasan tal cual al LLM para que vuelva a redactar."""
    errores: list[str] = []
    apariciones = _apariciones(texto)
    usadas = {marca for marca, _ in apariciones}

    # (a) Solo marcas que existen en ESTA consulta.
    inexistentes = sorted(usadas - set(citables))
    if inexistentes:
        errores.append(f"Citas que no existen en esta consulta: {', '.join(inexistentes)}. Usa solo: {', '.join(citables) or 'ninguna'}.")

    # (b) Si se consultó algo, cada afirmación va marcada: al menos una marca.
    if hubo_herramientas and not usadas:
        errores.append("La respuesta no cita ninguna fuente: marca cada afirmación con su [D…] o [F…].")

    # (c) RAG rechazado: ni un fragmento citado, y decirlo con la frase fija.
    if rag_rechazado:
        if any(m.startswith("F") for m in usadas):
            errores.append("La búsqueda en documentos no encontró nada fiable: no cites fragmentos [F…].")
        if normalizar(FRASE_SIN_INFORMACION) not in normalizar(texto):
            errores.append(f'La búsqueda en documentos no encontró nada fiable: dilo con la frase "{FRASE_SIN_INFORMACION}".')

    # (d) Un fragmento derogado citado debe ir acompañado de "derogado/a" cerca de alguna de sus marcas.
    normalizado = texto.casefold()
    for marca in sorted(usadas):
        cita = citables.get(marca)
        if isinstance(cita, CitaRespuesta) and not cita.vigente:
            cerca = (
                normalizado[max(0, pos - DISTANCIA_DEROGADO): pos + DISTANCIA_DEROGADO]
                for m, pos in apariciones if m == marca
            )
            if not any("derogad" in trozo for trozo in cerca):
                errores.append(f"[{marca}] es de una norma derogada: dilo junto a la cita.")
    return errores


MAX_FILAS_RESPALDO = 5  # elementos por resultado en la respuesta de respaldo (el resto, "y N más")
MAX_CAMPOS_RESPALDO = 6  # campos por elemento: los primeros escalares, en el orden de la herramienta


def respuesta_con_datos(resultados: list[ResultadoHerramienta], citables: Citables) -> str | None:
    """Respuesta de respaldo cuando el LLM no logra citar bien (2026-12-11): los datos consultados, con su marca.

    La escribe el código: lo que sale es exactamente lo que dieron las herramientas, sin nada inventado, y pasa
    `validar` por construcción (marcas que existen, "derogado" junto a un fragmento derogado, la frase fija si el
    RAG no encontró nada). None si no hay nada citable: entonces queda el mensaje fijo.
    """
    if not citables:
        return None
    lineas = ["No he podido redactar una respuesta comprobada. Esto es lo que dicen los datos consultados:"]
    rag_rechazado = any(r.rag_rechazado for r in resultados)  # entonces validar no deja citar fragmentos
    datos = (r for r in resultados if r.error is None and not r.rag_rechazado and not r.fragmentos)
    for marca, cita in citables.items():
        if isinstance(cita, FuenteDato):
            r = next(datos)  # mismo orden que numerar()
            lineas.append(f"- [{marca}] {r.herramienta}" + (f": {r.nota}" if r.nota else ""))
            for fila in r.datos[:MAX_FILAS_RESPALDO]:
                campos = [(k, v) for k, v in fila.items() if isinstance(v, str | int | float) and v != ""]
                lineas.append("  · " + " · ".join(f"{k.replace('_', ' ')}: {v}" for k, v in campos[:MAX_CAMPOS_RESPALDO]))
            if (resto := r.total - min(len(r.datos), MAX_FILAS_RESPALDO)) > 0:
                lineas.append(f"  · y {resto} más")
            if not r.datos:
                lineas.append("  · (ninguno)")
        elif not rag_rechazado:
            lineas.append(f"- [{marca}] {cita.titulo_doc}, {cita.seccion}" + ("" if cita.vigente else " (derogado)"))
    if rag_rechazado:
        lineas.append(f"En los documentos {FRASE_SIN_INFORMACION} sobre esto.")
    return "\n".join(lineas)


def separar(texto: str, citables: Citables) -> tuple[list[CitaRespuesta], list[FuenteDato]]:
    """Citas y fuentes de las marcas USADAS en el texto, en el orden de numeración."""
    usadas = marcas_en(texto)
    elegidas = [c for marca, c in citables.items() if marca in usadas]
    return [c for c in elegidas if isinstance(c, CitaRespuesta)], [c for c in elegidas if isinstance(c, FuenteDato)]

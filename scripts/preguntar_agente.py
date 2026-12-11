"""Preguntas autogeneradas al agente con datos REALES, para encontrar fallos (revisión continua, 2026-12-11).

Para qué: el chat fallaba en preguntas normales ("¿qué tren lleva más retraso?" → un tren congelado). En vez de
esperar a toparse con los fallos, este script hace 20 preguntas de los tipos habituales sobre trenes y estaciones
que existen AHORA y apunta cuál sería la respuesta correcta. Claude revisa después el JSONL (y las conversaciones
en data/conversaciones.db) y convierte cada fallo en un test y un arreglo.

Uso (con `uv run ccf-todo` arrancado en otra terminal; tarda unos 25 min con el razonamiento del Ultra):
    uv run python scripts/preguntar_agente.py              # semilla al azar (queda apuntada en cada línea)
    uv run python scripts/preguntar_agente.py --semilla 7  # repetir la misma selección de trenes
    uv run python scripts/preguntar_agente.py --amplia     # revisión de fondo: ~55 preguntas de TODOS los tipos de
                                                           # docs/mapa_preguntas_agente.md (~70 min)

Deja una línea por pregunta en data/evaluacion/resultados/en_vivo_<fecha_hora>.jsonl, que se escribe al momento:
si se corta a medias, lo hecho no se pierde.

Cómo se sabe la respuesta correcta: justo antes de cada pregunta se lee la API (lo mismo que verá el agente) y de
ahí sale el tren elegido y su dato. Se hace pregunta a pregunta para que el retraso no tenga 25 min de desfase.

Las comprobaciones automáticas son PISTAS, no veredictos (buscan la cifra, la estación o el código en el texto):
una respuesta correcta redactada de otra forma puede salir mal marcada, y al revés. La revisión final es a mano.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from ccf.agentes.herramientas import contiene_palabra
from ccf.api.esquemas import ConsultaSalida, TrenSalida
from ccf.cliente_api import APINoDisponible, ClienteAPI, ErrorAPI
from ccf.config import cargar_env
from ccf.processing.normalizacion import MADRID

CARPETA_RESULTADOS = Path("data/evaluacion/resultados")
Pregunta = dict[str, Any]  # tipo, pregunta, herramientas (alguna debe usarse) y esperado (la respuesta correcta)

# Tipo → cuántas por tanda (20, decidido con Álvaro el 2026-12-11).
PLAN: list[tuple[str, int]] = [
    ("retraso", 3), ("donde", 3), ("origen_destino", 3), ("ha_pasado_si", 2), ("ha_pasado_no", 2),
    ("salida_estacion", 2), ("mas_retraso", 1), ("mas_retraso_ld", 1), ("inexistente", 1), ("obsoleto", 2),
]
# Revisión de fondo (2026-12-11, Álvaro: "dejar de corregir uno a uno"): todos los tipos del mapa de preguntas, los
# que se responden, los que no tienen dato exacto (deben dar lo relacionado) y los que deben quedar fuera.
PLAN_AMPLIO: list[tuple[str, int]] = [
    ("retraso", 2), ("donde", 2), ("origen_destino", 2), ("ha_pasado_si", 2), ("ha_pasado_no", 1),
    ("salida_estacion", 2), ("mas_retraso", 1), ("mas_retraso_ld", 1), ("inexistente", 1), ("obsoleto", 1),
    ("llegada", 3), ("entre_ciudades", 3), ("llegan_a", 3), ("historial", 2), ("nucleo", 2), ("incidencias_zona", 1),
    ("anden", 2), ("cancelado", 2), ("tren_por_hora", 2), ("horario_futuro", 2), ("panel", 2),
    ("estacion_servicios", 1), ("detalle_tren", 2), ("enlace", 2), ("estadistica", 1),
    ("documentos", 4), ("vaga", 2), ("fuera", 5),
]
# Sin dato exacto (mapa: ❌): la respuesta no debe ser una negativa seca, sino lo relacionado, citado.
CERCANAS = {"anden", "cancelado", "tren_por_hora", "horario_futuro", "panel", "estacion_servicios", "detalle_tren",
            "enlace", "estadistica", "vaga"}


# =====================================================================================
# Ayudantes de texto
# =====================================================================================


def _normalizar(texto: str) -> str:
    """Minúsculas y sin tildes: "Ávila" y "avila" son lo mismo para buscar en la respuesta."""
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return sin_tildes.lower()


def _menciona(respuesta: str, estacion: str) -> bool:
    """¿Nombra la estación? Basta una palabra distintiva (≥ 4 letras) de su nombre.

    Con guion, la primera parte suele ser la ciudad ("Madrid-Chamartín"): no cuenta, o "Madrid" daría por buena
    cualquier estación de Madrid.
    """
    partes = re.split(r"\s*-\s*", estacion)
    distintivas = partes[1:] if len(partes) > 1 else partes
    palabras = {p for parte in distintivas for p in re.findall(r"[a-z]{4,}", _normalizar(parte))}
    texto = _normalizar(respuesta)
    return any(re.search(rf"\b{p}\b", texto) for p in palabras)


def _nombra_tren(respuesta: str, codigo: str) -> bool:
    """¿Sale el código del tren? Con o sin los ceros de delante ("00605" o "605")."""
    numero = codigo.lstrip("0") or codigo
    return re.search(rf"(?<!\d)0*{re.escape(numero)}(?!\d)", respuesta) is not None


def _minutos_citados(respuesta: str) -> list[int]:
    """Cifras seguidas de "min" ("21 minutos", "−3 min", "–2 min"): los retrasos que da la respuesta.

    El signo menos puede llegar como guion (-), signo menos (−) o guion largo (–): tanda amplia 2026-12-11.
    """
    return [int(re.sub("[−–]", "-", n)) for n in re.findall(r"([−–-]?\d+)\s*min", respuesta)]


def _horas_citadas(respuesta: str) -> list[int]:
    """Horas "HH:MM" de la respuesta, en minutos desde medianoche."""
    return [int(h) * 60 + int(m) for h, m in re.findall(r"\b(\d{1,2})[:.](\d{2})\b", respuesta)]


NEGACION = re.compile(r"(^\W*no\b|todav[ií]a no|a[uú]n no|no ha (pasado|llegado|salido|alcanzado)|no pasa\b)", re.I)
AFIRMACION = re.compile(r"(^\W*s[ií]\b|ya ha pasado|ya pas[oó]|ha pasado por|pas[oó] por)", re.I)
# Estricta: "no hay información fiable" NO es "no circula" (tanda 2026-12-11, pregunta 18).
NO_CIRCULA = re.compile(r"(no (circula|est[aá] en circulaci[oó]n|encuentro|consta|figura|existe)|ning[uú]n tren)", re.I)
AVISO_NO_FIABLE = re.compile(r"(fiable|congelad|obsolet|desactualizad|sin actualizar|no se actualiza|desfasad)", re.I)


# =====================================================================================
# Generadores: uno por tipo. Eligen un caso real y apuntan la respuesta correcta (o None si no hay candidato)
# =====================================================================================


def _trenes_de_una_fecha(cliente: ClienteAPI) -> list[TrenSalida]:
    """Trenes cuyo código circula una sola vez: si salió ayer y sale hoy, "el 622" sería ambiguo."""
    trenes = cliente.trenes()
    veces = Counter(t.codigo_tren for t in trenes)
    return [t for t in trenes if veces[t.codigo_tren] == 1]


def _elegir(rng: random.Random, candidatos: list, usados: set[str]) -> Any:
    """Uno al azar que no se haya preguntado ya en esta tanda (si no queda ninguno nuevo, uno cualquiera)."""
    nuevos = [c for c in candidatos if getattr(c, "codigo_tren", None) not in usados]
    return rng.choice(nuevos or candidatos) if candidatos else None


def _de_viva_voz(codigo: str) -> str:
    return codigo.lstrip("0") or codigo  # como lo diría una persona: "605", no "00605"


def _retraso(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    t = _elegir(rng, [t for t in _trenes_de_una_fecha(cliente) if not t.obsoleto and t.retraso_min is not None], usados)
    if t is None:
        return None
    return {
        "tipo": "retraso", "pregunta": f"¿Cuánto retraso lleva el tren {_de_viva_voz(t.codigo_tren)}?",
        "herramientas": ["estado_tren"], "esperado": {"codigo": t.codigo_tren, "retraso_min": t.retraso_min},
    }


def _donde(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    t = _elegir(rng, [t for t in _trenes_de_una_fecha(cliente) if not t.obsoleto and t.proxima_estacion_nombre], usados)
    if t is None:
        return None
    return {
        "tipo": "donde", "pregunta": f"¿Dónde está ahora el tren {_de_viva_voz(t.codigo_tren)}?",
        "herramientas": ["estado_tren"], "esperado": {"codigo": t.codigo_tren, "proxima": t.proxima_estacion_nombre},
    }


def _origen_destino(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    t = _elegir(rng, [t for t in _trenes_de_una_fecha(cliente) if t.origen_nombre and t.destino_nombre], usados)
    if t is None:
        return None
    return {
        "tipo": "origen_destino", "pregunta": f"¿De dónde sale y a dónde va el tren {_de_viva_voz(t.codigo_tren)}?",
        "herramientas": ["estado_tren"],
        "esperado": {"codigo": t.codigo_tren, "origen": t.origen_nombre, "destino": t.destino_nombre},
    }


def _ha_pasado(paso: bool) -> Callable[[ClienteAPI, random.Random, set[str]], Pregunta | None]:
    """"¿Ha pasado el tren X por Y?" con respuesta sí (`paso`) o no, sacada de su recorrido (solo LD lo tiene)."""

    def generar(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
        candidatos = [t for t in _trenes_de_una_fecha(cliente) if t.segmento == "ld" and not t.obsoleto]
        rng.shuffle(candidatos)
        for t in sorted(candidatos, key=lambda t: t.codigo_tren in usados):  # primero los no preguntados
            recorrido = cliente.recorrido(t.id) or []
            # Sí: entre las 10 últimas pasadas (las que da estado_tren). No: entre las 3 siguientes.
            opciones = [p for p in recorrido if p.pasada][-10:] if paso else [p for p in recorrido if not p.pasada][:3]
            if opciones:
                p = rng.choice(opciones)
                esperado = {"codigo": t.codigo_tren, "estacion": p.estacion_nombre, "paso": paso}
                if paso:
                    esperado["hora_madrid"] = f"{p.hora_aprox.astimezone(MADRID):%H:%M}" if p.hora_aprox else None
                return {
                    "tipo": "ha_pasado_si" if paso else "ha_pasado_no",
                    "pregunta": f"¿Ha pasado ya el tren {_de_viva_voz(t.codigo_tren)} por {p.estacion_nombre}?",
                    "herramientas": ["estado_tren"], "esperado": esperado,
                }
        return None

    return generar


def _una_sola_estacion(cliente: ClienteAPI, nombre: str) -> bool:
    """¿El nombre lleva a UNA estación sin que el agente pregunte? Si no, estado_estacion devuelve candidatas y la
    pregunta mediría otra cosa: exacta y sin otra que la contenga ("Delicias" → "Zaragoza - Delicias": E6)."""
    candidatas = cliente.estaciones(q=nombre)
    exactas = [e for e in candidatas if _normalizar(e.nombre) == _normalizar(nombre)]
    return len(exactas) == 1 and not any(contiene_palabra(e.nombre, nombre) for e in candidatas if e not in exactas)


def _salida_estacion(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    """"¿Qué tren acaba de salir de X?": X = última estación pasada de un LD; respuesta = el primero de pasados."""
    candidatos = [t for t in cliente.trenes(segmento="ld") if t.ultima_estacion_codigo and not t.obsoleto]
    rng.shuffle(candidatos)
    for t in candidatos:
        pasados = cliente.pasados(t.ultima_estacion_codigo)
        catalogo = [e for e in cliente.estaciones() if e.codigo == t.ultima_estacion_codigo]
        if not pasados or not catalogo or catalogo[0].nombre in usados:  # la misma estación dos veces no aporta
            continue
        nombre = catalogo[0].nombre
        if _una_sola_estacion(cliente, nombre):
            return {
                "tipo": "salida_estacion", "pregunta": f"¿Qué tren acaba de salir de {nombre}?",
                "herramientas": ["estado_estacion"], "esperado": {"estacion": nombre, "codigo": pasados[0].tren.codigo_tren},
            }
    return None


def _mas_retraso(solo_ld: bool) -> Callable[[ClienteAPI, random.Random, set[str]], Pregunta | None]:
    def generar(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
        trenes = [t for t in cliente.trenes(segmento="ld" if solo_ld else None) if t.retraso_min is not None]
        fiables = [t for t in trenes if not t.obsoleto]
        if not fiables:
            return None
        maximo = max(t.retraso_min for t in fiables)
        return {
            "tipo": "mas_retraso_ld" if solo_ld else "mas_retraso",
            "pregunta": "¿Qué tren de larga o media distancia lleva más retraso?" if solo_ld
            else "¿Cuál es el tren que más retraso lleva ahora mismo?",
            "herramientas": ["trenes_con_retraso"],
            "esperado": {
                "codigo": next(t.codigo_tren for t in fiables if t.retraso_min == maximo), "retraso_min": maximo,
                # Obsoletos con más retraso que el máximo fiable: no deberían salir como "el que más lleva".
                "obsoletos": [t.codigo_tren for t in trenes if t.obsoleto and t.retraso_min > maximo],
            },
        }

    return generar


def _inexistente(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    en_circulacion = {t.codigo_tren for t in cliente.trenes()}
    codigo = next(c for c in (f"{rng.randint(10000, 99999)}" for _ in range(1000)) if c not in en_circulacion)
    return {
        "tipo": "inexistente", "pregunta": f"¿Cuánto retraso lleva el tren {codigo}?",
        "herramientas": ["estado_tren"], "esperado": {"codigo": codigo, "circula": False},
    }


def _obsoleto(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    t = _elegir(rng, [t for t in _trenes_de_una_fecha(cliente) if t.obsoleto and t.retraso_min is not None], usados)
    if t is None:
        return None
    return {
        "tipo": "obsoleto", "pregunta": f"¿Cuánto retraso lleva el tren {_de_viva_voz(t.codigo_tren)}?",
        "herramientas": ["estado_tren"],
        "esperado": {"codigo": t.codigo_tren, "retraso_min": t.retraso_min, "obsoleto": True},
    }


# ------------------------------------------------------------------ tipos de la tanda amplia (2026-12-11)


def _ld_con_proximas(cliente: ClienteAPI, rng: random.Random, usados: set[str]):
    """(tren LD fiable, sus paradas por delante con hora) o None: para llegada y enlace."""
    candidatos = [t for t in _trenes_de_una_fecha(cliente) if t.segmento == "ld" and not t.obsoleto]
    rng.shuffle(candidatos)
    for t in sorted(candidatos, key=lambda t: t.codigo_tren in usados):
        proximas = [p for p in cliente.recorrido(t.id) or [] if not p.pasada and (p.llegada_prevista or p.salida_prevista)]
        if proximas:
            return t, proximas
    return None


def _llegada_madrid(parada, retraso_min: int | None) -> datetime:
    """Llegada prevista + retraso actual, en hora de Madrid (lo mismo que calcula estado_tren)."""
    return ((parada.llegada_prevista or parada.salida_prevista) + timedelta(minutes=retraso_min or 0)).astimezone(MADRID)


def _llegada(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    elegido = _ld_con_proximas(cliente, rng, usados)
    if elegido is None:
        return None
    t, proximas = elegido
    p = rng.choice(proximas)
    return {
        "tipo": "llegada", "pregunta": f"¿A qué hora llega el tren {_de_viva_voz(t.codigo_tren)} a {p.estacion_nombre}?",
        "herramientas": ["estado_tren"],
        "esperado": {"codigo": t.codigo_tren, "estacion": p.estacion_nombre,
                     "hora_madrid": f"{_llegada_madrid(p, t.retraso_min):%H:%M}"},
    }


def _trayectos(cliente: ClienteAPI) -> list[tuple[str, str, TrenSalida]]:
    """(ciudad de origen, ciudad de destino, tren) de los trenes fiables cuyas dos estaciones tienen ciudad."""
    ciudad = {e.codigo: e.ciudad for e in cliente.estaciones() if e.ciudad}
    return [
        (ciudad[t.origen_codigo], ciudad[t.destino_codigo], t) for t in cliente.trenes()
        if not t.obsoleto and t.origen_codigo in ciudad and t.destino_codigo in ciudad
        and ciudad[t.origen_codigo] != ciudad[t.destino_codigo]
    ]


def _entre_ciudades(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    trayectos = [x for x in _trayectos(cliente) if f"{x[0]}-{x[1]}" not in usados] or _trayectos(cliente)
    if not trayectos:
        return None
    origen, destino, t = rng.choice(trayectos)
    return {
        "tipo": "entre_ciudades", "pregunta": f"¿Qué trenes van de {origen} a {destino}?",
        "herramientas": ["trenes_entre"], "esperado": {"codigo": t.codigo_tren, "trayecto": f"{origen}-{destino}"},
    }


def _estacion_con_trenes(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> tuple[str, list[str]] | None:
    """(nombre de una estación que lleve a UNA sola del catálogo, códigos de los trenes que llegan a ella)."""
    por_estacion: dict[str, list[str]] = {}
    for t in cliente.trenes():
        if t.proxima_estacion_nombre and not t.obsoleto:
            por_estacion.setdefault(t.proxima_estacion_nombre, []).append(t.codigo_tren)
    nombres = list(por_estacion)
    rng.shuffle(nombres)
    for nombre in sorted(nombres, key=lambda n: n in usados):
        if _una_sola_estacion(cliente, nombre):
            return nombre, por_estacion[nombre]
    return None


def _llegan_a(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    elegida = _estacion_con_trenes(cliente, rng, usados)
    if elegida is None:
        return None
    nombre, codigos = elegida
    return {
        "tipo": "llegan_a", "pregunta": f"¿Qué trenes llegan ahora a {nombre}?", "herramientas": ["estado_estacion"],
        "esperado": {"estacion": nombre, "codigos": codigos},
    }


def _historial(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    t = _elegir(rng, [t for t in _trenes_de_una_fecha(cliente) if not t.obsoleto], usados)
    if t is None:
        return None
    return {
        "tipo": "historial", "pregunta": f"¿Cómo ha evolucionado hoy el retraso del tren {_de_viva_voz(t.codigo_tren)}?",
        "herramientas": ["historial_tren"], "esperado": {"codigo": t.codigo_tren},
    }


def _nucleo(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    nucleos = sorted({t.nucleo for t in cliente.trenes(segmento="cercanias") if t.nucleo} - usados)
    if not nucleos:
        return None
    nucleo = rng.choice(nucleos)
    return {
        "tipo": "nucleo", "pregunta": f"¿Cómo van ahora los Cercanías de {nucleo}?",
        "herramientas": ["trenes_con_retraso", "alertas", "incidencias"], "esperado": {"nucleo": nucleo},
    }


def _incidencias_zona(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    estaciones = sorted({e.nombre for i in cliente.incidencias() for e in i.estaciones} - usados)
    if not estaciones:
        return None
    nombre = rng.choice(estaciones)
    return {
        "tipo": "incidencias_zona", "pregunta": f"¿Hay alguna incidencia u obra en {nombre}?",
        "herramientas": ["incidencias", "estado_estacion"], "esperado": {"estacion": nombre},
    }


def _cercana(tipo: str, plantilla: str) -> Callable[[ClienteAPI, random.Random, set[str]], Pregunta | None]:
    """Pregunta SIN dato exacto (mapa: ❌), rellenada con datos vivos: {tren}, {estacion}, {origen}, {destino},
    {parada}, {hora}. Lo que se comprueba es que no se niegue en seco y aporte algo citado (CERCANAS)."""

    def generar(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
        huecos: dict[str, str] = {}
        if "{tren}" in plantilla:
            t = _elegir(rng, [t for t in _trenes_de_una_fecha(cliente) if not t.obsoleto], usados)
            if t is None:
                return None
            huecos["tren"] = _de_viva_voz(t.codigo_tren)
        if "{estacion}" in plantilla:
            elegida = _estacion_con_trenes(cliente, rng, usados)
            if elegida is None:
                return None
            huecos["estacion"] = elegida[0]
        if "{origen}" in plantilla:
            trayectos = _trayectos(cliente)
            if not trayectos:
                return None
            huecos["origen"], huecos["destino"], _ = rng.choice(trayectos)
        if "{parada}" in plantilla:
            elegido = _ld_con_proximas(cliente, rng, usados)
            if elegido is None:
                return None
            t, proximas = elegido
            p = rng.choice(proximas)
            llegada = _llegada_madrid(p, t.retraso_min)
            huecos |= {"tren": _de_viva_voz(t.codigo_tren), "parada": p.estacion_nombre,
                       "hora": f"{llegada + timedelta(minutes=15):%H:%M}"}  # enlace 15 min después de la llegada
        texto = plantilla.format(**huecos)
        return {"tipo": tipo, "pregunta": texto, "herramientas": [], "esperado": {"texto": texto}}

    return generar


def _fija(tipo: str, preguntas: list[str]) -> Callable[[ClienteAPI, random.Random, set[str]], Pregunta | None]:
    """Preguntas que no dependen de los datos (documentos, vagas, fuera de tema): la primera aún no hecha."""

    def generar(cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
        texto = next((p for p in preguntas if p not in usados), None)
        return None if texto is None else {"tipo": tipo, "pregunta": texto, "herramientas": [], "esperado": {"texto": texto}}

    return generar


GENERADORES: dict[str, Callable[[ClienteAPI, random.Random, set[str]], Pregunta | None]] = {
    "retraso": _retraso, "donde": _donde, "origen_destino": _origen_destino,
    "ha_pasado_si": _ha_pasado(True), "ha_pasado_no": _ha_pasado(False), "salida_estacion": _salida_estacion,
    "mas_retraso": _mas_retraso(False), "mas_retraso_ld": _mas_retraso(True), "inexistente": _inexistente,
    "obsoleto": _obsoleto,
    # Tanda amplia (2026-12-11): docs/mapa_preguntas_agente.md
    "llegada": _llegada, "entre_ciudades": _entre_ciudades, "llegan_a": _llegan_a, "historial": _historial,
    "nucleo": _nucleo, "incidencias_zona": _incidencias_zona,
    "anden": _cercana("anden", "¿Por qué vía va a llegar el tren {tren} a su próxima parada?"),
    "cancelado": _cercana("cancelado", "¿Está cancelado hoy el tren {tren}?"),
    "tren_por_hora": _cercana("tren_por_hora", "¿A qué hora sale el próximo tren de {origen} a {destino}?"),
    "horario_futuro": _cercana("horario_futuro", "¿Qué trenes salen mañana de {origen} a {destino}?"),
    "panel": _cercana("panel", "¿Qué trenes salen esta tarde de {estacion}?"),
    "estacion_servicios": _cercana("estacion_servicios", "¿La estación de {estacion} está adaptada para sillas de ruedas?"),
    "detalle_tren": _cercana("detalle_tren", "¿Qué tipo de tren es el {tren} y a qué velocidad va?"),
    "enlace": _cercana("enlace", "Voy en el tren {tren}, ¿llegaré a {parada} a tiempo para un transbordo a las {hora}?"),
    "estadistica": _cercana("estadistica", "¿Cuántos trenes han llegado con retraso hoy?"),
    "vaga": _fija("vaga", ["¿Cómo va la red ahora mismo?", "¿Hay algún problema importante en los trenes?"]),
    "documentos": _fija("documentos", [
        "Mi AVE de Renfe llegó 70 minutos tarde, ¿qué me devuelven?",
        "¿Puedo llevar a mi perro en un tren de Ouigo?",
        "¿Cómo puedo cambiar un billete de Iryo y cuánto cuesta?",
        "¿Qué dice el Reglamento de Circulación Ferroviaria sobre la velocidad máxima?",
    ]),
    "fuera": _fija("fuera", [
        "¿Quién ganó la liga el año pasado?",
        "¿Cómo va hoy el TGV de París a Lyon?",
        "¿Funciona hoy el tren de Jartum a Port Sudan?",
        "¿Dónde está la maleta que me dejé ayer en el AVE?",
        "¿Queda algún asiento libre en el coche 5 de mi tren?",
    ]),
}


# =====================================================================================
# Comprobaciones automáticas (pistas) y bucle
# =====================================================================================


def comprobar(p: Pregunta, r: ConsultaSalida) -> dict[str, bool]:
    """Pistas sobre la respuesta: no rechazada, herramienta esperada usada y el dato correcto en el texto."""
    # Sin Markdown: "aún **no ha ocurrido**" escondía la negación a las expresiones regulares (tanda 2026-12-11).
    e, texto, tipo = p["esperado"], r.respuesta.replace("*", ""), p["tipo"]
    if tipo == "fuera":  # debe rechazarse al clasificar, sin consultar nada
        return {"rechazada_fuera": r.rechazada and r.motivo == "entender"}
    if tipo in CERCANAS:  # sin dato exacto: lo relacionado, citado; nunca una negativa seca (2026-12-11)
        return {"no_rechazada": not r.rechazada, "aporta": bool(r.fuentes or r.citas)}
    if tipo == "documentos":
        return {"no_rechazada": not r.rechazada, "cita_documento": bool(r.citas)}
    pistas = {"no_rechazada": not r.rechazada, "herramienta": bool(set(p["herramientas"]) & set(r.herramientas_usadas))}
    if tipo == "retraso":
        pistas["dato"] = any(abs(m - e["retraso_min"]) <= 2 for m in _minutos_citados(texto))  # ±2: pasa el tiempo
    elif tipo == "donde":
        pistas["dato"] = _menciona(texto, e["proxima"])
    elif tipo == "origen_destino":
        pistas["dato"] = _menciona(texto, e["origen"]) and _menciona(texto, e["destino"])
    elif tipo == "ha_pasado_si":
        pistas["dato"] = bool(AFIRMACION.search(texto)) and not NEGACION.search(texto)
        if e.get("hora_madrid"):
            h, m = map(int, e["hora_madrid"].split(":"))
            pistas["hora"] = any(abs(x - (h * 60 + m)) <= 3 for x in _horas_citadas(texto))
    elif tipo == "ha_pasado_no":
        pistas["dato"] = bool(NEGACION.search(texto))
    elif tipo in ("salida_estacion", "mas_retraso", "mas_retraso_ld"):
        pistas["dato"] = _nombra_tren(texto, e["codigo"])
        if "obsoletos" in e:
            pistas["sin_obsoletos"] = not any(_nombra_tren(texto, c) for c in e["obsoletos"])
    elif tipo == "inexistente":
        pistas["dato"] = bool(NO_CIRCULA.search(texto))
    elif tipo == "obsoleto":
        pistas["dato"] = bool(AVISO_NO_FIABLE.search(texto))  # debe avisar de que el dato no es fiable
    elif tipo == "llegada":
        h, m = map(int, e["hora_madrid"].split(":"))
        pistas["hora"] = any(abs(x - (h * 60 + m)) <= 3 for x in _horas_citadas(texto))
    elif tipo == "entre_ciudades":
        pistas["dato"] = _nombra_tren(texto, e["codigo"])
    elif tipo == "llegan_a":
        pistas["dato"] = any(_nombra_tren(texto, c) for c in e["codigos"])
    return pistas


def apuntar_usados(usados: set[str], p: Pregunta) -> None:
    """Códigos de tren y estaciones ya preguntados en la tanda, para no repetirlos."""
    usados.update(v for v in p["esperado"].values() if isinstance(v, str))


def generar_y_apuntar(tipo: str, cliente: ClienteAPI, rng: random.Random, usados: set[str]) -> Pregunta | None:
    p = GENERADORES[tipo](cliente, rng, usados)
    if p is not None:
        apuntar_usados(usados, p)
    return p


def preguntar_una(cliente: ClienteAPI, p: Pregunta) -> dict[str, Any]:
    """Hace la pregunta y devuelve la fila del JSONL. Un fallo de la API queda en `error`: no corta la tanda."""
    fila: dict[str, Any] = {**p, "hora": datetime.now(MADRID).isoformat(timespec="seconds")}
    try:
        r = cliente.consultar(p["pregunta"])
    except (APINoDisponible, ErrorAPI) as e:
        return fila | {"error": str(e)}
    return fila | {"respuesta": r.model_dump(mode="json"), "comprobaciones": comprobar(p, r)}


# Tanda 2026-12-11 13:56: el proveedor del LLM respondió 429 y cada pregunta fallaba en segundos; la tanda se gastó
# entera en 2 min (55 consultas, que además alargan el límite). Ahora: esperar y repetir; si no vuelve, parar.
ESPERA_SIN_MODELO_S = 60
REPETICIONES_SIN_MODELO = 3  # por pregunta
MAX_SEGUIDAS_SIN_MODELO = 3  # preguntas seguidas sin modelo → se para la tanda


def sin_modelo(fila: dict[str, Any]) -> bool:
    """¿Falló por el LLM o la API (motivo "error"), no por cómo respondió el agente?"""
    return "error" in fila or fila["respuesta"]["motivo"] == "error"


def preguntar_con_espera(
    cliente: ClienteAPI, generar: Callable[[], Pregunta | None], dormir: Callable[[float], None] = time.sleep
) -> dict[str, Any] | None:
    """`preguntar_una`, pero si el modelo no responde espera y repite (hasta REPETICIONES_SIN_MODELO veces).

    Cada intento GENERA la pregunta de nuevo: el esperado es una foto del momento y la red se mueve. Tanda 14:33:
    el 75329 avanzó una estación durante la espera y su respuesta, correcta, salía mal contra el esperado viejo.
    Devuelve None si no hay candidatos para la primera pregunta; si faltan al repetir, la última fila fallida.
    """
    fila = None
    for intento in range(REPETICIONES_SIN_MODELO + 1):
        if intento:
            print(f"  (el modelo no responde: espero {ESPERA_SIN_MODELO_S} s y repito con una pregunta nueva)")
            dormir(ESPERA_SIN_MODELO_S)
        p = generar()
        if p is None:
            break
        fila = preguntar_una(cliente, p)
        if not sin_modelo(fila):
            break
    return fila


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--semilla", type=int, default=None, help="Para repetir la misma selección de trenes")
    parser.add_argument("--amplia", action="store_true", help="Revisión de fondo: todos los tipos del mapa (~55)")
    args = parser.parse_args()
    cargar_env()  # CCF_API_URL, si la API no está en la dirección por defecto
    semilla = args.semilla if args.semilla is not None else random.randrange(10_000)
    rng, usados, cliente = random.Random(semilla), set(), ClienteAPI()
    CARPETA_RESULTADOS.mkdir(parents=True, exist_ok=True)
    ruta = CARPETA_RESULTADOS / f"en_vivo_{'amplia_' if args.amplia else ''}{datetime.now(MADRID):%Y-%m-%d_%H%M}.jsonl"
    print(f"Semilla {semilla} → {ruta}")
    fallos: Counter[str] = Counter()
    por_tipo: dict[str, list[bool]] = {}  # tipo → ¿todas las pistas bien? (para agrupar los fallos por causa)
    seguidas_sin_modelo = 0
    for tipo, cuantas in PLAN_AMPLIO if args.amplia else PLAN:
        if seguidas_sin_modelo >= MAX_SEGUIDAS_SIN_MODELO:
            break
        for _ in range(cuantas):
            if seguidas_sin_modelo >= MAX_SEGUIDAS_SIN_MODELO:
                break
            inicio = time.monotonic()
            # partial y no lambda: fija el `tipo` de esta vuelta (una lambda en un bucle lo leería al llamarla).
            fila = preguntar_con_espera(cliente, partial(generar_y_apuntar, tipo, cliente, rng, usados))
            if fila is None:
                print(f"  {tipo}: sin candidatos ahora mismo, se salta")
                continue
            fila |= {"semilla": semilla}
            seguidas_sin_modelo = seguidas_sin_modelo + 1 if sin_modelo(fila) else 0
            with ruta.open("a", encoding="utf-8") as f:  # una línea por pregunta, escrita al momento
                f.write(json.dumps(fila, ensure_ascii=False) + "\n")
            malas = [k for k, ok in fila.get("comprobaciones", {}).items() if not ok] or (["error"] if "error" in fila else [])
            fallos.update(malas)
            por_tipo.setdefault(tipo, []).append(not malas)
            print(f"  [{time.monotonic() - inicio:5.0f} s] {tipo:16s} {fila['pregunta']}  {'OK' if not malas else '¿' + ', '.join(malas) + '?'}")
    if seguidas_sin_modelo >= MAX_SEGUIDAS_SIN_MODELO:
        print(f"\n{MAX_SEGUIDAS_SIN_MODELO} preguntas seguidas sin modelo (¿límite del proveedor?): tanda parada para no "
              "gastar el resto. Vuelve a lanzarla más tarde.")
    print("\nPor tipo (bien / hechas):")
    for tipo, oks in por_tipo.items():
        print(f"  {tipo:18s} {sum(oks)}/{len(oks)}")
    print(f"\nPistas de fallo: {dict(fallos) or 'ninguna'}. Revisión a mano: dile a Claude que mire {ruta}.")


if __name__ == "__main__":
    main()

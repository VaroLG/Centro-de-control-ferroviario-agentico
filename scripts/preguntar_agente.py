"""Preguntas autogeneradas al agente con datos REALES, para encontrar fallos (revisión continua, 2026-12-11).

Para qué: el chat fallaba en preguntas normales ("¿qué tren lleva más retraso?" → un tren congelado). En vez de
esperar a toparse con los fallos, este script hace 20 preguntas de los tipos habituales sobre trenes y estaciones
que existen AHORA y apunta cuál sería la respuesta correcta. Claude revisa después el JSONL (y las conversaciones
en data/conversaciones.db) y convierte cada fallo en un test y un arreglo.

Uso (con `uv run ccf-todo` arrancado en otra terminal; tarda unos 25 min con el razonamiento del Ultra):
    uv run python scripts/preguntar_agente.py              # semilla al azar (queda apuntada en cada línea)
    uv run python scripts/preguntar_agente.py --semilla 7  # repetir la misma selección de trenes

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
from datetime import datetime
from pathlib import Path
from typing import Any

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
    """Cifras seguidas de "min" ("21 minutos", "−3 min"): los retrasos que da la respuesta."""
    return [int(n.replace("−", "-")) for n in re.findall(r"([−-]?\d+)\s*min", respuesta)]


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
        # El nombre debe llevar a UNA estación: si no, estado_estacion devuelve candidatas y el agente pregunta.
        exactas = [e for e in cliente.estaciones(q=nombre) if _normalizar(e.nombre) == _normalizar(nombre)]
        if len(exactas) == 1:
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


GENERADORES: dict[str, Callable[[ClienteAPI, random.Random, set[str]], Pregunta | None]] = {
    "retraso": _retraso, "donde": _donde, "origen_destino": _origen_destino,
    "ha_pasado_si": _ha_pasado(True), "ha_pasado_no": _ha_pasado(False), "salida_estacion": _salida_estacion,
    "mas_retraso": _mas_retraso(False), "mas_retraso_ld": _mas_retraso(True), "inexistente": _inexistente,
    "obsoleto": _obsoleto,
}


# =====================================================================================
# Comprobaciones automáticas (pistas) y bucle
# =====================================================================================


def comprobar(p: Pregunta, r: ConsultaSalida) -> dict[str, bool]:
    """Pistas sobre la respuesta: no rechazada, herramienta esperada usada y el dato correcto en el texto."""
    # Sin Markdown: "aún **no ha ocurrido**" escondía la negación a las expresiones regulares (tanda 2026-12-11).
    e, texto, tipo = p["esperado"], r.respuesta.replace("*", ""), p["tipo"]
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
    return pistas


def apuntar_usados(usados: set[str], p: Pregunta) -> None:
    """Códigos de tren y estaciones ya preguntados en la tanda, para no repetirlos."""
    usados.update(v for v in p["esperado"].values() if isinstance(v, str))


def preguntar_una(cliente: ClienteAPI, p: Pregunta) -> dict[str, Any]:
    """Hace la pregunta y devuelve la fila del JSONL. Un fallo de la API queda en `error`: no corta la tanda."""
    fila: dict[str, Any] = {**p, "hora": datetime.now(MADRID).isoformat(timespec="seconds")}
    try:
        r = cliente.consultar(p["pregunta"])
    except (APINoDisponible, ErrorAPI) as e:
        return fila | {"error": str(e)}
    return fila | {"respuesta": r.model_dump(mode="json"), "comprobaciones": comprobar(p, r)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--semilla", type=int, default=None, help="Para repetir la misma selección de trenes")
    args = parser.parse_args()
    cargar_env()  # CCF_API_URL, si la API no está en la dirección por defecto
    semilla = args.semilla if args.semilla is not None else random.randrange(10_000)
    rng, usados, cliente = random.Random(semilla), set(), ClienteAPI()
    CARPETA_RESULTADOS.mkdir(parents=True, exist_ok=True)
    ruta = CARPETA_RESULTADOS / f"en_vivo_{datetime.now(MADRID):%Y-%m-%d_%H%M}.jsonl"
    print(f"Semilla {semilla} → {ruta}")
    fallos: Counter[str] = Counter()
    for tipo, cuantas in PLAN:
        for _ in range(cuantas):
            p = GENERADORES[tipo](cliente, rng, usados)
            if p is None:
                print(f"  {tipo}: sin candidatos ahora mismo, se salta")
                continue
            apuntar_usados(usados, p)
            inicio = time.monotonic()
            fila = preguntar_una(cliente, p) | {"semilla": semilla}
            with ruta.open("a", encoding="utf-8") as f:  # una línea por pregunta, escrita al momento
                f.write(json.dumps(fila, ensure_ascii=False) + "\n")
            malas = [k for k, ok in fila.get("comprobaciones", {}).items() if not ok] or (["error"] if "error" in fila else [])
            fallos.update(malas)
            print(f"  [{time.monotonic() - inicio:5.0f} s] {tipo:16s} {p['pregunta']}  {'OK' if not malas else '¿' + ', '.join(malas) + '?'}")
    print(f"\nPistas de fallo: {dict(fallos) or 'ninguna'}. Revisión a mano: dile a Claude que mire {ruta}.")


if __name__ == "__main__":
    main()

"""Auditoría de las herramientas del agente SIN el LLM: lo que le confundiría, visto antes de que pregunte nadie.

Para qué (2026-12-11): casi todos los fallos de la primera tanda de preguntas (scripts/preguntar_agente.py) estaban
ya en lo que devuelven las herramientas: horas imposibles, trenes con dato no fiable sin aviso, nombres de estación
que no se encuentran. Esto se puede ver sin el modelo, en segundos y gratis: se levanta la API en memoria sobre la
base, se ejecutan las herramientas como las ejecutaría el agente y se cuentan los casos raros.

Uso (sin ccf-todo; lee la base, no escribe nada):
    uv run python scripts/auditar_herramientas.py                      # data/ccf.db
    uv run python scripts/auditar_herramientas.py --base copia.db      # otra base (Claude usa una copia)

Escribe el informe en data/evaluacion/resultados/auditoria_<fecha_hora>.md y lo muestra. Es una lista de pistas:
cada una se revisa a mano antes de convertirla en un arreglo.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool

from ccf.agentes.herramientas import Herramientas
from ccf.api.app import crear_app
from ccf.cliente_api import ClienteAPI
from ccf.processing.normalizacion import MADRID
from ccf.storage.conexion import crear_motor

CARPETA_RESULTADOS = Path("data/evaluacion/resultados")

# Cómo nombraría una persona las estaciones: ciudades, nombres cortos y en castellano (Gerona, Lérida…).
NOMBRES_HABITUALES = [
    "Atocha", "Puerta de Atocha", "Chamartín", "Madrid", "Sants", "Barcelona", "Plaza de Cataluña", "Zaragoza",
    "Delicias", "Valencia", "Joaquín Sorolla", "Sevilla", "Santa Justa", "Bilbao", "Abando", "Málaga", "Granada",
    "A Coruña", "La Coruña", "Santiago", "Vigo", "León", "Córdoba", "Alicante", "Murcia", "Girona", "Gerona",
    "Tarragona", "Lleida", "Lérida", "Valladolid", "Salamanca", "Ávila", "Segovia", "Toledo", "Cuenca", "Albacete",
    "Cádiz", "Huelva", "Badajoz", "Cáceres", "Mérida", "Oviedo", "Gijón", "Santander", "San Sebastián", "Donostia",
    "Pamplona", "Logroño", "Burgos", "Ourense", "Orense", "Lugo", "Pontevedra", "Huesca", "Teruel", "Castellón",
    "Almería", "Jaén", "Ciudad Real", "Guadalajara", "Antequera", "Figueres", "Cartagena", "Getafe", "Elche", "Jerez",
]


def auditar(herramientas: Herramientas, cliente: ClienteAPI, nombres: list[str] = NOMBRES_HABITUALES) -> dict[str, Any]:
    """Ejecuta las herramientas y devuelve los casos raros, agrupados (estaciones, trenes, notas)."""
    estaciones: dict[str, Any] = {"resuelta": {}, "candidatas": {}, "no_existe": []}
    for nombre in nombres:
        r = herramientas.ejecutar("estado_estacion", {"nombre": nombre})
        if r.error:
            estaciones["no_existe"].append(nombre)
        elif r.datos and "estacion" in r.datos[0]:
            estaciones["resuelta"][nombre] = r.datos[0]["estacion"]["nombre"]
        else:  # ambigua: el agente tendrá que preguntar; con nombres repetidos, para siempre
            estaciones["candidatas"][nombre] = [d["nombre"] for d in r.datos]
    repetidos = Counter(e.nombre for e in cliente.estaciones())
    estaciones["nombres_repetidos_en_catalogo"] = sorted(n for n, k in repetidos.items() if k > 1)

    todos = cliente.trenes()
    veces = Counter(t.codigo_tren for t in todos)
    trenes: dict[str, list[str]] = {
        "no_fiables": [], "con_recorrido": [], "proxima_fuera_del_recorrido": [], "pasadas_sin_hora": [],
        "sin_ultima_estacion": [], "parados_en_destino": [],
        "codigos_en_varias_fechas": sorted(c for c, k in veces.items() if k > 1),
    }
    for t in todos:
        if t.obsoleto:
            trenes["no_fiables"].append(t.codigo_tren)
        elif t.ultima_estacion_codigo is None:
            trenes["sin_ultima_estacion"].append(t.codigo_tren)
        if t.proxima_estacion_codigo and t.proxima_estacion_codigo == t.ultima_estacion_codigo == t.destino_codigo:
            trenes["parados_en_destino"].append(t.codigo_tren)  # ¿llegó y Radar lo sigue dando?
        recorrido = cliente.recorrido(t.id) or []
        if recorrido:
            trenes["con_recorrido"].append(t.codigo_tren)
            if t.proxima_estacion_codigo and t.proxima_estacion_codigo not in {p.estacion_codigo for p in recorrido}:
                trenes["proxima_fuera_del_recorrido"].append(t.codigo_tren)  # no se puede decir por dónde ha pasado
            if any(p.pasada and p.hora_aprox is None for p in recorrido):
                trenes["pasadas_sin_hora"].append(t.codigo_tren)

    # Una lista FILTRADA (solo Cercanías) no es "toda la red": la nota no debe decir eso.
    nota = herramientas.ejecutar("trenes_con_retraso", {"segmento": "cercanias", "minimo": 0}).nota or ""
    notas = {"trenes_con_retraso_cercanias": nota if "toda la red" in nota else None}

    # Los resultados más largos (tokens para el LLM): estado_estacion de las estaciones con más trenes.
    por_estacion = Counter(t.proxima_estacion_nombre for t in todos if t.proxima_estacion_nombre)
    tamanos = []
    for nombre, _ in por_estacion.most_common(5):
        r = herramientas.ejecutar("estado_estacion", {"nombre": nombre})
        tamanos.append((nombre, len(json.dumps(r.datos, ensure_ascii=False))))
    return {"trenes_en_circulacion": len(todos), "estaciones": estaciones, "trenes": trenes, "notas": notas,
            "resultados_mas_largos": tamanos}


def informe(a: dict[str, Any]) -> str:
    """El resultado de `auditar` como markdown legible."""
    hora = datetime.now(MADRID).strftime("%Y-%m-%d %H:%M")
    e, t = a["estaciones"], a["trenes"]
    lineas = [f"# Auditoría de herramientas ({hora}, {a['trenes_en_circulacion']} trenes en circulación)", "",
              "## Estaciones (nombres que escribiría una persona)",
              f"- No existen ({len(e['no_existe'])}): {', '.join(e['no_existe']) or '-'}",
              f"- Nombres repetidos en el catálogo: {', '.join(e['nombres_repetidos_en_catalogo']) or '-'}",
              f"- Ambiguas ({len(e['candidatas'])}): el agente tendrá que preguntar"]
    lineas += [f"  - {n}: {len(c)} candidatas → {', '.join(c[:6])}{'…' if len(c) > 6 else ''}" for n, c in e["candidatas"].items()]
    lineas += [f"- Resueltas ({len(e['resuelta'])}): " + "; ".join(f"{n} → {r}" for n, r in e["resuelta"].items()), "",
               "## Trenes"]
    lineas += [f"- {clave.replace('_', ' ')} ({len(codigos)}): {', '.join(codigos[:15]) or '-'}" for clave, codigos in t.items()]
    lineas += ["", "## Notas", *(f"- {k}: {v or 'bien'}" for k, v in a["notas"].items()), "",
               "## Resultados más largos (caracteres que ve el LLM)",
               *(f"- estado_estacion({n!r}): {c}" for n, c in a["resultados_mas_largos"])]
    return "\n".join(lineas) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", type=Path, default=Path("data/ccf.db"), help="Base SQLite que auditar")
    args = parser.parse_args()
    motor = crear_motor(f"sqlite:///{args.base}", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with TestClient(crear_app(motor, agente=None)) as http:  # la API en memoria: sin ccf-todo
        cliente = ClienteAPI(http=http)
        herramientas = Herramientas(cliente, buscar=lambda *a: None, ahora=lambda: datetime.now(UTC), glosario={})
        texto = informe(auditar(herramientas, cliente))
    CARPETA_RESULTADOS.mkdir(parents=True, exist_ok=True)
    ruta = CARPETA_RESULTADOS / f"auditoria_{datetime.now(MADRID):%Y-%m-%d_%H%M}.md"
    ruta.write_text(texto, encoding="utf-8")
    print(texto + f"\n(guardado en {ruta})")


if __name__ == "__main__":
    main()

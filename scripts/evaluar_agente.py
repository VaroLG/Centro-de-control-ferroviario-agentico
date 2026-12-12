"""Evaluación del agente con el modelo real sobre un escenario FIJO (Tarea 10; diseno_agentes A15).

Qué hace: carga data/evaluacion/escenario_agente.yaml en una base en memoria, levanta la API sobre ella (TestClient,
sin ccf-todo) con un agente que usa el LLM de la configuración (LLM_* del .env) y el RAG real, y hace las preguntas
de data/evaluacion/preguntas_agente.yaml. Cada pregunta puede tener varios turnos (misma conversación); se puntúa la
última respuesta con ccf.evaluacion_agente.puntuar.

Uso (con LLM_PROVIDER=nvidia y LLM_API_KEY en el .env; unas 32 preguntas, ~40 min con el razonamiento del Ultra):
    uv run python scripts/evaluar_agente.py
    uv run python scripts/evaluar_agente.py --salida data/evaluacion/resultados/agente_X.jsonl   # reanudar esa

Reanudable, como evaluar_rag.py: una línea por pregunta en el JSONL, escrita al momento; si se corta, al volver a
lanzarlo con la misma --salida salta los `id` ya guardados. Si el modelo no responde (429 del proveedor), espera
60 s y repite la pregunta (3 veces); si no vuelve, NO la guarda (al reanudar se repite) y tras 3 seguidas para. Al acabar escribe el resumen (aciertos por pista y por
categoría, latencia p50/p95, tokens por pregunta) junto al JSONL, con extensión .md: va al ADR 0012.

Sin clave se puede probar con LLM_PROVIDER=falso y --sin-rag (lo hace tests/unit/test_agentes_evaluacion.py).
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.pool import StaticPool

from ccf import config
from ccf.agentes.grafo import construir_grafo
from ccf.agentes.herramientas import Herramientas
from ccf.agentes.llm import crear_llm
from ccf.agentes.modelos import RespuestaAgente
from ccf.agentes.servicio import ServicioAgente
from ccf.api import dependencias
from ccf.api.app import crear_app
from ccf.cliente_api import ClienteAPI
from ccf.evaluacion_agente import cargar_escenario, puntuar
from ccf.processing.normalizacion import MADRID
from ccf.storage.conexion import crear_motor

CARPETA_RESULTADOS = Path("data/evaluacion/resultados")
PREGUNTAS = Path("data/evaluacion/preguntas_agente.yaml")
ESCENARIO = Path("data/evaluacion/escenario_agente.yaml")


# Como preguntar_agente.py (tanda 2026-12-11 13:56). Aquí se repite la MISMA pregunta: el escenario tiene la hora parada.
ESPERA_SIN_MODELO_S = 60
REPETICIONES_SIN_MODELO = 3  # por pregunta
MAX_SEGUIDAS_SIN_MODELO = 3  # preguntas seguidas sin modelo → se para


def preguntar(
    servicio: ServicioAgente, p: dict[str, Any], dormir: Callable[[float], None] = time.sleep
) -> RespuestaAgente | None:
    """Los turnos de `p` en una conversación nueva; devuelve la última respuesta.

    Si el modelo no responde en algún turno (motivo "error": LLM caído o tiempo agotado), espera y repite la
    conversación entera. None si no vuelve: guardarla contaría un fallo del proveedor como fallo del agente.
    """
    for intento in range(REPETICIONES_SIN_MODELO + 1):
        if intento:
            print(f"  (el modelo no responde: espero {ESPERA_SIN_MODELO_S} s y repito {p.get('id', '')})")
            dormir(ESPERA_SIN_MODELO_S)
        conversacion = None
        for turno in p["turnos"]:
            respuesta = servicio.consultar(turno, conversacion).respuesta
            if respuesta.motivo == "error":
                break
            conversacion = respuesta.conversacion_id
        else:  # sin break: todos los turnos respondidos
            return respuesta
    return None


def _sin_rag(*_: Any) -> Any:
    raise RuntimeError("RAG desactivado (--sin-rag)")  # buscar_procedimientos lo devuelve como error, sin excepción


def resumen(filas: list[dict[str, Any]]) -> str:
    """Aciertos por pista (total y por categoría), latencia y tokens, en markdown."""
    def porcentaje(puntos: list[bool]) -> str:
        return f"{sum(puntos)}/{len(puntos)} ({100 * sum(puntos) / len(puntos):.0f} %)" if puntos else "-"

    claves = sorted({k for f in filas for k in f["puntos"]})
    lineas = [f"# Evaluación del agente: {len(filas)} preguntas", "", "## Total"]
    lineas += [f"- {k}: {porcentaje([f['puntos'][k] for f in filas if k in f['puntos']])}" for k in claves]
    por_categoria: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in filas:
        por_categoria[f["categoria"]].append(f)
    lineas += ["", "## Por categoría", "", "| categoría | n | " + " | ".join(claves) + " |",
               "|---|---|" + "---|" * len(claves)]
    for categoria, grupo in por_categoria.items():
        celdas = [porcentaje([f["puntos"][k] for f in grupo if k in f["puntos"]]) for k in claves]
        lineas.append(f"| {categoria} | {len(grupo)} | " + " | ".join(celdas) + " |")
    latencias = sorted(f["respuesta"]["latencia_ms"] / 1000 for f in filas)
    tokens = [f["respuesta"]["tokens_entrada"] + f["respuesta"]["tokens_salida"] for f in filas]
    p95 = latencias[min(len(latencias) - 1, int(0.95 * len(latencias)))]
    lineas += ["", f"Latencia: p50 {statistics.median(latencias):.0f} s · p95 {p95:.0f} s · "
               f"tokens por pregunta (media): {statistics.mean(tokens):.0f}",
               "", "## Fallos (alguna pista en falso)"]
    lineas += [f"- {f['id']} ({', '.join(k for k, ok in f['puntos'].items() if not ok)}): "
               f"{f['respuesta']['respuesta'][:160]!r}" for f in filas if not all(f["puntos"].values())]
    return "\n".join(lineas) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--preguntas", type=Path, default=PREGUNTAS)
    parser.add_argument("--escenario", type=Path, default=ESCENARIO)
    parser.add_argument("--salida", type=Path, help="JSONL de resultados (si existe, se reanuda)")
    parser.add_argument("--sin-rag", action="store_true", help="Sin Qdrant ni modelos de embeddings (pruebas)")
    args = parser.parse_args(argv)
    config.cargar_env()
    preguntas = yaml.safe_load(args.preguntas.read_text(encoding="utf-8"))["preguntas"]

    llm = crear_llm()  # lo primero: sin configuración no tiene sentido montar nada más
    modelo = getattr(llm, "model_name", None) or llm._llm_type
    salida = args.salida or CARPETA_RESULTADOS / (
        f"agente_{re.sub(r'[^A-Za-z0-9.-]+', '-', modelo)}_{datetime.now(MADRID):%Y-%m-%d_%H%M}.jsonl"
    )
    hechas = {json.loads(linea)["id"] for linea in salida.read_text(encoding="utf-8").splitlines()} if salida.exists() else set()
    if args.sin_rag:
        buscar = _sin_rag
    else:
        from ccf.rag.busqueda import buscar  # importado aquí: carga Qdrant y los modelos (lento, extra rag-modelos)

    motor = crear_motor("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    ahora = cargar_escenario(args.escenario, motor)
    app = crear_app(motor, agente=None)
    app.dependency_overrides[dependencias.ahora] = lambda: ahora  # la API vive en la hora del escenario
    salida.parent.mkdir(parents=True, exist_ok=True)
    print(f"{len(preguntas) - len(hechas)} preguntas por hacer ({len(hechas)} ya hechas) → {salida}")
    with TestClient(app) as http:  # el agente lee los datos por HTTP (A4), de esta misma API en memoria
        herramientas = Herramientas(ClienteAPI(http=http), buscar, ahora=lambda: ahora)
        checkpointer = InMemorySaver()  # conversaciones solo en memoria: la evaluación no toca data/conversaciones.db
        grafo = construir_grafo(llm, herramientas, checkpointer, herramientas.glosario, lambda: ahora)
        servicio = ServicioAgente(grafo, checkpointer, config.llm_proveedor(), modelo)
        seguidas_sin_modelo = 0
        try:
            for p in preguntas:
                if p["id"] in hechas:
                    continue
                respuesta = preguntar(servicio, p)
                if respuesta is None:
                    seguidas_sin_modelo += 1
                    print(f"  {p['id']:6s} sin modelo: no se guarda (al reanudar se repite)")
                    if seguidas_sin_modelo >= MAX_SEGUIDAS_SIN_MODELO:
                        print(f"{MAX_SEGUIDAS_SIN_MODELO} seguidas sin modelo (¿límite del proveedor?): paro. "
                              f"Reanuda más tarde con --salida {salida}")
                        break
                    continue
                seguidas_sin_modelo = 0
                fila = {"id": p["id"], "categoria": p["categoria"], "turnos": p["turnos"], "espera": p["espera"],
                        "respuesta": respuesta.model_dump(mode="json"), "puntos": puntuar(p, respuesta)}
                with salida.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(fila, ensure_ascii=False) + "\n")
                fallos = [k for k, ok in fila["puntos"].items() if not ok]
                print(f"  {p['id']:6s} {respuesta.latencia_ms / 1000:5.0f} s  {'OK' if not fallos else '¿' + ', '.join(fallos) + '?'}")
        finally:
            servicio.cerrar()

    if not salida.exists():  # ninguna pregunta respondida
        return
    filas = [json.loads(linea) for linea in salida.read_text(encoding="utf-8").splitlines()]
    texto = resumen(filas)
    salida.with_suffix(".md").write_text(texto, encoding="utf-8")
    print("\n" + texto)


if __name__ == "__main__":
    main()

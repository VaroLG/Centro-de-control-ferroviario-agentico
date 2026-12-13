"""Aplicación FastAPI del centro de control (fase 4, ADR 0004 y ADR 0008).

Arranque:   uv run ccf-api                 (lee .env; escucha en CCF_API_HOST:CCF_API_PUERTO)
Desarrollo: uv run uvicorn ccf.api.app:crear_app --factory --reload
Documentación interactiva: http://127.0.0.1:8000/docs (OpenAPI en /openapi.json)

Piezas:
- `crear_app()` es una "fábrica": cada llamada construye una app nueva. Los tests crean la suya con una
  base de prueba (`crear_app(motor)`) sin tocar la de verdad.
- El motor de la base se crea en el `lifespan` (al arrancar el servidor) y se cierra al pararlo.
  Las rutas lo usan a través de la dependencia `conexion` (dependencias.py).
- Cada petición se mide (peticiones, latencias, errores) y se expone en GET /metrics para Prometheus.
- El agente (fase 7) vive en `app.state.agente`: se crea en el `lifespan` si están el extra `agentes` y LLM_*;
  si no, queda en None y /consulta responde 503 (la API arranca igual).
- La API solo LEE, salvo PUT /umbrales. Quien escribe la base es `ccf-sondeo` (otro proceso): en
  SQLite, el modo WAL permite que ambos trabajen a la vez (ADR 0006).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI
from sqlalchemy import Engine

from ccf.api.metricas import instalar_metricas
from ccf.api.rutas import alertas, cancelaciones, consulta, estaciones, incidencias, salud, trenes, umbrales
from ccf.config import api_host, api_puerto, cargar_env
from ccf.observability.logs import configurar_logging
from ccf.storage.conexion import comprobar_esquema, crear_motor

DESCRIPCION = """
API del centro de control ferroviario: estado de la red española (Larga/Media distancia y Cercanías),
incidencias, alertas detectadas y configuración de la detección.

- Las horas van siempre en **UTC** con zona (ISO 8601).
- Solo `PUT /umbrales/{segmento}` escribe, y exige la cabecera **X-API-Key** (botón *Authorize*).
- Datos: RadarDeTrenes, Trenalia (CC BY 4.0) y Renfe Data (ver docs/fuentes_datos.md).
"""

# Grupos de /docs, en este orden y con su descripción.
ETIQUETAS = [
    {"name": "trenes", "description": "Estado actual de los trenes en circulación"},
    {"name": "estaciones", "description": "Catálogo de estaciones"},
    {"name": "incidencias", "description": "Avisos e incidencias de ADIF y Renfe (vía Trenalia)"},
    {"name": "cancelaciones", "description": "Trenes que Renfe Data publica como cancelados"},
    {"name": "alertas", "description": "Anomalías detectadas por las reglas (sin LLM): activas e histórico"},
    {"name": "umbrales", "description": "Umbrales de las alertas de retraso, configurables"},
    {"name": "agente", "description": "Preguntas en lenguaje natural sobre la red y la normativa (con citas)"},
    {"name": "salud", "description": "Estado de la API, de la llegada de datos y métricas para Prometheus"},
]

log = logging.getLogger(__name__)
POR_DEFECTO: Any = object()  # "crea el agente de verdad"; None ya significa "sin agente"


def _agente_por_defecto() -> Any:
    """El agente según LLM_*, o None con un aviso en el log si falta el extra o la configuración (A3)."""
    try:  # importado aquí: sin el extra `agentes` (langchain), la API arranca igual
        from ccf.agentes.llm import LLMNoConfigurado
        from ccf.agentes.servicio import crear_servicio_por_defecto
    except ImportError as error:
        log.warning("Agente desactivado: falta el extra `agentes` (%s). /consulta responderá 503", error)
        return None
    try:
        return crear_servicio_por_defecto()
    except LLMNoConfigurado as error:
        log.warning("Agente desactivado: %s. /consulta responderá 503", error)
        return None


def crear_app(motor: Engine | None = None, agente: Any = POR_DEFECTO) -> FastAPI:
    """Construye la app. `motor`: base a usar (los tests pasan una de prueba); None = la de DATABASE_URL.
    `agente`: `ServicioAgente` a usar; None = sin agente (503); POR_DEFECTO = el de LLM_* (lee la configuración
    y abre data/conversaciones.db: los tests pasan None y, si lo necesitan, asignan después `app.state.agente`)."""

    # lifespan: lo que va antes del `yield` se ejecuta al arrancar el servidor y lo de después, al pararlo.
    # Es el sitio para crear recursos caros que se comparten entre peticiones (aquí, el motor y su pool).
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        propio = motor is None  # solo cerramos el motor si lo hemos creado nosotros
        app.state.motor = crear_motor() if propio else motor
        agente_propio = agente is POR_DEFECTO
        app.state.agente = _agente_por_defecto() if agente_propio else agente
        if app.state.agente is not None:  # sin agente, sus series no existen: no se inventan a 0
            app.state.metricas.preparar_agente(app.state.agente.modelo)
        try:
            yield
        finally:
            if propio:
                app.state.motor.dispose()
            if agente_propio and app.state.agente is not None:
                app.state.agente.cerrar()

    app = FastAPI(
        title="Centro de control ferroviario",
        version="0.1.0",
        description=DESCRIPCION,
        openapi_tags=ETIQUETAS,
        lifespan=lifespan,
    )
    for modulo in (trenes, estaciones, incidencias, cancelaciones, alertas, umbrales, consulta, salud):
        app.include_router(modulo.router)
    # Métricas de peticiones, latencias y errores en GET /metrics (metricas.py). Se guardan en app.state
    # para que los tests puedan leerlas.
    app.state.metricas = instalar_metricas(app)
    return app


def main() -> None:
    """Punto de entrada de `uv run ccf-api`."""
    cargar_env()  # .env -> variables de entorno (antes de leer ningún ajuste)
    configurar_logging()
    # Comprobar el esquema ANTES de servir: si falta una migración, mejor un error claro al arrancar.
    motor = crear_motor()
    comprobar_esquema(motor)
    # log_config=None: uvicorn no instala su propio formato y sus logs (peticiones, arranque) salen por
    # nuestro logging, en JSON como el resto (observability/logs.py).
    uvicorn.run(crear_app(motor), host=api_host(), port=api_puerto(), log_config=None)


if __name__ == "__main__":
    main()

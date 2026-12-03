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
- La API solo LEE, salvo PUT /umbrales. Quien escribe la base es `ccf-sondeo` (otro proceso): en
  SQLite, el modo WAL permite que ambos trabajen a la vez (ADR 0006).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from sqlalchemy import Engine

from ccf.api.metricas import instalar_metricas
from ccf.api.rutas import alertas, estaciones, incidencias, salud, trenes, umbrales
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
    {"name": "alertas", "description": "Anomalías detectadas por las reglas (sin LLM): activas e histórico"},
    {"name": "umbrales", "description": "Umbrales de las alertas de retraso, configurables"},
    {"name": "salud", "description": "Estado de la API, de la llegada de datos y métricas para Prometheus"},
]


def crear_app(motor: Engine | None = None) -> FastAPI:
    """Construye la app. `motor`: base a usar (los tests pasan una de prueba); None = la de DATABASE_URL."""

    # lifespan: lo que va antes del `yield` se ejecuta al arrancar el servidor y lo de después, al pararlo.
    # Es el sitio para crear recursos caros que se comparten entre peticiones (aquí, el motor y su pool).
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        propio = motor is None  # solo cerramos el motor si lo hemos creado nosotros
        app.state.motor = crear_motor() if propio else motor
        try:
            yield
        finally:
            if propio:
                app.state.motor.dispose()

    app = FastAPI(
        title="Centro de control ferroviario",
        version="0.1.0",
        description=DESCRIPCION,
        openapi_tags=ETIQUETAS,
        lifespan=lifespan,
    )
    for modulo in (trenes, estaciones, incidencias, alertas, umbrales, salud):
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

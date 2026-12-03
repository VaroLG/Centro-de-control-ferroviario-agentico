"""Dependencias de FastAPI: lo que cada ruta "pide" en sus argumentos y FastAPI le prepara.

Una dependencia es una función normal. Si una ruta declara `con: Conexion` (alias de
`Annotated[Connection, Depends(conexion)]`, abajo), FastAPI llama a `conexion(...)` antes de la ruta y
le pasa lo que devuelve. Ventajas:
- La ruta no sabe de dónde sale la conexión: en los tests se sustituye por otra (`dependency_overrides`).
- Lo que se abre se cierra siempre (con `yield`, como un `with`), aunque la ruta lance una excepción.

¿Por qué `Annotated[tipo, Depends(...)]` y no `con: Connection = Depends(conexion)`? Es la forma que
recomienda FastAPI: el tipo sigue siendo `Connection` para el editor y para mypy, el "cómo se obtiene"
va aparte, y no se pone una llamada como valor por defecto (la regla B008 de ruff lo prohíbe porque,
en Python normal, ese valor se calcularía una sola vez al definir la función).
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader
from sqlalchemy import Connection

from ccf.config import api_clave


def conexion(request: Request) -> Iterator[Connection]:
    """Una conexión a la base por petición, sacada del motor que la app creó al arrancar.

    Sin `begin()` explícito: SQLAlchemy abre una transacción al ejecutar la primera consulta
    ("autobegin") y, al cerrar sin `commit()`, la deshace. Para una petición de LECTURA es justo lo que
    queremos: todas sus consultas ven la misma foto de la base (p. ej. el total y la página de
    /alertas), y no se escribe nada por accidente. Las rutas que escriben abren su propio `con.begin()`.
    """
    with request.app.state.motor.connect() as con:
        yield con  # aquí se ejecuta la ruta; al volver, el `with` cierra la conexión


def ahora() -> datetime:
    """Hora actual en UTC. Es una dependencia (y no un `datetime.now()` suelto en la ruta) para que los
    tests puedan fijar el reloj y comprobar, p. ej., la antigüedad que calcula /health."""
    return datetime.now(UTC)


# Alias para las rutas: `con: Conexion` y `instante: Ahora`.
Conexion = Annotated[Connection, Depends(conexion)]
Ahora = Annotated[datetime, Depends(ahora)]


# --- Clave para escribir (ADR 0008, decisión 3-B) ---------------------------------------------
# APIKeyHeader lee la cabecera `X-API-Key` y además declara el esquema de seguridad en OpenAPI:
# /docs muestra un botón "Authorize" donde escribir la clave para probar los endpoints protegidos.
# auto_error=False: si falta la cabecera, devuelve None y decidimos nosotros el error y su mensaje.
cabecera_clave = APIKeyHeader(
    name="X-API-Key", auto_error=False, description="Clave de escritura (variable CCF_API_KEY del servidor)"
)


def exigir_clave(clave: Annotated[str | None, Security(cabecera_clave)]) -> None:
    """Deja pasar solo si la cabecera `X-API-Key` coincide con CCF_API_KEY.

    - Sin CCF_API_KEY en el servidor -> 503: la escritura está deshabilitada. Se falla "cerrado": olvidar
      configurar la clave no puede dejar la API abierta a cualquiera.
    - Clave ausente o distinta -> 401.
    - `secrets.compare_digest` compara en tiempo constante: con un `==` normal, lo que tarda en responder
      revela cuántos caracteres del principio se han acertado (ataque de temporización).
    """
    esperada = api_clave()
    if esperada is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Escritura deshabilitada: el servidor no tiene CCF_API_KEY configurada",
        )
    if clave is None or not secrets.compare_digest(clave.encode(), esperada.encode()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Falta la cabecera X-API-Key o no es válida",
            headers={"WWW-Authenticate": "APIKey"},
        )

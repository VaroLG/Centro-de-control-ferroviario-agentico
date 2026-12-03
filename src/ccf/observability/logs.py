"""Logging estructurado: una línea JSON por evento en la salida estándar (decidido 2026-12-02).

Por qué JSON: Docker (fase 9) y Grafana/Loki (fase 8) leen la salida estándar y pueden filtrar por
campo (`evento="rate_limited"`, `tren_id=...`) sin expresiones regulares frágiles.

Cómo se usa en el código (ya se hacía así): el logger estándar + campos en `extra`:
    log.warning("429 recibido", extra={"evento": "rate_limited", "host": host, "espera_s": 30})
sale como:
    {"ts": "2026-12-02T15:10:21.332+00:00", "nivel": "WARNING", "modulo": "ccf.ingestion.cliente",
     "mensaje": "429 recibido", "evento": "rate_limited", "host": "radardetrenes.com", "espera_s": 30}

Variables de entorno: LOG_FORMATO=json|texto (texto = legible, para desarrollar) · LOG_NIVEL=INFO|DEBUG...
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from ccf.config import log_formato, log_nivel

# Atributos que todo LogRecord trae de serie. Lo que NO esté aquí vino en `extra=` y se añade al JSON.
# `color_message`: copia con códigos de color ANSI que uvicorn (la API, fase 4) añade a sus mensajes; en un
# JSON solo sería ruido, así que se trata como atributo estándar y no sale.
_ESTANDAR = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime", "taskName", "color_message"}


class FormatoJSON(logging.Formatter):
    """Convierte cada registro en una línea JSON."""

    def format(self, record: logging.LogRecord) -> str:
        datos: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "nivel": record.levelname,
            "modulo": record.name,
            "mensaje": record.getMessage(),  # aplica los %s del mensaje
        }
        datos |= {k: v for k, v in vars(record).items() if k not in _ESTANDAR}
        if record.exc_info:
            datos["excepcion"] = self.formatException(record.exc_info)
        # default=str: cualquier valor no serializable (fecha, Path...) se escribe como texto en vez de fallar.
        return json.dumps(datos, ensure_ascii=False, default=str)


class FormatoTexto(logging.Formatter):
    """Legible para desarrollar: 'hora NIVEL módulo: mensaje  clave=valor ...'."""

    def format(self, record: logging.LogRecord) -> str:
        base = f"{self.formatTime(record, '%H:%M:%S')} {record.levelname:7} {record.name}: {record.getMessage()}"
        extra = " ".join(f"{k}={v}" for k, v in vars(record).items() if k not in _ESTANDAR)
        texto = f"{base}  {extra}" if extra else base
        return texto + ("\n" + self.formatException(record.exc_info) if record.exc_info else "")


def configurar_logging(formato: str | None = None, nivel: str | None = None) -> None:
    """Configura el logging del proceso. Se llama una vez al arrancar un comando (p. ej. ccf-sondeo)."""
    manejador = logging.StreamHandler(sys.stdout)
    manejador.setFormatter(FormatoTexto() if (formato or log_formato()) == "texto" else FormatoJSON())
    raiz = logging.getLogger()
    raiz.handlers[:] = [manejador]  # sustituye la configuración previa (sin duplicar líneas)
    raiz.setLevel((nivel or log_nivel()).upper())
    # Las librerías de red son muy habladoras en INFO (una línea por petición): solo avisos.
    for ruidoso in ("httpx", "httpcore"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)

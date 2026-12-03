"""Referencia de "lo normal" para los retrasos de LD, a partir del CSV `journeys` de Trenalia.

Qué hace (decisiones del notebook 03 §1-2):
- Cada trayecto del CSV trae el retraso al acercarse a cada parada (`stops` = "código:min|...").
  Se despliega en una observación por parada.
- Para cada (tren, estación) y cada (producto, estación) se calcula el p95 del retraso, solo si hay
  al menos N_MIN observaciones (con menos, el percentil no es fiable).
- Un retraso es INUSUAL si supera max(p95 + MARGEN_MIN, MINIMO_MIN). No abre alerta por sí solo:
  sube un nivel la que salga por minutos (detection/retraso.py).

Comando (`uv run ccf-referencia --mes 2026-11`): descarga el CSV de ese mes si no está en
data/raw/opendata/, calcula la tabla y SUSTITUYE la tabla `referencia_retraso` de la base.
Se ejecuta a mano cuando Trenalia publica un mes cerrado (el del mes en curso es parcial).

Datos: Trenalia (trenalia.org), a partir de datos públicos de Renfe y ADIF. CC BY 4.0.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pandas as pd

from ccf.config import url_trenalia, user_agent
from ccf.detection.modelos import ReferenciaRetraso

log = logging.getLogger(__name__)

PERCENTIL = 0.95
N_MIN = 20  # observaciones mínimas por celda (notebook 03 §1: cubre el 87 % de los eventos LD)
MARGEN_MIN = 5  # inusual = retraso > max(p95 + MARGEN_MIN, MINIMO_MIN)
MINIMO_MIN = 10
CARPETA_OPENDATA = Path("data/raw/opendata")  # relativa a la raíz del repo, como data/ccf.db

# Productos de Radar -> nombre de Trenalia (notebook 03 §1f, comprobado cruzando por código de tren).
# Los que coinciden en las dos fuentes no hace falta listarlos. "REGIONAL" (mayúsculas) NO se traduce:
# en Radar mezcla Media Distancia, Regional y Regional Exprés. Sin traducción, no encuentra referencia
# de producto (pero sí la del tren, que es la primera que se busca).
PRODUCTO_RADAR_A_TRENALIA = {
    "Alta Velocidad": "AVE",
    "Regional Express": "Regional Exprés",
    "AVANT EXP": "Avant",
}


# =====================================================================================
# Cálculo (funciones puras: DataFrame -> modelos; se prueban sin red ni base)
# =====================================================================================


def observaciones_por_parada(viajes: pd.DataFrame) -> pd.DataFrame:
    """Una fila por (trayecto, parada): columnas tren, producto, estacion, retraso_min.

    Los elementos ilegibles de `stops` se descartan (en noviembre de 2026 no hubo ninguno).
    """
    con_paradas = viajes.dropna(subset=["stops"])
    # explode: una fila por elemento de la lista. "65411:0|71500:-1" -> dos filas.
    filas = con_paradas.assign(parada=con_paradas["stops"].str.split("|")).explode("parada")
    partes = filas["parada"].str.split(":", n=1, expand=True)  # dos columnas: código y minutos
    obs = pd.DataFrame({
        "tren": filas["id"].astype(str),
        "producto": filas["product"],
        "estacion": partes[0].str.strip().str.zfill(5),  # 4040 -> "04040", como CodigoEstacion
        "retraso_min": pd.to_numeric(partes[1], errors="coerce"),  # ilegible -> NaN
    })
    return obs.dropna(subset=["retraso_min"])


def calcular_referencia(viajes: pd.DataFrame, mes: str) -> list[ReferenciaRetraso]:
    """p95 por (tren, estación) y por (producto, estación), solo celdas con n >= N_MIN."""
    obs = observaciones_por_parada(viajes)
    filas: list[ReferenciaRetraso] = []
    for nivel, columna in (("tren", "tren"), ("producto", "producto")):
        grupos = obs.groupby([columna, "estacion"])["retraso_min"]
        # Mismo cálculo que el notebook 03: quantile de pandas (interpolación lineal).
        tabla = pd.DataFrame({"p95": grupos.quantile(PERCENTIL), "n": grupos.size()})
        tabla = tabla[tabla["n"] >= N_MIN]
        filas.extend(
            ReferenciaRetraso(nivel=nivel, clave=clave, estacion_codigo=estacion,
                              p95_min=round(float(fila.p95), 1), n=int(fila.n), mes=mes)
            for (clave, estacion), fila in tabla.iterrows()
        )
    return filas


def umbral_inusual(referencia: ReferenciaRetraso) -> float:
    """Minutos por encima de los cuales un retraso es inusual para esa celda."""
    return max(referencia.p95_min + MARGEN_MIN, MINIMO_MIN)


class Referencias:
    """Consulta rápida de la tabla de referencia (se carga entera en memoria: ~6 600 filas)."""

    def __init__(self, filas: Iterable[ReferenciaRetraso]) -> None:
        # Un diccionario con la clave compuesta como tupla: búsqueda en tiempo constante.
        self._filas = {(f.nivel, f.clave, f.estacion_codigo): f for f in filas}

    def __len__(self) -> int:
        return len(self._filas)

    def buscar(self, codigo_tren: str, producto: str | None, estacion: str) -> ReferenciaRetraso | None:
        """Primero la del tren en esa estación; si no hay, la de su producto. None si ninguna."""
        del_tren = self._filas.get(("tren", codigo_tren, estacion))
        if del_tren is not None or producto is None:
            return del_tren
        producto_trenalia = PRODUCTO_RADAR_A_TRENALIA.get(producto, producto)
        return self._filas.get(("producto", producto_trenalia, estacion))


# =====================================================================================
# Comando ccf-referencia
# =====================================================================================


def mes_anterior(ahora: datetime | None = None) -> str:
    """Último mes cerrado en hora de Madrid: el 2026-12-03 -> '2026-11'."""
    hoy = (ahora or datetime.now(ZoneInfo("Europe/Madrid"))).date()
    anio, mes = (hoy.year, hoy.month - 1) if hoy.month > 1 else (hoy.year - 1, 12)
    return f"{anio:04d}-{mes:02d}"


def obtener_csv(mes: str, carpeta: Path = CARPETA_OPENDATA) -> Path:
    """Ruta del CSV del mes; lo descarga UNA vez si no está (fichero estático, petición única)."""
    ruta = carpeta / f"journeys-{mes}.csv"
    if ruta.exists():
        log.info("CSV ya descargado: %s", ruta)
        return ruta
    url = f"{url_trenalia()}/opendata/journeys-{mes}.csv"
    r = httpx.get(url, headers={"User-Agent": user_agent()}, timeout=60, follow_redirects=True)
    r.raise_for_status()
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(r.content)
    log.info("Descargado %s (%.1f MB)", url, len(r.content) / 1e6)
    return ruta


def main(argv: list[str] | None = None) -> None:
    # Imports aquí dentro: el cálculo de arriba no necesita la base (y así sus tests no la cargan).
    from ccf.config import cargar_env
    from ccf.observability.logs import configurar_logging
    from ccf.storage.conexion import crear_motor
    from ccf.storage.repositorio import reemplazar_referencia

    parser = argparse.ArgumentParser(
        prog="ccf-referencia", description="Recalcula la referencia de retrasos LD con el CSV de Trenalia.")
    parser.add_argument("--mes", default=None, help="AAAA-MM de un mes cerrado (por defecto, el anterior)")
    args = parser.parse_args(argv)
    cargar_env()  # .env -> variables de entorno
    configurar_logging()

    mes = args.mes or mes_anterior()
    # dtype=str en los códigos: "04086" debe seguir siendo "04086".
    viajes = pd.read_csv(obtener_csv(mes), dtype={"id": str, "stops": str})
    filas = calcular_referencia(viajes, mes)
    with crear_motor().begin() as con:  # una transacción: o se sustituye entera o no cambia
        reemplazar_referencia(con, filas)
    por_nivel = pd.Series([f.nivel for f in filas]).value_counts().to_dict()
    log.info("Referencia %s guardada: %d filas %s", mes, len(filas), por_nivel)

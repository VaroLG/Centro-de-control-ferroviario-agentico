"""Lógica pura del mapa del panel: colores por retraso, encuadre, núcleos y filas para pydeck.

"Pura" significa que aquí NO se importa Streamlit ni pydeck: son funciones que reciben esquemas de la API
(`TrenSalida`, `IncidenciaSalida`, `UmbralesSalida`) y devuelven tipos básicos (tuplas, listas, diccionarios).
Así se pueden probar con tests normales; la página de Streamlit solo tiene que pasárselos a pydeck.
"""

import math
import unicodedata
from collections import Counter
from collections.abc import Sequence
from typing import NamedTuple

from ccf.api.esquemas import IncidenciaSalida, TrenSalida, UmbralesSalida
from ccf.processing.normalizacion import NUCLEOS

# Color = (rojo, verde, azul, opacidad), cada uno de 0 a 255: es lo que espera pydeck.
# Tonos medios y saturados: se leen bien sobre un mapa base claro.
Color = tuple[int, int, int, int]
COLOR_VERDE: Color = (34, 139, 34, 200)
COLOR_AMBAR: Color = (240, 150, 0, 220)
COLOR_ROJO: Color = (210, 30, 30, 230)
COLOR_GRIS: Color = (130, 130, 130, 160)  # sin dato de retraso o dato obsoleto: no es de fiar


class Vista(NamedTuple):
    """Dónde apunta la cámara del mapa: centro (lat, lon) y zoom (más alto = más cerca)."""

    lat: float
    lon: float
    zoom: float


# Vista por defecto: la península entera.
VISTA_ESPANA = Vista(40.0, -3.7, 5.0)

ZOOM_MIN = 5.0
ZOOM_MAX = 13.0
ZOOM_UN_TREN = 12.0


def color_retraso(retraso_min: int | None, obsoleto: bool, umbral: UmbralesSalida) -> Color:
    """Color del punto de un tren según su retraso y los umbrales de su segmento (decisión D12).

    Gris si no hay retraso o el dato es obsoleto; verde por debajo de `aviso_min` (los adelantos, que
    son negativos, también); ámbar desde `aviso_min` (incluido); rojo desde `grave_min` (incluido).
    """
    if retraso_min is None or obsoleto:
        return COLOR_GRIS
    if retraso_min >= umbral.grave_min:
        return COLOR_ROJO
    if retraso_min >= umbral.aviso_min:
        return COLOR_AMBAR
    return COLOR_VERDE


class Resumen(NamedTuple):
    """Cuántos trenes hay de cada color del mapa: la fila de indicadores de la pestaña (fase 11)."""

    total: int
    en_hora: int  # verde: retraso por debajo del umbral de aviso (los adelantos también)
    aviso: int  # ámbar
    grave: int  # rojo
    sin_dato: int  # gris: sin retraso conocido o dato obsoleto

    @property
    def puntualidad(self) -> float | None:
        """Fracción en hora sobre los trenes CON dato (los grises no cuentan); None si no hay ninguno."""
        con_dato = self.total - self.sin_dato
        return self.en_hora / con_dato if con_dato else None


def resumir(trenes: Sequence[TrenSalida], umbral: UmbralesSalida) -> Resumen:
    """Cuenta los trenes por color usando `color_retraso`: así los números de arriba y los puntos del mapa
    no pueden contradecirse (si cambia la regla de color, cambian los dos a la vez)."""
    cuenta = Counter(color_retraso(t.retraso_min, t.obsoleto, umbral) for t in trenes)
    return Resumen(len(trenes), cuenta[COLOR_VERDE], cuenta[COLOR_AMBAR], cuenta[COLOR_ROJO], cuenta[COLOR_GRIS])


def encuadre(trenes: Sequence[TrenSalida]) -> Vista:
    """Vista que abarca a todos los trenes: centro de su caja envolvente y zoom según su lado mayor.

    Sin trenes, la vista de España; con uno solo, zoom 12 (no hay caja de la que deducirlo).
    """
    if not trenes:
        return VISTA_ESPANA
    lats = [t.lat for t in trenes]
    lons = [t.lon for t in trenes]
    centro_lat = (min(lats) + max(lats)) / 2
    centro_lon = (min(lons) + max(lons)) / 2
    if len(trenes) == 1:
        return Vista(centro_lat, centro_lon, ZOOM_UN_TREN)
    lado = max(max(lats) - min(lats), max(lons) - min(lons))  # en grados
    if lado == 0:  # varios trenes en el mismo punto: log2(0) no existe
        return Vista(centro_lat, centro_lon, ZOOM_UN_TREN)
    # Cada nivel de zoom divide por dos el ancho visible; 360 grados caben en el zoom 0. El "- 1" deja
    # margen para que los puntos de los bordes no queden pegados al marco.
    zoom = math.log2(360 / lado) - 1
    return Vista(centro_lat, centro_lon, min(ZOOM_MAX, max(ZOOM_MIN, zoom)))


# Dos fuentes nombran los núcleos de forma distinta: `Tren.nucleo` (Radar) se guarda ya traducido
# ("Madrid"; un código sin traducción queda en bruto, p. ej. "45") y `Incidencia.nucleo` (Trenalia)
# llega como un "slug" en minúsculas ("madrid", "sansebastian"). Por ahora es la UI quien los concilia
# para mostrarlos y filtrar (`nombre_nucleo`, `clave_nucleo`); unificarlos en la ingesta queda
# pendiente para una fase posterior.


def nombre_nucleo(valor: str) -> str:
    """Nombre legible de un núcleo a partir de lo que venga: código ("10"), nombre ("Madrid") o código raro ("45").

    Un código conocido se traduce con NUCLEOS; uno numérico sin traducción queda como "Núcleo 45";
    cualquier otro texto (ya es un nombre) se devuelve tal cual.
    """
    if valor in NUCLEOS:
        return NUCLEOS[valor]
    if valor.isdigit():
        return f"Núcleo {valor}"
    return valor


def nucleos_con_trenes(trenes: Sequence[TrenSalida]) -> list[tuple[str, str]]:
    """Núcleos que tienen trenes, como (valor de la API, etiqueta), sin repetir y ordenados por etiqueta.

    El primer elemento es `tren.nucleo` EXACTAMENTE como lo devuelve la API: es el valor por el que
    filtra `/trenes?nucleo=`.
    """
    valores = {t.nucleo for t in trenes if t.nucleo}  # el conjunto quita repetidos; `if` quita None y ""
    return sorted(((v, nombre_nucleo(v)) for v in valores), key=lambda par: (par[1], par[0]))  # desempate estable si dos valores comparten etiqueta


def clave_nucleo(texto: str) -> str:
    """Clave para comparar núcleos entre fuentes: minúsculas, sin tildes, solo lo anterior a "/", solo alfanumérico.

    "San Sebastián" -> "sansebastian"; "Murcia/Alicante" -> "murcia"; "A Coruña" -> "acoruna".
    """
    # NFKD separa cada letra acentuada en letra + marca de acento; luego se descartan las marcas.
    sin_tildes = "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))
    principal = sin_tildes.lower().split("/")[0]
    return "".join(c for c in principal if c.isalnum())


def filtrar_incidencias_por_nucleo(incidencias: Sequence[IncidenciaSalida], nucleo: str | None) -> list[IncidenciaSalida]:
    """Incidencias de un núcleo (comparando con `clave_nucleo`); sin núcleo elegido, todas."""
    if nucleo is None:
        return list(incidencias)
    clave = clave_nucleo(nucleo)
    return [i for i in incidencias if i.nucleo is not None and clave_nucleo(i.nucleo) == clave]


def filas_trenes(trenes: Sequence[TrenSalida], umbral: UmbralesSalida) -> list[dict]:
    """Una fila por tren, lista para un ScatterplotLayer de pydeck (`texto` es el tooltip)."""
    filas = []
    for t in trenes:
        retraso = "sin dato de retraso" if t.retraso_min is None else f"retraso {t.retraso_min} min"
        filas.append({
            "id": t.id,
            "codigo": t.codigo_tren,
            "lat": t.lat,
            "lon": t.lon,
            "color": color_retraso(t.retraso_min, t.obsoleto, umbral),
            "texto": f"{t.codigo_tren} · {t.linea or t.producto} · {retraso}",
        })
    return filas


def filas_incidencias(incidencias: Sequence[IncidenciaSalida]) -> list[dict]:
    """Una fila por estación afectada que tenga coordenadas (sin ellas no se puede dibujar)."""
    filas = []
    for inc in incidencias:
        for est in inc.estaciones:
            if est.lat is None or est.lon is None:
                continue
            filas.append({"lat": est.lat, "lon": est.lon, "texto": f"{inc.titulo} · {est.nombre}"})
    return filas

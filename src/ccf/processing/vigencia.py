"""¿Siguen publicándose? Cancelaciones e incidencias que dejan de salir en su feed.

Renfe (cancelaciones) y Trenalia (incidencias) solo listan lo ACTUAL: lo que termina no llega marcado,
simplemente desaparece de la lista. Sin esta regla, lo guardado se quedaría "vigente"/"activo" para siempre.

Regla (decidida 2026-12-02; medida en notebooks/02 §11):
- Lo que llega en el feed se guarda tal cual (vigente / activa según la fuente).
- Lo guardado que FALTA en un feed leído correctamente pasa a `vigente=False` / `activa=False` en la
  primera ronda. Sin margen: no se midió ningún parpadeo, y si algo volviera, el siguiente upsert lo
  reactiva conservando su `primera_vez_vista`. No se borra nada: es histórico.
- Si el feed NO está disponible (error, sin respuesta, inválido, 304, viejo) no se toca nada de ese feed:
  no tener el dato no es lo mismo que tener el dato de que ya no está. Medido: falta el feed LD en 1 de
  cada 40 rondas; sin esta precaución, ~23 cancelaciones pasarían a no vigentes de golpe.
- Si en el feed se DESCARTÓ algún elemento (mal formado), esa ronda tampoco se marcan ausencias: el
  descartado podría ser uno de los guardados (mismo criterio que un tren descartado, que no "desaparece").

Significado: `vigente=False` = "Renfe ya no la publica" (lo normal: pasó la hora del tren), NO "el tren
se ha restablecido". Las cancelaciones de un día se consultan por `fecha_salida`, no por `vigente`.

Como eventos.py, son funciones puras: devuelven qué filas escribir y storage/ las guarda.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import TypeVar

from pydantic import BaseModel

from ccf.processing.modelos import Cancelacion, Incidencia, Segmento, Tren
from ccf.processing.validacion import Resultado

M = TypeVar("M", bound=BaseModel)


def _copiar(base: M, cambios: dict) -> M:
    """Copia VALIDADA (model_copy no valida). Se excluyen los campos calculados, que se recalculan."""
    return type(base).model_validate(
        {**base.model_dump(exclude=set(type(base).model_computed_fields)), **cambios}
    )


# =====================================================================================
# Cancelaciones
# =====================================================================================


def _indice_trenes(trenes: Iterable[Tren]) -> dict[tuple[Segmento, str], list[Tren]]:
    """Cómo se busca el tren de una cancelación (esquema §4b): LD por codigo_tren; Cercanías por trip_id."""
    indice: dict[tuple[Segmento, str], list[Tren]] = defaultdict(list)
    for t in trenes:
        clave = t.codigo_tren if t.segmento == "ld" else t.trip_id
        if clave:
            indice[(t.segmento, clave)].append(t)
    return indice


def plan_cancelaciones(
    guardadas: Mapping[str, Cancelacion],
    feeds: Mapping[Segmento, Resultado[Cancelacion]],
    trenes: Iterable[Tren] = (),
) -> list[Cancelacion]:
    """Cancelaciones a guardar (upsert) tras una ronda.

    - guardadas: las vigentes en la base + las que vuelven a salir ahora (por id).
    - feeds: {segmento: resultado de cancelaciones_desde_feed}. Un segmento AUSENTE = su feed no está
      disponible en esta ronda: sus cancelaciones no se tocan.
    - trenes: trenes en circulación, para enlazar `tren_id` (y `codigo_tren` en Cercanías).
      Con 0 o con 2+ candidatos no se enlaza: mejor sin enlace que con uno equivocado.
    """
    indice = _indice_trenes(trenes)
    salida: list[Cancelacion] = []
    for segmento, resultado in feeds.items():
        ids_actuales = set()
        for nueva in resultado.validos:
            ids_actuales.add(nueva.id)
            anterior = guardadas.get(nueva.id)
            cambios: dict = {}
            if anterior is not None:
                # La primera vez que la vimos es la más antigua, aunque el feed la "renueve".
                cambios["primera_vez_vista"] = min(
                    anterior.primera_vez_vista, nueva.primera_vez_vista
                )
                cambios["tren_id"] = (
                    anterior.tren_id
                )  # se conserva si el tren ya no está en circulación
                cambios["codigo_tren"] = nueva.codigo_tren or anterior.codigo_tren
            clave = nueva.codigo_tren if segmento == "ld" else nueva.trip_id
            candidatos = indice.get((segmento, clave), []) if clave else []
            if len(candidatos) == 1:
                cambios["tren_id"] = candidatos[0].id
                cambios["codigo_tren"] = nueva.codigo_tren or candidatos[0].codigo_tren
            salida.append(_copiar(nueva, cambios) if cambios else nueva)

        if resultado.descartados:
            continue  # con descartes no se sabe si "falta" o "llegó roto": no se marca ninguna ausencia
        for g in guardadas.values():
            if g.segmento == segmento and g.vigente and g.id not in ids_actuales:
                salida.append(_copiar(g, {"vigente": False}))
    return salida


# =====================================================================================
# Incidencias
# =====================================================================================


def plan_incidencias(
    guardadas: Mapping[str, Incidencia],
    resultado: Resultado[Incidencia] | None,
) -> list[Incidencia]:
    """Incidencias a guardar (upsert) tras una ronda.

    - guardadas: las activas en la base (por id).
    - resultado: incidencias_desde_trenalia de esta ronda, o None si /incidents no está disponible
      (/service-alerts solo completa datos: si falta, las incidencias siguen siendo fiables).
    `activa` de las que llegan la decide la fuente (normalizacion: ni caducada ni programada).
    """
    if resultado is None:
        return []
    salida = list(resultado.validos)
    if resultado.descartados:
        return salida
    ids_actuales = {i.id for i in resultado.validos}
    salida += [
        _copiar(g, {"activa": False})
        for g in guardadas.values()
        if g.activa and g.id not in ids_actuales
    ]
    return salida

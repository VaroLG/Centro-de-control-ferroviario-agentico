"""¿Qué cambia en la base con este sondeo? Compara lo guardado con lo nuevo y devuelve un PLAN.

Esta función NO toca la base (decidido 2026-12-02): recibe trenes y devuelve qué filas guardar, qué
eventos añadir al histórico y qué trenes borrar. storage/ solo ejecuta ese plan. Ventajas:
- Toda la regla de negocio está aquí y se prueba sin base de datos, como desaparicion.py.
- storage/ queda como "SQL tonto": fácil de cambiar a PostgreSQL sin tocar las reglas.

Las tres situaciones de un tren en un sondeo
--------------------------------------------
1. PRESENTE (está en `presentes`, el resultado de la consolidación):
   - nuevo para nosotros      -> evento `aparece`
   - su retraso ha cambiado   -> evento `cambio_retraso` (solo si se conocen el anterior y el nuevo)
   - se recalculan en_marcha (desaparicion.esta_en_marcha), visto_por_ultima_vez y dato_incompleto=False
2. DESCARTADO (llegó mal formado; validacion.py da su codigo_tren): se conserva el último dato bueno
   con `dato_incompleto=True`. NO cuenta como ausencia: un tren descartado nunca "desaparece".
3. AUSENTE (estaba guardado y no ha llegado): se aplica la regla D (desaparicion.ha_desaparecido).
   - aún no desaparecido -> se mantiene con su último dato, `obsoleto=True`
   - desaparecido        -> evento `desaparece` con contexto y la fila se BORRA de `trenes`
     (decidido 2026-12-02: `trenes` = solo trenes en circulación; el histórico vive en eventos_retraso).
     Si el tren vuelve (≈ 1/3 lo hacen), se registra un nuevo `aparece`: es lo que se observó.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from ccf.processing.desaparicion import (
    clave_renfe,
    contar_simultaneos,
    esta_en_marcha,
    evento_desaparece,
    ha_desaparecido,
)
from ccf.processing.modelos import EventoRetraso, Segmento, Tren


@dataclass
class PlanCambios:
    """Lo que hay que escribir en la base tras un sondeo. Se aplica entero en UNA transacción."""

    trenes: list[Tren] = field(
        default_factory=list
    )  # filas de `trenes` a insertar o actualizar
    eventos: list[EventoRetraso] = field(
        default_factory=list
    )  # filas nuevas de `eventos_retraso`
    ids_a_borrar: list[str] = field(
        default_factory=list
    )  # trenes desaparecidos (salen de `trenes`)


def _copiar(base: Tren, cambios: dict) -> Tren:
    """Copia VALIDADA de `base` con `cambios` (mismo criterio que consolidacion._copiar).

    model_copy(update=...) no valida: un valor erróneo pasaría sin aviso. `id` se excluye porque
    es calculado y se recalcula solo.
    """
    return Tren.model_validate({**base.model_dump(exclude={"id"}), **cambios})


def esta_vivo(tren: Tren) -> bool:
    """¿Este dato prueba que el tren circula AHORA? Una posición congelada o sacada del horario, no."""
    return not tren.obsoleto and not tren.posicion_horario


def _evento(
    tren: Tren, tipo: str, retraso_anterior: int | None = None
) -> EventoRetraso:
    """Evento `aparece` o `cambio_retraso` con la foto del tren en ese momento."""
    return EventoRetraso(
        tren_id=tren.id,
        codigo_tren=tren.codigo_tren,
        segmento=tren.segmento,
        producto=tren.producto,
        linea=tren.linea,
        tipo=tipo,
        ts=tren.ts_fuente,  # hora del dato según la fuente (esquema §4)
        retraso_anterior_min=retraso_anterior,
        retraso_min=tren.retraso_min,
        ultima_estacion_codigo=tren.ultima_estacion_codigo,
        proxima_estacion_codigo=tren.proxima_estacion_codigo,
        lat=tren.lat,
        lon=tren.lon,
    )


def calcular_cambios(
    anteriores: Mapping[str, Tren],
    presentes: Iterable[Tren],
    *,
    ahora: datetime,
    codigos_descartados: Iterable[str] = (),
    viajes_renfe: Mapping[Segmento, set[str]] | None = None,
) -> PlanCambios:
    """Compara lo guardado con el sondeo y devuelve el plan de cambios.

    - anteriores: trenes guardados ahora mismo en la base, por id.
    - presentes: trenes consolidados en este sondeo (consolidacion.consolidar), con id único.
    - codigos_descartados: codigo_tren de los elementos descartados al validar en este sondeo.
    - viajes_renfe: {segmento: claves de viajes en servicio} (desaparicion.viajes_en_servicio).
      Un segmento AUSENTE del dict = no hay feed de Renfe reciente para él: Renfe no confirma nada.
    """
    viajes_renfe = viajes_renfe or {}
    descartados = set(codigos_descartados)
    plan = PlanCambios()

    # --- 1 · Presentes -------------------------------------------------------------------
    por_id: dict[str, Tren] = {}
    for tren in presentes:
        if tren.id in por_id:
            # Dos trenes con el mismo id romperían el upsert: es un fallo de la consolidación.
            raise ValueError(f"id repetido en el sondeo: {tren.id}")
        por_id[tren.id] = tren

    for tren in por_id.values():
        anterior = anteriores.get(tren.id)
        visto = (
            ahora
            if esta_vivo(tren)
            else (anterior.visto_por_ultima_vez if anterior else None)
        )
        actualizado = _copiar(
            tren,
            {
                "en_marcha": esta_en_marcha(anterior, tren),
                "visto_por_ultima_vez": visto,
                "dato_incompleto": False,  # ha llegado bien: se quita la marca si la tenía
            },
        )
        plan.trenes.append(actualizado)

        if anterior is None:
            plan.eventos.append(_evento(actualizado, "aparece"))
        elif (
            anterior.retraso_min is not None
            and actualizado.retraso_min is not None
            and anterior.retraso_min != actualizado.retraso_min
        ):
            # Si falta uno de los dos retrasos no hay "cambio" que medir (None -> 5 no es un cambio
            # de 5 minutos); el siguiente valor conocido se comparará con este.
            plan.eventos.append(
                _evento(actualizado, "cambio_retraso", anterior.retraso_min)
            )

    # --- 2 y 3 · Guardados que no han llegado ------------------------------------------------
    perdidos: list[Tren] = []
    for tren_id, anterior in anteriores.items():
        if tren_id in por_id:
            continue
        if anterior.codigo_tren in descartados:
            # Llegó mal formado: conservamos el último dato bueno y lo marcamos. Si el mismo código
            # lo comparten dos trenes (Cercanías y MD), se marcan los dos: mejor que un falso desaparece.
            plan.trenes.append(_copiar(anterior, {"dato_incompleto": True}))
            continue

        viajes = viajes_renfe.get(anterior.segmento)
        clave = clave_renfe(anterior)
        cubierto = viajes is not None and clave is not None and clave in viajes
        if ha_desaparecido(
            anterior,
            ahora=ahora,
            cubierto_ahora=cubierto,
            renfe_disponible=viajes is not None,
        ):
            perdidos.append(anterior)
        else:
            cambios: dict = {"obsoleto": True}  # se muestra con su último dato, marcado
            if cubierto:
                cambios["visto_por_ultima_vez"] = (
                    ahora  # Renfe dice que su viaje sigue en servicio
                )
            plan.trenes.append(_copiar(anterior, cambios))

    # Trenes del mismo segmento y núcleo que se dan por desaparecidos en este mismo sondeo.
    simultaneos = contar_simultaneos(perdidos)
    for tren in perdidos:
        plan.eventos.append(
            evento_desaparece(tren, ahora=ahora, simultaneos=simultaneos[tren.id])
        )
        plan.ids_a_borrar.append(tren.id)

    return plan

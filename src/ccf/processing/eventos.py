"""¿Qué cambia en la base con este sondeo? Compara lo guardado con lo nuevo y devuelve un PLAN.

Esta función NO toca la base (decidido 2026-12-02): recibe trenes y devuelve qué filas guardar, qué
eventos añadir al histórico y qué trenes borrar. storage/ solo ejecuta ese plan. Ventajas:
- Toda la regla de negocio está aquí y se prueba sin base de datos, como desaparicion.py.
- storage/ queda como "SQL tonto": fácil de cambiar a PostgreSQL sin tocar las reglas.

Las tres situaciones de un tren en un sondeo
--------------------------------------------
1. PRESENTE (está en `presentes`, el resultado de la consolidación):
   - nuevo para nosotros      -> evento `aparece`
   - su retraso se aleja >= 2 min del último REGISTRADO -> evento `cambio_retraso` (histéresis, ver abajo)
   - se recalculan en_marcha (desaparicion.esta_en_marcha), visto_por_ultima_vez y dato_incompleto=False
2. DESCARTADO (llegó mal formado; validacion.py da su codigo_tren): se conserva el último dato bueno
   con `dato_incompleto=True`. NO cuenta como ausencia: un tren descartado nunca "desaparece".
3. AUSENTE (estaba guardado y no ha llegado): se aplica la regla D (desaparicion.ha_desaparecido),
   salvo si la flota de Radar de su segmento no está disponible: entonces solo se marca obsoleto.
   - aún no desaparecido -> se mantiene con su último dato, `obsoleto=True`
   - desaparecido        -> evento `desaparece` con contexto y la fila se BORRA de `trenes`
     (decidido 2026-12-02: `trenes` = solo trenes en circulación; el histórico vive en eventos_retraso).
     Si el tren vuelve (≈ 1/3 lo hacen), se registra un nuevo `aparece`: es lo que se observó.

Reaparición dudosa (fase 11, 2026-12-18)
----------------------------------------
Si un tren vuelve con 60 min o más de retraso que cuando desapareció, la vuelta no es fiable: se guarda marcado
`obsoleto` (como un dato congelado) el resto del día. Ver `reaparicion_dudosa`.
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
from ccf.processing.modelos import EventoRetraso, Segmento, Tren, copiar_validado

# Histéresis del histórico (decidido 2026-12-02, notebook 02 §13). Medido: el 76 % de los cambios son de
# ±1 min y casi nunca vaivenes (4 %): es retraso real que crece o baja de minuto en minuto. Registrar cada
# uno daba ~9 000 eventos/h. Con histéresis se registra cuando el retraso se aleja >= 2 min del ÚLTIMO
# VALOR REGISTRADO (no del último observado): -57 % de eventos, la tendencia se conserva con 1 min de
# error máximo y los vaivenes 0->1->0 no generan nada. Un salto de >= 2 min se registra al momento.
# El estado actual (tabla trenes, retraso_min) sigue siendo exacto: solo se aligera el histórico.
UMBRAL_CAMBIO_RETRASO_MIN = 2

# Reaparición dudosa (2026-12-18). Caso que lo destapó: el Cercanías 28470 terminó su viaje a las 08:56 y Radar lo
# volvió a publicar a las 13:13 desde su origen, con 332 min de retraso (lo que separaba su paso de la mañana del de
# la tarde) y una posición ESTIMADA que repetía el recorrido. Salía como "el tren con más retraso" y abría alertas.
# Un tren no gana 60 min de retraso mientras no se le ve. Medido en la recogida de 72 h (14-17 dic): 38 Cercanías y
# 1 LD de ~4.600 reapariciones (0,8 %), ninguna creíble. Se MARCA (no se borra): si alguna fuera real (un tren
# parado más de una hora sin señal), seguiría en el mapa, en gris.
SALTO_REAPARICION_MIN = 60


def reaparicion_dudosa(retraso_al_irse: int | None, retraso_ahora: int | None) -> bool:
    """¿Vuelve con un salto de retraso imposible? Sin retraso al irse se toma 0 (como en la medida de 72 h)."""
    return retraso_ahora is not None and retraso_ahora - (retraso_al_irse or 0) >= SALTO_REAPARICION_MIN


def dudosos_desde_eventos(eventos: Iterable[EventoRetraso]) -> set[str]:
    """Los trenes con alguna reaparición dudosa en su historial (para recuperar la marca al reiniciar el sondeo).

    `eventos`: aparece/desaparece de uno o varios trenes, en orden de hora. Se compara cada `aparece` con el
    `desaparece` anterior del MISMO tren, igual que en el sondeo.
    """
    al_irse: dict[str, int | None] = {}  # tren -> retraso al desaparecer la última vez
    dudosos: set[str] = set()
    for evento in eventos:
        if evento.tipo == "desaparece":
            al_irse[evento.tren_id] = evento.retraso_anterior_min
        elif (
            evento.tipo == "aparece"
            and evento.tren_id in al_irse
            and reaparicion_dudosa(al_irse[evento.tren_id], evento.retraso_min)
        ):
            dudosos.add(evento.tren_id)
    return dudosos


@dataclass
class PlanCambios:
    """Lo que hay que escribir en la base tras un sondeo. Se aplica entero en UNA transacción."""

    trenes: list[Tren] = field(default_factory=list)  # filas de `trenes` a insertar o actualizar
    eventos: list[EventoRetraso] = field(default_factory=list)  # filas nuevas de `eventos_retraso`
    ids_a_borrar: list[str] = field(default_factory=list)  # trenes desaparecidos (salen de `trenes`)
    dudosos: set[str] = field(default_factory=set)  # presentes con reaparición dudosa (el bucle los recuerda)


def esta_vivo(tren: Tren) -> bool:
    """¿Este dato prueba que el tren circula AHORA? Una posición congelada o sacada del horario, no."""
    return not tren.obsoleto and not tren.posicion_horario


def _evento(tren: Tren, tipo: str, retraso_anterior: int | None = None) -> EventoRetraso:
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
    segmentos_sin_radar: Iterable[Segmento] = (),
    llegados: Iterable[Tren] = (),
    duplicados: Iterable[str] = (),
    retraso_al_irse: Mapping[str, int | None] | None = None,
    dudosos: Iterable[str] = (),
) -> PlanCambios:
    """Compara lo guardado con el sondeo y devuelve el plan de cambios.

    - anteriores: trenes guardados ahora mismo en la base, por id.
    - presentes: trenes consolidados en este sondeo (consolidacion.consolidar), con id único.
    - codigos_descartados: codigo_tren de los elementos descartados al validar en este sondeo.
    - viajes_renfe: {segmento: claves de viajes en servicio} (desaparicion.viajes_en_servicio).
      Un segmento AUSENTE del dict = no hay feed de Renfe reciente para él: Renfe no confirma nada.
    - segmentos_sin_radar: segmentos cuya flota de Radar NO está disponible en este sondeo. Sus trenes
      ausentes se mantienen (obsoletos) y la regla D no se evalúa: que falte Radar no prueba que los
      trenes hayan dejado de circular (decidido 2026-12-02, mismo principio que la vigencia).
    - llegados: trenes que la fuente da parados en su destino (desaparicion.en_destino), con su dato de ahora.
      Se cierran ya (desaparece, llego_a_destino), sin regla D: Renfe podía tenerlos "en servicio" horas (T2).
      Si no estaban guardados, no dejan rastro.
    - duplicados: ids de copias que la fusión de flotas ha absorbido (consolidacion.fusionar_segmentos). Si estaban
      guardadas se borran SIN evento: eran el mismo tren que otra fila, no un tren que se va (T6).
    - retraso_al_irse: {id: retraso de su último `desaparece`} de los trenes que vuelven en esta vuelta (los ids
      llevan la fecha, así que es de hoy). Con un salto >= SALTO_REAPARICION_MIN, la vuelta es dudosa.
    - dudosos: ids ya marcados en vueltas anteriores (la memoria del bucle): siguen marcados.
    """
    viajes_renfe = viajes_renfe or {}
    retraso_al_irse = retraso_al_irse or {}
    ya_dudosos = set(dudosos)
    descartados = set(codigos_descartados)
    sin_radar = set(segmentos_sin_radar)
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
        visto = ahora if esta_vivo(tren) else (anterior.visto_por_ultima_vez if anterior else None)
        nuevo = tren.retraso_min
        # Referencia de la histéresis: el último retraso registrado. Si no consta (fila anterior a la
        # migración), el último observado.
        referencia = None
        if anterior is not None:
            referencia = (
                anterior.retraso_registrado_min if anterior.retraso_registrado_min is not None else anterior.retraso_min
            )

        if anterior is None:
            tipo_evento, registrado = "aparece", nuevo
        elif nuevo is None:
            tipo_evento, registrado = None, referencia  # sin dato ahora: se conserva la referencia
        elif referencia is None:
            # None -> 5 no es un "cambio de 5 minutos": se toma 5 como referencia, sin evento.
            tipo_evento, registrado = None, nuevo
        elif abs(nuevo - referencia) >= UMBRAL_CAMBIO_RETRASO_MIN:
            tipo_evento, registrado = "cambio_retraso", nuevo
        else:
            tipo_evento, registrado = None, referencia  # dentro de ±1 min: no se registra

        # Nuevo para nosotros pero ya desaparecido hoy = vuelve: ¿con un salto de retraso imposible?
        dudoso = tren.id in ya_dudosos or (
            anterior is None and tren.id in retraso_al_irse and reaparicion_dudosa(retraso_al_irse[tren.id], nuevo)
        )
        if dudoso:
            plan.dudosos.add(tren.id)
        actualizado = copiar_validado(
            tren,
            {
                # `obsoleto` = "dato no fiable": ya lo respetan el mapa (gris), la detección y el agente.
                "obsoleto": tren.obsoleto or dudoso,
                "en_marcha": esta_en_marcha(anterior, tren),
                "visto_por_ultima_vez": visto,
                "dato_incompleto": False,  # ha llegado bien: se quita la marca si la tenía
                "retraso_registrado_min": registrado,
                # Solo los da la copia de Cercanías (T6): si esta vuelta falta esa flota (429), no se pierden.
                "nucleo": tren.nucleo or (anterior.nucleo if anterior else None),
                "linea": tren.linea or (anterior.linea if anterior else None),
            },
        )
        plan.trenes.append(actualizado)
        if tipo_evento == "aparece":
            plan.eventos.append(_evento(actualizado, "aparece"))
        elif tipo_evento == "cambio_retraso":
            plan.eventos.append(_evento(actualizado, "cambio_retraso", referencia))

    # --- 2 y 3 · Guardados que no han llegado ------------------------------------------------
    llegados_por_id = {t.id: t for t in llegados}
    ids_duplicados = set(duplicados)
    perdidos: list[Tren] = [
        copiar_validado(t, {"en_marcha": esta_en_marcha(anteriores[i], t), "visto_por_ultima_vez": ahora})
        for i, t in llegados_por_id.items()
        if i in anteriores
    ]
    for tren_id, anterior in anteriores.items():
        if tren_id in por_id or tren_id in llegados_por_id:
            continue
        if tren_id in ids_duplicados:
            plan.ids_a_borrar.append(tren_id)
            continue
        if anterior.codigo_tren in descartados:
            # Llegó mal formado: conservamos el último dato bueno y lo marcamos. Si el mismo código
            # lo comparten dos trenes (Cercanías y MD), se marcan los dos: mejor que un falso desaparece.
            plan.trenes.append(copiar_validado(anterior, {"dato_incompleto": True}))
            continue

        viajes = viajes_renfe.get(anterior.segmento)
        clave = clave_renfe(anterior)
        cubierto = viajes is not None and clave is not None and clave in viajes
        if anterior.segmento not in sin_radar and ha_desaparecido(
            anterior,
            ahora=ahora,
            cubierto_ahora=cubierto,
        ):
            perdidos.append(anterior)
        else:
            cambios: dict = {"obsoleto": True}  # se muestra con su último dato, marcado
            if cubierto:
                cambios["visto_por_ultima_vez"] = ahora  # Renfe dice que su viaje sigue en servicio
            plan.trenes.append(copiar_validado(anterior, cambios))

    # Trenes del mismo segmento y núcleo que se dan por desaparecidos en este mismo sondeo.
    simultaneos = contar_simultaneos(perdidos)
    for tren in perdidos:
        plan.eventos.append(evento_desaparece(tren, ahora=ahora, simultaneos=simultaneos[tren.id]))
        plan.ids_a_borrar.append(tren.id)

    return plan

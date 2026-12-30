"""Bucle de sondeo: el comando que mantiene actualizados el estado y el histórico (`ccf-sondeo`).

Uso (desde la raíz del repo, con la base ya migrada: `uv run alembic upgrade head`):
    uv run ccf-sondeo             # una vuelta cada 10 s hasta Ctrl+C
    uv run ccf-sondeo --una-vez   # una sola vuelta (para probar o depurar)

Una vuelta (cada 10 s, ADR 0005)
--------------------------------
1. Pide los endpoints a los que les toca, cada uno a su ritmo (RITMOS).
2. Normaliza cada fuente al esquema común (processing/normalizacion.py).
3. Consolida Radar + Trenalia por tren (processing/consolidacion.py).
4. Calcula los planes (processing/eventos.py y vigencia.py): qué escribir.
5. Lo escribe TODO en una transacción (storage/repositorio.py): o se guarda la vuelta entera o nada.

Decisiones (2026-12-02)
-----------------------
- Comando local `ccf-sondeo` (en la fase 9, el mismo comando dentro de Docker).
- Ritmos: flota Radar y trenes Trenalia cada vuelta; Renfe 30 s; incidencias 60 s; estaciones al arrancar
  y cada 24 h. Un endpoint que falla se reintenta al cabo de min(ritmo, 60 s) (auditoría 2026-12-09,
  punto 2): sin catálogo de estaciones no se esperan 24 h, y una fuente caída no frena todas las vueltas.
- fecha_salida de un tren LD nuevo: consulta /trains/{id}/stops (todas las que hagan falta, también en la
  primera vuelta). Si falla, el tren espera a la vuelta siguiente: su id no puede cambiar después.
  Tras FALLOS_PARADAS_MAX vueltas fallidas se usa el día en Madrid (auditoría 2026-12-09, punto 1): un
  /stops roto para siempre no puede dejar al tren fuera del centro de control ni frenar cada vuelta.
  Cercanías y trenes solo de Trenalia: día (Madrid) en que se ven por primera vez (esquema §1).
- Recorrido LD (2026-12-09): el mismo /stops trae las paradas en orden; se guardan (paradas_recorrido) en la
  vuelta en que se conoce la fecha, solo con horas previstas. Si esa vez /stops falló (o tras reiniciar), se vuelve
  a pedir para el recorrido hasta FALLOS_PARADAS_MAX vueltas (2026-12-11: 32 de 115 LD se habían quedado sin él). Si una parada no valida, el tren entra sin
  recorrido (log `recorrido_descartado`): un hueco en el orden engañaría a "ya ha pasado por X".
- Memoria entre vueltas: caché de fechas y último tren de Radar en memoria; al arrancar, las fechas
  se recuperan de los trenes guardados (el "último Radar" se pierde: una vuelta sin respaldo completo).
- Sin flota de Radar en un segmento, la regla D no se evalúa para ese segmento (eventos.py).
- Cercanías congelados (2026-12-10, notebook 07): mismas coordenadas ≥ 20 min con el retraso subiendo al ritmo
  del reloj → obsoleto (sin alertas), sin respaldo de Trenalia (mismo retraso inflado, bebe de Renfe). Solo
  Cercanías: un LD parado 20 min es una avería cuya alerta no se calla.
  La quietud se recuerda en memoria: al reiniciar, vuelve a contar desde cero.
- Vaivén de Cercanías (2026-12-11, scripts/medir_vaiven.py): Renfe los devuelve a veces a la estación anterior
  ~40 s con otro retraso; esa vuelta se ignora (sin_vaiven) y su observación de Radar no se guarda. Si dura 5 min,
  se acepta. También en memoria: al reiniciar, el primer dato vale.
- Un error en una vuelta se registra y el bucle sigue: la transacción se deshace y la vuelta se pierde.
- Un solo sondeo a la vez (2026-12-11): ocupa PUERTO_SONDEO en 127.0.0.1; si está ocupado, no arranca. Dos sondeos
  pedían el doble a Radar (429) y, con memorias distintas, se pisaban en la base.
"""

from __future__ import annotations

import argparse
import logging
import socket
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import Engine, select

from ccf.config import cargar_env, retencion_dias, user_agent
from ccf.detection.ciclo import ciclo_de_vida
from ccf.detection.detector import detectar_alertas
from ccf.detection.referencia import Referencias
from ccf.ingestion import fuentes
from ccf.ingestion.cliente import ClienteHTTP, Respuesta
from ccf.ingestion.modelos_fuente import ParadasTrenRadar, TrenRadar
from ccf.observability.logs import configurar_logging
from ccf.processing.consolidacion import consolidar, emparejar, es_el_mismo_tren, fusionar_segmentos
from ccf.processing.desaparicion import en_destino, viajes_en_servicio
from ccf.processing.eventos import calcular_cambios, dudosos_desde_eventos
from ccf.processing.modelos import (
    Estacion,
    EstadoFuente,
    EventoRetraso,
    ObservacionFuente,
    ParadaRecorrido,
    Segmento,
    Tren,
    copiar_validado,
)
from ccf.processing.normalizacion import (
    SEGMENTOS_RADAR,
    Avance,
    Quietud,
    cancelaciones_desde_feed,
    dia_en_madrid,
    estacion_desde_radar,
    fecha_salida_desde_paradas,
    incidencias_desde_trenalia,
    observacion_desde_radar,
    observacion_desde_trenalia,
    quietud_desde_eventos,
    recorrido_desde_paradas,
    segmento_radar,
    seguir_congelado,
    seguir_quietud,
    sin_vaiven,
    tren_desde_radar,
    tren_desde_trenalia,
)
from ccf.processing.vigencia import plan_cancelaciones, plan_incidencias
from ccf.storage import tablas
from ccf.storage.conexion import comprobar_esquema, crear_motor
from ccf.storage.repositorio import (
    aplicar_plan,
    borrar_historico,
    de_fila,
    leer_alertas_activas,
    leer_cancelaciones,
    leer_eventos_de_trenes,
    leer_incidencias_activas,
    leer_referencias,
    leer_trenes,
    leer_umbrales,
    retraso_al_desaparecer,
    upsert,
)

log = logging.getLogger(__name__)

INTERVALO = timedelta(seconds=10)  # ADR 0005: medio periodo de publicación de Radar (20 s)

# Endpoint -> (cómo pedirlo, cada cuánto). El orden es el orden de las peticiones en la vuelta.
RITMOS: dict[str, tuple[Callable[[ClienteHTTP], Respuesta], timedelta]] = {
    "radar_estaciones": (fuentes.estaciones_radar, timedelta(hours=24)),
    # Las dos flotas en una petición: Radar limita /fleet a 10/min por IP; ld + commuter cada 10 s eran 12 (429).
    "radar_flota": (lambda c: fuentes.flota_radar(c, "all"), INTERVALO),
    "trenalia_trenes": (fuentes.trenes_trenalia, INTERVALO),
    "renfe_ld": (lambda c: fuentes.trip_updates_renfe(c, "ld"), timedelta(seconds=30)),
    "renfe_cercanias": (
        lambda c: fuentes.trip_updates_renfe(c, "cercanias"),
        timedelta(seconds=30),
    ),
    "trenalia_incidencias": (fuentes.incidencias_trenalia, timedelta(seconds=60)),
    "trenalia_avisos": (fuentes.avisos_trenalia, timedelta(seconds=60)),
}
REINTENTO_FALLIDO = timedelta(seconds=60)
# 3 vueltas (~30 s) cubren un fallo pasajero; un fallo fijo deja de costar peticiones a la 3.ª.
FALLOS_PARADAS_MAX = 3
FEEDS_RENFE: dict[str, Segmento] = {"renfe_ld": "ld", "renfe_cercanias": "cercanias"}
LIMPIEZA_CADA = timedelta(days=1)
PUERTO_SONDEO = 47811  # cualquiera libre y fijo: solo sirve de "cerrojo" entre procesos


class SondeoEnMarcha(RuntimeError):
    """Ya hay otro ccf-sondeo en este ordenador."""


def reservar_sondeo(puerto: int = PUERTO_SONDEO) -> socket.socket:
    """Ocupa un puerto local mientras viva el sondeo; si ya está ocupado, hay otro sondeo: SondeoEnMarcha.

    Un puerto y no un fichero .lock: el sistema lo libera cuando el proceso muere, aunque sea de golpe, así que no
    queda un bloqueo colgado que haya que borrar a mano. No se escucha en él: basta con tenerlo ocupado.
    """
    reserva = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":  # en Windows, sin esto otro proceso podría compartir el puerto (SO_REUSEADDR)
        reserva.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        reserva.bind(("127.0.0.1", puerto))
    except OSError as e:
        reserva.close()
        raise SondeoEnMarcha(
            f"Ya hay un ccf-sondeo en marcha (puerto {puerto} ocupado): ciérralo antes de lanzar otro"
        ) from e
    return reserva


@dataclass
class Memoria:
    """Lo que el bucle recuerda entre vueltas (se pierde al reiniciar, salvo lo que se recupera de la base)."""

    ultima_peticion: dict[str, float] = field(default_factory=dict)  # endpoint -> reloj monotónico
    respuestas: dict[str, Respuesta] = field(default_factory=dict)  # endpoint -> última respuesta
    fechas: dict[tuple[str, str], date] = field(default_factory=dict)  # (origen, código) -> fecha_salida
    fallos_paradas: dict[tuple[str, str], int] = field(default_factory=dict)  # (segmento, código) -> vueltas
    # Recorrido (2026-12-11): LD cuyo /stops ya dio paradas, y fallos de los que aún no. Sin esto, un /stops fallido
    # (los 429) o un reinicio dejaban al tren sin recorrido para siempre: solo se pedía para saber la fecha.
    paradas_pedidas: set[tuple[str, str]] = field(default_factory=set)  # (segmento, código)
    fallos_recorrido: dict[tuple[str, str], int] = field(default_factory=dict)  # (segmento, código) -> vueltas
    ultimo_radar: dict[str, Tren] = field(default_factory=dict)  # id -> último Tren visto en Radar
    quietos: dict[str, Quietud] = field(default_factory=dict)  # id -> desde cuándo no se mueve (Cercanías)
    avances: dict[str, Avance] = field(default_factory=dict)  # id -> hasta dónde ha llegado (Cercanías)
    estaciones: list[Estacion] = field(default_factory=list)
    # Referencia de retrasos LD (se carga al arrancar: tras `ccf-referencia`, reiniciar el sondeo).
    referencias: Referencias = field(default_factory=lambda: Referencias([]))
    # Trenes con una reaparición dudosa (fase 11, eventos.reaparicion_dudosa): van marcados `obsoleto` todo el día,
    # también si vuelven a desaparecer y aparecer (el salto ya no se vería: se compararía con el retraso falso).
    reapariciones_dudosas: set[str] = field(default_factory=set)
    ultima_limpieza: float | None = None  # reloj monotónico; None = aún no desde que arrancó

    @property
    def nombres(self) -> dict[str, str]:
        return {e.codigo: e.nombre for e in self.estaciones}


@dataclass
class Resumen:
    """Lo que hizo una vuelta (para el log)."""

    pedidos: list[str] = field(default_factory=list)
    no_disponibles: list[str] = field(default_factory=list)
    trenes: int = 0
    eventos: int = 0
    borrados: int = 0
    sin_fecha: int = 0  # trenes LD nuevos que esperan a conocer su fecha_salida
    alertas_activas: int = 0
    alertas_nuevas: int = 0
    alertas_cerradas: int = 0


# =====================================================================================
# Preparación
# =====================================================================================


def recuperar_memoria(motor: Engine) -> Memoria:
    """Al arrancar: fechas de los trenes guardados (sus ids no deben cambiar), quién tiene ya recorrido y catálogo."""
    memoria = Memoria()
    with motor.connect() as con:
        con_recorrido = set(con.execute(select(tablas.paradas_recorrido.c.tren_id).distinct()).scalars())
        for t in leer_trenes(con).values():
            memoria.fechas[(t.segmento, t.codigo_tren)] = t.fecha_salida
            if t.id in con_recorrido:  # los que no lo tienen lo vuelven a pedir (hasta FALLOS_PARADAS_MAX vueltas)
                memoria.paradas_pedidas.add((t.segmento, t.codigo_tren))
        memoria.estaciones = [de_fila(Estacion, f) for f in con.execute(select(tablas.estaciones))]
        memoria.referencias = leer_referencias(con)
        # Lo que la memoria perdió al reiniciar, recuperado del histórico de eventos (fase 11): reapariciones dudosas y,
        # en Cercanías, desde cuándo está quieto cada tren y si ya se le vio congelado. Sin esto, tras un reinicio un
        # congelado volvía a contar de cero y salía como bueno (el 15255, 18-dic).
        guardados = leer_trenes(con)
        historial: dict[str, list[EventoRetraso]] = {}
        for evento in leer_eventos_de_trenes(con, guardados):
            historial.setdefault(evento.tren_id, []).append(evento)
        memoria.reapariciones_dudosas = dudosos_desde_eventos(e for eventos in historial.values() for e in eventos)
        for tren_id, tren in guardados.items():
            if tren.segmento == "cercanias" and (q := quietud_desde_eventos(historial.get(tren_id, []))) is not None:
                memoria.quietos[tren_id] = q
    return memoria


# =====================================================================================
# Una vuelta
# =====================================================================================


def _pedir_los_que_tocan(cliente: ClienteHTTP, memoria: Memoria, reloj: float) -> list[str]:
    pedidos = []
    for nombre, (pedir, ritmo) in RITMOS.items():
        ultima = memoria.ultima_peticion.get(nombre)
        previa = memoria.respuestas.get(nombre)
        # Si la última falló, no esperar las 24 h de estaciones; tampoco cada vuelta: un tiempo agotado cuesta ~11 s.
        espera = ritmo if previa is None or previa.ok else min(ritmo, REINTENTO_FALLIDO)
        if ultima is None or reloj - ultima >= espera.total_seconds() - 0.5:  # 0,5 s de holgura
            memoria.respuestas[nombre] = pedir(cliente)
            memoria.ultima_peticion[nombre] = reloj
            pedidos.append(nombre)
    return pedidos


def _fecha_radar(
    cliente: ClienteHTTP, memoria: Memoria, t: TrenRadar, ahora: datetime
) -> tuple[date | None, ParadasTrenRadar | None]:
    """fecha_salida de un tren de Radar: caché; si es LD nuevo, /stops; si es Cercanías, hoy.

    Devuelve también las paradas de /stops cuando se acaban de pedir con éxito (solo la primera vez de un LD):
    son el recorrido del tren. En cualquier otro caso, None.
    """
    segmento = segmento_radar(t.type)
    clave = (segmento, t.train_code)
    paradas = None
    if clave in memoria.fechas:
        fecha = memoria.fechas[clave]
        # Fecha ya sabida, pero sin recorrido: /stops otra vez, hasta FALLOS_PARADAS_MAX vueltas (2026-12-11).
        if segmento != "ld" or clave in memoria.paradas_pedidas:
            return fecha, None
        if memoria.fallos_recorrido.get(clave, 0) >= FALLOS_PARADAS_MAX:
            return fecha, None  # Limitación conocida: /stops roto para este tren; se queda sin recorrido mientras circule
        r = fuentes.paradas_radar(cliente, t.id)
        if r.ok and r.datos.detail.stops:
            return fecha, r.datos
        memoria.fallos_recorrido[clave] = memoria.fallos_recorrido.get(clave, 0) + 1
        return fecha, None
    if segmento == "ld":
        r = fuentes.paradas_radar(cliente, t.id)
        try:  # petición fallida, sin paradas o ninguna con hora de salida: los tres cuentan como fallo
            fecha = fecha_salida_desde_paradas(r.datos) if r.ok and r.datos.detail.stops else None
        except (TypeError, ValueError):
            fecha = None
        if fecha is None:
            fallos = memoria.fallos_paradas.get(clave, 0) + 1
            if fallos < FALLOS_PARADAS_MAX:
                memoria.fallos_paradas[clave] = fallos
                return None, None  # esperar: un fallo pasajero no debe fijar para siempre una fecha supuesta
            fecha = dia_en_madrid(ahora)  # como Cercanías; riesgo: un nocturno visto tras medianoche
            log.warning(
                "fecha_salida por defecto",
                extra={"evento": "fecha_por_defecto", "codigo": t.train_code, "fallos": fallos},
            )
        else:
            paradas = r.datos  # la fecha salió de /stops: sus paradas son buenas para el recorrido
        memoria.fallos_paradas.pop(clave, None)
    else:
        fecha = dia_en_madrid(ahora)
    memoria.fechas[clave] = fecha
    return fecha, paradas


def una_vuelta(motor: Engine, cliente: ClienteHTTP, memoria: Memoria, ahora: datetime, reloj: float) -> Resumen:
    """Pide, procesa y guarda una vuelta. `ahora` = hora UTC de la vuelta; `reloj` = monotónico (ritmos)."""
    resumen = Resumen(pedidos=_pedir_los_que_tocan(cliente, memoria, reloj))
    resp = memoria.respuestas
    disponible = {n: fuentes.esta_disponible(r, ahora) for n, r in resp.items()}
    resumen.no_disponibles = [n for n in resumen.pedidos if not disponible[n]]
    descartados: list[str] = []

    # --- Estaciones -------------------------------------------------------------------
    estaciones_nuevas: list[Estacion] = []
    if "radar_estaciones" in resumen.pedidos and disponible["radar_estaciones"]:
        for e in resp["radar_estaciones"].datos.stations:
            try:
                estaciones_nuevas.append(estacion_desde_radar(e))
            except ValueError:
                log.warning(
                    "estación descartada",
                    extra={"evento": "estacion_descartada", "codigo": e.code},
                )
        memoria.estaciones = estaciones_nuevas

    # --- Radar ----------------------------------------------------------------------------
    radar_ahora: list[Tren] = []
    observaciones: list[ObservacionFuente] = []
    recorridos: list[ParadaRecorrido] = []
    quietos: dict[str, Quietud] = {}  # solo los vistos en esta vuelta: el resto se olvida
    avances: dict[str, Avance] = {}  # ídem
    congelados: set[str] = set()  # ids marcados por congelado_por_posicion: sin respaldo de Trenalia
    sin_radar: list[Segmento] = []
    # Una sola petición trae las dos flotas (Radar limita /fleet a 10/min, 2026-12-11): si falla, faltan las dos.
    if not disponible.get("radar_flota"):
        sin_radar += ["ld", "cercanias"]
    flota = resp["radar_flota"].datos if not sin_radar else None
    if flota is not None:
        descartados += [d.codigo_tren for d in resp["radar_flota"].descartados if d.codigo_tren]
    for t in flota.trains if flota is not None else []:
        if t.type not in SEGMENTOS_RADAR:  # `type=all` podría traer un tipo nuevo: se salta, no tumba la vuelta
            log.warning("tipo de tren desconocido en Radar: %s", t.type, extra={"evento": "tipo_desconocido"})
            continue
        fecha, paradas = _fecha_radar(cliente, memoria, t, ahora)
        if fecha is None:
            resumen.sin_fecha += 1
            continue
        try:
            tren = tren_desde_radar(
                t,
                fecha_salida=fecha,
                ts_fuente=flota.updated_at,
                ts_ingesta=ahora,
                nombres_estaciones=memoria.nombres,
            )
        except ValueError:  # incluye ValidationError: el tren no cabe en el modelo de dominio
            descartados.append(t.train_code)
            continue
        vaiven = False
        if tren.segmento == "cercanias":
            avances[tren.id], tren = sin_vaiven(memoria.avances.get(tren.id), tren, ahora)
            vaiven = avances[tren.id].atras_desde is not None
            quietud = seguir_quietud(memoria.quietos.get(tren.id), tren.lat, tren.lon, tren.retraso_min, ahora)
            # seguir_congelado: marcado una vez, sigue marcado mientras no se mueva (fase 11, el 15255).
            quietos[tren.id] = seguir_congelado(quietud, tren.retraso_min, ahora)
            if not tren.obsoleto and quietos[tren.id].congelado:
                tren = copiar_validado(tren, {"obsoleto": True})
                congelados.add(tren.id)
        radar_ahora.append(tren)
        if not vaiven:  # la observación es lo que dijo la fuente: la del salto contradiría al tren
            observaciones.append(
                observacion_desde_radar(t, tren_id=tren.id, ts_fuente=flota.updated_at, ts_ingesta=ahora)
            )
        if paradas is not None:
            # Pedidas con éxito: no se vuelven a pedir aunque el recorrido se descarte (no cambiaría a la próxima).
            memoria.paradas_pedidas.add((tren.segmento, tren.codigo_tren))
            try:
                recorridos += recorrido_desde_paradas(paradas, tren_id=tren.id)
            except ValueError:  # incluye ValidationError: sin recorrido, pero el tren se queda
                log.warning(
                    "recorrido descartado",
                    extra={"evento": "recorrido_descartado", "codigo": t.train_code},
                )

    if "cercanias" not in sin_radar:  # sin flota de Cercanías esta vuelta no se ha visto a nadie: no olvidar
        memoria.quietos, memoria.avances = quietos, avances
    # Un regional en las dos flotas (mismo código y origen) es UN tren: la ficha LD con núcleo y línea (T6, 2026-12-11).
    # Sus observaciones de la copia de Cercanías se descartan solas: su id no llega a `trenes`.
    antes_de_fusionar = {t.id for t in radar_ahora}
    radar_ahora = fusionar_segmentos(radar_ahora)
    duplicados = antes_de_fusionar - {t.id for t in radar_ahora}  # copias absorbidas: se borran sin evento
    # Un Cercanías parado en su destino ha llegado: se cierra en esta vuelta (calcular_cambios, T2, 2026-12-11).
    llegados = [t for t in radar_ahora if t.segmento == "cercanias" and en_destino(t)]
    ids_llegados = {t.id for t in llegados}
    radar_ahora = [t for t in radar_ahora if t.id not in ids_llegados]

    # --- Trenalia ---------------------------------------------------------------------------
    trenalia_ahora: list[Tren] = []
    obs_trenalia: dict[str, ObservacionFuente] = {}  # por id del Tren de Trenalia (se reasigna al consolidar)
    if disponible.get("trenalia_trenes"):
        tt = resp["trenalia_trenes"].datos
        descartados += [d.codigo_tren for d in resp["trenalia_trenes"].descartados if d.codigo_tren]
        for t in tt.trains:
            # Fecha: la de Radar para ese código si la hay; si no, el día en que lo vemos por primera vez.
            fecha = (
                memoria.fechas.get(("ld", t.id))
                or memoria.fechas.get(("cercanias", t.id))
                or memoria.fechas.setdefault(("trenalia", t.id), dia_en_madrid(ahora))
            )
            try:
                tren = tren_desde_trenalia(t, fecha_salida=fecha, ts_fuente=tt.generated_at, ts_ingesta=ahora)
            except ValueError:
                descartados.append(t.id)
                continue
            if any(es_el_mismo_tren(ll, tren) for ll in llegados):
                continue  # ya llegó: Trenalia no lo mantiene vivo (como con los congelados)
            trenalia_ahora.append(tren)
            obs_trenalia[tren.id] = observacion_desde_trenalia(
                t, tren_id=tren.id, ts_fuente=tt.generated_at, ts_ingesta=ahora
            )

    # --- Consolidación ------------------------------------------------------------------------
    # Base de Radar = lo de ahora + el último dato de los que Radar ha dejado de dar (para el respaldo).
    ids_radar_ahora = {t.id for t in radar_ahora}
    # Los llegados y las copias absorbidas no se rescatan con su último dato: ya no son trenes en circulación.
    fuera = ids_radar_ahora | ids_llegados | duplicados
    base_radar = radar_ahora + [t for i, t in memoria.ultimo_radar.items() if i not in fuera]
    presentes: list[Tren] = []
    vistos: set[str] = set()
    for r, x in emparejar(base_radar, trenalia_ahora):
        # Presente = Radar lo da AHORA, o Trenalia lo da y (es solo suyo o lo da en tiempo real).
        # Un tren que Radar perdió y Trenalia solo sitúa por horario NO está presente: decide la regla D.
        if (r is not None and r.id in ids_radar_ahora) or (x is not None and (r is None or not x.posicion_horario)):
            # Un congelado por posición no se rescata con Trenalia: bebe de Renfe como Radar y trae el mismo retraso
            # inflado (el 15255 reabría su alerta grave en cada vuelta en que Trenalia "servía", 2026-12-10).
            respaldo = None if r is not None and r.id in congelados else x
            consolidado = consolidar(r, respaldo, ahora=ahora)
            if consolidado.id in vistos:
                # calcular_cambios rechaza ids repetidos (romperían el upsert); aquí se avisa y se sigue
                # para que un dato raro de una fuente no tumbe todas las vueltas.
                log.warning(
                    "id repetido en la vuelta: %s",
                    consolidado.id,
                    extra={"evento": "id_repetido"},
                )
                continue
            vistos.add(consolidado.id)
            presentes.append(consolidado)
            if x is not None:
                o = obs_trenalia[x.id]
                observaciones.append(o.model_copy(update={"tren_id": consolidado.id}))

    viajes_renfe = {
        segmento: viajes_en_servicio(resp[nombre].datos, segmento)
        for nombre, segmento in FEEDS_RENFE.items()
        if disponible.get(nombre)
    }

    # --- Escritura: UNA transacción por vuelta ------------------------------------------------
    with motor.begin() as con:
        anteriores = leer_trenes(con)  # estado ANTES de la vuelta (también lo usa la detección)
        # Los que vuelven tras haber desaparecido hoy: con qué retraso se fueron (reaparición dudosa, fase 11).
        al_irse = retraso_al_desaparecer(con, [t.id for t in presentes if t.id not in anteriores])
        plan = calcular_cambios(
            anteriores,
            presentes,
            ahora=ahora,
            codigos_descartados=descartados,
            viajes_renfe=viajes_renfe,
            segmentos_sin_radar=sin_radar,
            llegados=llegados,
            duplicados=duplicados,
            retraso_al_irse=al_irse,
            dudosos=memoria.reapariciones_dudosas,
        )
        if nuevos_dudosos := plan.dudosos - memoria.reapariciones_dudosas:
            log.warning("Reaparición dudosa, se marca como dato no fiable: %s", ", ".join(sorted(nuevos_dudosos)))
        # Se olvidan los de antes de ayer: los ids acaban en la fecha del tren (AAAA-MM-DD, comparable como texto).
        desde = (ahora.date() - timedelta(days=1)).isoformat()
        memoria.reapariciones_dudosas = {i for i in memoria.reapariciones_dudosas | plan.dudosos if i[-10:] >= desde}
        aplicar_plan(con, plan)
        ids_en_trenes = {t.id for t in plan.trenes}
        # Clave foránea: solo observaciones de trenes que siguen en `trenes`.
        upsert(
            con,
            tablas.observaciones_fuente,
            [o for o in observaciones if o.tren_id in ids_en_trenes],
        )
        upsert(con, tablas.paradas_recorrido, [p for p in recorridos if p.tren_id in ids_en_trenes])
        upsert(con, tablas.estaciones, estaciones_nuevas)

        feeds = {
            segmento: cancelaciones_desde_feed(resp[nombre].datos, segmento=segmento, ts_ingesta=ahora)
            for nombre, segmento in FEEDS_RENFE.items()
            if nombre in resumen.pedidos and disponible[nombre]
        }
        if feeds:
            ids = [c.id for res in feeds.values() for c in res.validos]
            upsert(
                con,
                tablas.cancelaciones,
                plan_cancelaciones(leer_cancelaciones(con, ids), feeds, plan.trenes),
            )

        if "trenalia_incidencias" in resumen.pedidos:
            resultado = None
            if disponible["trenalia_incidencias"]:
                avisos = resp["trenalia_avisos"].datos if disponible.get("trenalia_avisos") else None
                resultado = incidencias_desde_trenalia(
                    resp["trenalia_incidencias"].datos,
                    avisos,
                    estaciones=memoria.estaciones,
                    ts_ingesta=ahora,
                )
            upsert(
                con,
                tablas.incidencias,
                plan_incidencias(leer_incidencias_activas(con), resultado),
            )

        anteriores = {
            (e.fuente, e.endpoint): e
            for e in (de_fila(EstadoFuente, f) for f in con.execute(select(tablas.estado_fuentes)))
        }
        estados = [
            fuentes.estado_fuente(resp[n], ahora, anteriores.get((resp[n].fuente, resp[n].endpoint)))
            for n in resumen.pedidos
        ]
        upsert(con, tablas.estado_fuentes, estados)

        # --- Detección de alertas (fase 3): sobre el estado que se acaba de guardar ---------------
        # Los umbrales se leen en cada vuelta: el operador puede cambiarlos desde la UI en cualquier momento.
        activas = leer_alertas_activas(con)
        detectadas = detectar_alertas(
            plan.trenes,
            leer_umbrales(con),
            memoria.referencias,
            activas,
            ahora=ahora,
            eventos=plan.eventos,
            anteriores=anteriores,
            # Posición anterior y actual de cada tren de Radar (memoria aún sin actualizar): saltos.
            pares_radar=[(memoria.ultimo_radar[t.id], t) for t in radar_ahora if t.id in memoria.ultimo_radar],
            incidencias=leer_incidencias_activas(con).values(),
        )
        alertas = ciclo_de_vida(activas, detectadas, ahora)
        upsert(con, tablas.alertas, alertas.a_guardar)

    # --- Memoria para la próxima vuelta (solo si la transacción se confirmó) -------------------
    memoria.ultimo_radar = {t.id: t for t in base_radar if t.id in ids_en_trenes}
    vivos = {(t.segmento, t.codigo_tren) for t in plan.trenes} | {(t.segmento, t.codigo_tren) for t in radar_ahora}
    codigos_vivos = {t.codigo_tren for t in plan.trenes}
    # Se olvidan las fechas de trenes que ya no están: mañana el mismo número será OTRO tren (otro día).
    memoria.fechas = {
        k: v for k, v in memoria.fechas.items() if k in vivos or (k[0] == "trenalia" and k[1] in codigos_vivos)
    }
    memoria.paradas_pedidas &= vivos
    memoria.fallos_recorrido = {k: v for k, v in memoria.fallos_recorrido.items() if k in vivos}
    resumen.trenes, resumen.eventos, resumen.borrados = (
        len(plan.trenes),
        len(plan.eventos),
        len(plan.ids_a_borrar),
    )
    resumen.alertas_activas, resumen.alertas_nuevas, resumen.alertas_cerradas = (
        alertas.activas,
        alertas.nuevas,
        alertas.cerradas,
    )
    return resumen


def limpiar_si_toca(motor: Engine, memoria: Memoria, dias: int, ahora: datetime, reloj: float) -> None:
    """Una vez al día (y al arrancar), borra el historial de más de `dias` días. Con 0 no borra nada.

    Lo hace el sondeo porque ya es quien escribe el historial: SQLite admite un solo escritor a la vez (ADR 0006).
    """
    ultima = memoria.ultima_limpieza
    if not dias or (ultima is not None and reloj - ultima < LIMPIEZA_CADA.total_seconds()):
        return
    memoria.ultima_limpieza = reloj  # antes de borrar: si falla, se reintenta mañana y no en cada vuelta
    with motor.begin() as con:
        eventos, alertas = borrar_historico(con, ahora - timedelta(days=dias))
    log.info(
        "limpieza: %d eventos y %d alertas cerradas de hace más de %d días",
        eventos,
        alertas,
        dias,
        extra={"evento": "limpieza", "eventos_borrados": eventos, "alertas_borradas": alertas},
    )


# =====================================================================================
# Comando
# =====================================================================================


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="ccf-sondeo", description="Sondea las fuentes y actualiza la base.")
    parser.add_argument("--una-vez", action="store_true", help="hace una sola vuelta y termina")
    args = parser.parse_args(argv)
    cargar_env()  # .env -> variables de entorno (antes de leer cualquier ajuste)
    configurar_logging()
    dias = retencion_dias()  # aquí y no en el bucle: un valor malo debe parar el arranque
    try:
        reserva = reservar_sondeo()  # hay que guardarla en una variable: si no, se cerraría y liberaría el puerto
    except SondeoEnMarcha as e:
        log.error(str(e), extra={"evento": "sondeo_duplicado"})
        sys.exit(1)

    motor = crear_motor()
    comprobar_esquema(motor)
    memoria = recuperar_memoria(motor)
    log.info(
        "sondeo iniciado: %d fechas, %d estaciones y %d referencias de retraso recuperadas",
        len(memoria.fechas),
        len(memoria.estaciones),
        len(memoria.referencias),
        extra={"evento": "inicio"},
    )

    with ClienteHTTP(user_agent()) as cliente:
        try:
            while True:
                inicio = time.monotonic()
                try:
                    r = una_vuelta(motor, cliente, memoria, datetime.now(UTC), inicio)
                    log.info(
                        "vuelta: %d trenes, %d eventos, %d desaparecidos, %d alertas activas (+%d -%d)",
                        r.trenes,
                        r.eventos,
                        r.borrados,
                        r.alertas_activas,
                        r.alertas_nuevas,
                        r.alertas_cerradas,
                        extra={
                            "evento": "vuelta",
                            "trenes": r.trenes,
                            "eventos": r.eventos,
                            "desaparecidos": r.borrados,
                            "sin_fecha": r.sin_fecha,
                            "alertas_activas": r.alertas_activas,
                            "alertas_nuevas": r.alertas_nuevas,
                            "alertas_cerradas": r.alertas_cerradas,
                            "pedidos": r.pedidos,
                            "no_disponibles": r.no_disponibles,
                            "duracion_s": round(time.monotonic() - inicio, 2),
                        },
                    )
                except Exception:  # una vuelta rota no debe parar el centro de control
                    log.exception("vuelta fallida: no se ha guardado nada de ella", extra={"evento": "vuelta_fallida"})
                try:
                    limpiar_si_toca(motor, memoria, dias, datetime.now(UTC), time.monotonic())
                except Exception:  # tampoco: sin limpiar un día solo se ocupa más disco
                    log.exception("limpieza fallida: no se ha borrado nada", extra={"evento": "limpieza_fallida"})
                if args.una_vez:
                    break
                time.sleep(max(0.0, INTERVALO.total_seconds() - (time.monotonic() - inicio)))
        except KeyboardInterrupt:
            log.info("sondeo detenido")
    motor.dispose()
    reserva.close()


if __name__ == "__main__":
    main()

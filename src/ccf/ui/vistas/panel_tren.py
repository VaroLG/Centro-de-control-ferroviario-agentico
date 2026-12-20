"""Panel lateral del tren elegido: su detalle, lo que dice cada fuente y sus alertas (diseño 5.6, D15).

El tren elegido vive en `st.session_state[CLAVE_TREN]` (lo escriben el mapa y la tabla de retrasos). Este
panel es la fuente de verdad de "qué tren está seleccionado": lee esa clave en cada ejecución y pide a la
API el detalle de ese id, esté o no en la lista que el mapa dibuja (el filtro "retraso ≥ X" puede
ocultarlo del mapa y el panel debe seguir mostrándolo).
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import streamlit as st

from ccf.api.esquemas import AlertaSalida, ObservacionSalida, TrenDetalle
from ccf.cliente_api import APINoDisponible, ClienteAPI, ErrorAPI
from ccf.processing.modelos import Segmento
from ccf.ui.estado import CLAVE_TREN, quitar_tren

# La API devuelve datetimes en UTC; a quien mira el panel hay que enseñarle la hora de Madrid. `ZoneInfo`
# conoce el cambio de hora de verano/invierno, algo que un desfase fijo de +1 h no sabría hacer.
ZONA_MADRID = ZoneInfo("Europe/Madrid")
SIN_DATO = "—"


def hora_local(momento: datetime | None) -> str:
    """'HH:MM' en hora de Madrid, o '—' si no hay dato."""
    if momento is None:
        return SIN_DATO
    return momento.astimezone(ZONA_MADRID).strftime("%H:%M")


def antiguedad_texto(momento: datetime | None, ahora: datetime | None = None) -> str:
    """Cuánto hace de un dato: 'hace 45 s' (menos de un minuto) o 'hace 7 min'. `ahora` solo se pasa en tests."""
    if momento is None:
        return SIN_DATO
    ahora = ahora or datetime.now(UTC)
    segundos = max(0, int((ahora - momento).total_seconds()))  # max: un reloj algo adelantado no da "hace -3 s"
    if segundos < 60:
        return f"hace {segundos} s"
    return f"hace {segundos // 60} min"


def _minutos(valor: int | None) -> str:
    return SIN_DATO if valor is None else f"{valor} min"


def _cifra(valor: int | None) -> str:
    """Solo el número, para st.metric (la unidad va en la etiqueta)."""
    return SIN_DATO if valor is None else str(valor)


def _origen_destino(tren: TrenDetalle) -> str:
    return f"{tren.origen_nombre or tren.origen_codigo} → {tren.destino_nombre or SIN_DATO}"


def _tipo_de_posicion(tren: TrenDetalle) -> str:
    """Dice de dónde sale la posición: del horario (no es tiempo real), estimada, o medida por la fuente."""
    if tren.posicion_horario:
        return "según el horario (no es tiempo real)"
    if tren.posicion_estimada:
        return "estimada"
    return "medida por la fuente"


def _linea_observacion(observacion: ObservacionSalida) -> str:
    """Lo que dice UNA fuente: retraso, si su posición es estimada y a qué hora lo dijo."""
    if observacion.posicion_estimada is None:
        posicion = SIN_DATO
    else:
        posicion = "estimada" if observacion.posicion_estimada else "medida"
    return (
        f"- **{observacion.fuente}**: retraso {_minutos(observacion.retraso_min)}, posición {posicion}, "
        f"dato de las {hora_local(observacion.ts_fuente)}"
    )


def _dibujar_detalle(tren: TrenDetalle) -> None:
    """Cabecera, recorrido, retraso, velocidad, antigüedad del dato y comparación de fuentes."""
    st.markdown(f"#### Tren {tren.codigo_tren}")
    st.caption(f"{tren.producto}{' · ' + tren.linea if tren.linea else ''}")
    st.markdown(f"**{_origen_destino(tren)}**")
    st.markdown(
        f"Próxima estación: **{tren.proxima_estacion_nombre or SIN_DATO}** "
        f"(llegada {hora_local(tren.proxima_llegada)})"
    )
    # Las dos cifras que más mira el operador, en grande (fase 11). Dos columnas y no tres: el panel es estrecho
    # (un cuarto de la página) y con tres los números se cortaban; la velocidad sigue como texto.
    # La unidad va en la etiqueta y no en la cifra: con "47 min" en una pantalla de 1422 px st.metric
    # recortaba a "47 …" (capturas del 19-dic); solo con el número cabe incluso con 3 dígitos.
    actual, proyectado = st.columns(2)
    actual.metric("Retraso (min)", _cifra(tren.retraso_min))
    proyectado.metric("Proyectado (min)", _cifra(tren.retraso_proyectado_min))
    velocidad = SIN_DATO if tren.velocidad_kmh is None else f"{tren.velocidad_kmh} km/h"
    st.markdown(f"Velocidad: **{velocidad}**")
    st.markdown(f"Dato de posición: **{antiguedad_texto(tren.ts_posicion)}**, posición {_tipo_de_posicion(tren)}")

    st.markdown("**Qué dice cada fuente**")
    if tren.observaciones:
        st.markdown("\n".join(_linea_observacion(o) for o in tren.observaciones))
    else:
        st.caption("Ninguna fuente lo ha visto todavía.")


def _dibujar_alertas(tren_id: str, alertas: Sequence[AlertaSalida] | None) -> None:
    """Alertas activas del tren. `alertas` es None cuando la petición falló: se avisa pero el panel sigue."""
    st.markdown("**Alertas activas**")
    if alertas is None:
        st.caption("No se pudieron pedir las alertas ahora; se reintentará en el siguiente refresco.")
        return
    # La API da todas las alertas activas; aquí se quedan las que nombran a este tren en `trenes`.
    del_tren = [a for a in alertas if tren_id in a.trenes]
    if not del_tren:
        st.caption("Este tren no tiene alertas activas.")
    for alerta in del_tren:
        st.markdown(f"- **{alerta.severidad}** · {alerta.titulo}")


def mostrar_panel_tren(cliente: ClienteAPI, alertas: Sequence[AlertaSalida] | None, segmento: Segmento) -> None:
    """Dibuja el panel del tren de `st.session_state[CLAVE_TREN]` (o la ayuda si no hay ninguno).

    `alertas`: las alertas activas ya pedidas por la pestaña (se filtran aquí por tren), o None si esa
    petición falló. `segmento`: el de la pestaña que dibuja el panel. Nunca lanza: un fallo de la API se
    cuenta en pantalla y el resto de la página sigue.
    """
    tren_id = st.session_state.get(CLAVE_TREN)
    # El tren elegido es UNO para toda la página, pero cada pestaña tiene su panel. Si el tren es de la otra
    # red (se eligió en LD y ahora se mira Cercanías), aquí no se enseña: la selección NO se borra, así que al
    # volver a su pestaña reaparece. Los ids empiezan por el segmento ('ld-…', 'cercanias-…').
    if tren_id is None or not tren_id.startswith(f"{segmento}-"):
        st.caption("Haz clic en un tren del mapa para ver su detalle.")
        return

    try:
        tren = cliente.tren(tren_id)
    except APINoDisponible as error:
        st.error(f"No se puede pedir el tren: la API en {error.url} no responde.")
        return
    except ErrorAPI as error:
        st.error(f"No se puede pedir el tren: la API respondió con un error ({error.codigo}).")
        return

    if tren is None:  # 404: el tren terminó su viaje (o su id ya no existe)
        st.warning("Este tren ya no está en circulación.")
    else:
        _dibujar_detalle(tren)
        _dibujar_alertas(tren_id, alertas)

    # `on_click` se ejecuta ANTES de volver a pintar: al terminar el clic, el panel ya ve la selección vacía.
    # (Un `if st.button(...)` quitaría la selección DESPUÉS de haber dibujado el panel, y habría que
    # forzar otra ejecución para ver el cambio.)
    st.button("Quitar selección", on_click=quitar_tren, args=(st.session_state,))

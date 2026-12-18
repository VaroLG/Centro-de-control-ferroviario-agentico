"""Zona de alertas (ambas redes): tabla, detalle con la evidencia y salto al tren (diseño 5.8, D17-D19).

Flujo del operador: elige una alerta en la tabla -> ve POR QUÉ saltó (la evidencia de la fase 3) -> si
quiere, pulsa "Ver en el mapa" y el panel cambia de pestaña (y de núcleo) y abre el panel lateral del tren.
Leer una alerta NO mueve al operador de pestaña: el salto es siempre un botón (D18).
"""

from collections.abc import MutableMapping, Sequence
from datetime import datetime
from typing import Any

import pandas as pd
import streamlit as st

from ccf.api.esquemas import AlertaSalida
from ccf.cliente_api import APINoDisponible, ClienteAPI, ErrorAPI
from ccf.detection.modelos import EvidenciaBase
from ccf.ui.conexion import REFRESCO_S
from ccf.ui.estado import CLAVE_ALERTA, PESTANA_CERCANIAS, pestana_de, seleccionar_tren
from ccf.ui.vistas.panel_tren import SIN_DATO, ZONA_MADRID

# Aviso "hay que repintar la página entera": lo deja `ir_al_tren` y lo consume `mostrar_alertas` (ver abajo).
CLAVE_SALTO_PENDIENTE = "_salto_pendiente"
CLAVE_TABLA = "tabla_alertas"
CLAVE_BOTON = "ver_en_el_mapa"

# Texto de cada campo de la evidencia (las unidades van en la etiqueta). Un campo sin entrada sale con su nombre.
_ETIQUETAS: dict[str, str] = {
    "tren_id": "Tren", "retraso_min": "Retraso (min)", "aviso_min": "Aviso (min)", "grave_min": "Grave (min)",
    "inusual": "Retraso inusual para este tren", "referencia_nivel": "Referencia (nivel)",
    "referencia_p95_min": "Referencia p95 (min)", "referencia_mes": "Referencia (mes)",
    "proxima_estacion_codigo": "Próxima estación (código)", "ultima_estacion_codigo": "Última estación (código)",
    "ts": "Hora del dato", "fuente": "Fuente", "ts_desde": "Posición anterior (hora)", "ts_hasta": "Posición nueva (hora)",
    "lat_desde": "Latitud anterior", "lon_desde": "Longitud anterior", "lat_hasta": "Latitud nueva",
    "lon_hasta": "Longitud nueva", "distancia_km": "Distancia (km)", "velocidad_aparente_kmh": "Velocidad aparente (km/h)",
    "visto_por_ultima_vez": "Visto por última vez", "en_marcha": "En marcha", "velocidad_kmh": "Velocidad (km/h)",
    "simultaneos": "Trenes caídos a la vez", "evento_id": "Evento", "lat": "Latitud", "lon": "Longitud",
    "motivo": "Motivo", "segmento": "Segmento", "nucleo": "Núcleo", "trenes_caidos": "Trenes caídos",
    "minutos_sin_mirar": "Minutos sin mirar", "incidencia_id": "Incidencia", "fuente_original": "Fuente original",
    "titulo_incidencia": "Título de la incidencia", "lineas": "Líneas", "trenes_retrasados": "Trenes retrasados",
    "linea": "Línea", "estacion_a": "Estación A (código)", "estacion_b": "Estación B (código)",
    "minimo_trenes": "Mínimo de trenes para alertar",
}


# Etiquetas para la tabla (fase 11): antes salían los valores internos de la API ("perdida_seguimiento", "ld").
_TIPOS: dict[str, str] = {
    "retraso": "Retraso", "corredor": "Corredor", "incidencia": "Incidencia",
    "perdida_seguimiento": "Pérdida de seguimiento", "fallo_fuente": "Fallo de fuente",
    "salto_posicion": "Salto de posición",
}
# El círculo de color se ve antes que la palabra: una grave salta a la vista entre muchos avisos.
_SEVERIDADES: dict[str, str] = {"grave": "🔴 Grave", "aviso": "🟠 Aviso", "info": "🔵 Info"}
_SEGMENTOS: dict[str | None, str] = {"ld": "LD/MD", "cercanias": "Cercanías", None: "Ambas"}
# Orden de la tabla: primero las graves. Un número por severidad para poder ordenar con `sorted`.
_RANGO_SEVERIDAD: dict[str, int] = {"grave": 0, "aviso": 1, "info": 2}


def ordenar_alertas(alertas: Sequence[AlertaSalida]) -> list[AlertaSalida]:
    """Graves primero, luego avisos, luego info (función pura).

    `sorted` es ESTABLE: dentro de cada severidad conserva el orden en que llegaron de la API (las más
    recientes primero), así que no hace falta ordenar también por fecha.
    """
    return sorted(alertas, key=lambda a: _RANGO_SEVERIDAD.get(a.severidad, len(_RANGO_SEVERIDAD)))


def filtrar_alertas(alertas: Sequence[AlertaSalida], mostrar_info: bool) -> list[AlertaSalida]:
    """Quita las alertas de severidad "info" salvo que el operador pida verlas (función pura)."""
    return [a for a in alertas if mostrar_info or a.severidad != "info"]


def fecha_hora_local(momento: datetime | None) -> str:
    """'dd/mm HH:MM' en hora de Madrid, o '—' si no hay dato."""
    return SIN_DATO if momento is None else momento.astimezone(ZONA_MADRID).strftime("%d/%m %H:%M")


def _valor_legible(valor: Any) -> str:
    """Texto de un valor de la evidencia: None -> '—', sí/no, horas de Madrid, listas separadas por comas."""
    if valor is None:
        return SIN_DATO
    if isinstance(valor, bool):  # antes que nada: en Python `bool` también es `int`
        return "sí" if valor else "no"
    if isinstance(valor, datetime):
        return fecha_hora_local(valor)
    if isinstance(valor, list):
        return ", ".join(_valor_legible(v) for v in valor) or SIN_DATO
    if isinstance(valor, dict):  # un `TrenRetrasado` ({"tren_id", "retraso_min"}) u otro objeto anidado futuro
        if {"tren_id", "retraso_min"} <= valor.keys():
            return f"{valor['tren_id']} ({valor['retraso_min']} min)"
        # Sin suponer claves: "clave: valor" por cada una, con los valores pasados por esta misma función.
        return ", ".join(f"{k}: {_valor_legible(v)}" for k, v in valor.items()) or SIN_DATO
    return str(valor)


def lineas_de_evidencia(evidencia: EvidenciaBase) -> list[str]:
    """Una línea Markdown por campo de la evidencia, con etiqueta en español (el "porqué" de la alerta).

    `model_dump()` incluye también los campos CALCULADOS (distancia y velocidad del salto de posición).
    `tipo` se omite: ya se ve en la tabla.
    """
    datos = evidencia.model_dump()  # sin mode="json": las horas siguen siendo datetime y se pasan a Madrid
    return [
        f"- **{_ETIQUETAS.get(campo, campo.replace('_', ' ').capitalize())}**: {_valor_legible(valor)}"
        for campo, valor in datos.items()
        if campo != "tipo"
    ]


def al_elegir_alerta(estado: MutableMapping[str, Any], evento: Any, ids_en_pantalla: Sequence[str]) -> None:
    """Copia el id de la alerta de la fila pulsada a `CLAVE_ALERTA` (función pura, sin Streamlit).

    Igual que `tablas.al_elegir_fila`: el evento trae NÚMEROS de fila y `ids_en_pantalla` está en el orden en
    que se dibujó la tabla. Sin selección o con una fila de un refresco anterior no cambia nada.
    """
    try:
        filas = evento["selection"]["rows"]
    except (KeyError, TypeError):
        return
    if filas and 0 <= filas[0] < len(ids_en_pantalla):
        estado[CLAVE_ALERTA] = ids_en_pantalla[filas[0]]


def ir_al_tren(estado: MutableMapping[str, Any], tren_id: str, nucleo: str | None = None) -> None:
    """Callback del botón "Ver en el mapa": selecciona el tren (pestaña, núcleo y tren) y pide repintar la página.

    Es la pieza que reutilizará el chat de la fase 7 para "enséñame ese tren".

    Por qué hace falta el aviso `CLAVE_SALTO_PENDIENTE`: la zona de alertas es un FRAGMENTO. Un callback de
    un widget que está dentro de un fragmento solo vuelve a ejecutar ese fragmento, y `st.tabs` está fuera:
    la pestaña no se redibujaría y el salto no se vería. Así que el callback (1) escribe la selección, que
    es legal porque los callbacks se ejecutan ANTES de crear los widgets de la pasada siguiente, y (2) deja
    este aviso. Luego `mostrar_alertas` lo ve, lo borra y pide `st.rerun(scope="app")`, que repinta todo.
    """
    seleccionar_tren(estado, tren_id, nucleo)
    estado[CLAVE_SALTO_PENDIENTE] = True


def _boton_ver_en_el_mapa(alerta: AlertaSalida) -> None:
    """Botón (con desplegable si la alerta nombra varios trenes) que lleva al tren afectado."""
    if not alerta.trenes:
        st.caption("Esta alerta no afecta a ningún tren concreto.")
        return

    clave_tren = f"tren_de_la_alerta-{alerta.id}"  # por alerta: las opciones cambian con cada una
    if len(alerta.trenes) > 1:
        st.selectbox("Tren afectado", alerta.trenes, key=clave_tren)

    def _al_pulsar() -> None:
        # Sin argumentos, como todo callback de widget: lo elegido está ya en `session_state`.
        tren_id = st.session_state.get(clave_tren, alerta.trenes[0])
        # El núcleo de la alerta solo vale para trenes de Cercanías (en LD no hay núcleos).
        nucleo = alerta.nucleo if pestana_de(tren_id) == PESTANA_CERCANIAS else None
        ir_al_tren(st.session_state, tren_id, nucleo)

    st.button("Ver en el mapa", key=CLAVE_BOTON, on_click=_al_pulsar)


def _dibujar_detalle(alerta: AlertaSalida) -> None:
    """Severidad, fechas y evidencia de la alerta elegida, y el botón para ir a su tren."""
    st.markdown(f"#### {alerta.titulo}")
    st.markdown(
        f"Severidad: **{_SEVERIDADES.get(alerta.severidad, alerta.severidad)}** "
        f"(máxima: **{_SEVERIDADES.get(alerta.severidad_max, alerta.severidad_max)}**) · "
        f"desde **{fecha_hora_local(alerta.primera_vez)}** · última vez **{fecha_hora_local(alerta.ultima_vez)}**"
    )
    st.markdown("**Por qué saltó**")
    st.markdown("\n".join(lineas_de_evidencia(alerta.evidencia)))
    _boton_ver_en_el_mapa(alerta)


def _tabla(alertas: Sequence[AlertaSalida]) -> None:
    ids = [a.id for a in alertas]
    tabla = pd.DataFrame(
        {
            # `.get(x, x)`: un valor nuevo que no tenga etiqueta sale tal cual, en vez de romper la tabla.
            "Severidad": [_SEVERIDADES.get(a.severidad, a.severidad) for a in alertas],
            "Tipo": [_TIPOS.get(a.tipo, a.tipo) for a in alertas],
            "Título": [a.titulo for a in alertas],
            "Red": [_SEGMENTOS.get(a.segmento, a.segmento) for a in alertas],
            "Desde": [fecha_hora_local(a.primera_vez) for a in alertas],
        }
    )

    def _al_elegir() -> None:
        al_elegir_alerta(st.session_state, st.session_state.get(CLAVE_TABLA), ids)

    st.dataframe(tabla, hide_index=True, key=CLAVE_TABLA, on_select=_al_elegir, selection_mode="single-row")


@st.fragment(run_every=REFRESCO_S)
def mostrar_alertas(cliente: ClienteAPI, mostrar_info: bool) -> None:
    """Pide las alertas activas (UNA petición por refresco) y dibuja tabla y detalle.

    Es un fragmento que se refresca solo. Si el salto está pendiente, se consume aquí (ver `ir_al_tren`).
    Se mira al PRINCIPIO, antes de pedir nada: así el salto no depende de que la API responda.
    """
    if st.session_state.pop(CLAVE_SALTO_PENDIENTE, False):
        st.rerun(scope="app")  # el aviso ya está borrado: la pasada siguiente no vuelve a entrar (sin bucle)

    st.subheader("Alertas")
    try:
        pagina = cliente.alertas(estado="activas", limit=500)
    except APINoDisponible as error:
        st.error(f"No se pueden pedir las alertas: la API en {error.url} no responde. Se reintentará en el refresco.")
        return
    except ErrorAPI as error:
        st.error(f"No se pueden pedir las alertas: la API respondió con un error ({error.codigo}).")
        return

    if pagina.total > pagina.limit:
        st.warning(f"Hay {pagina.total} alertas activas y solo se muestran las {pagina.limit} primeras.")

    alertas = ordenar_alertas(filtrar_alertas(pagina.items, mostrar_info))
    if not alertas:
        st.caption("No hay alertas activas.")
    else:
        _tabla(alertas)

    elegida_id = st.session_state.get(CLAVE_ALERTA)
    if elegida_id is None:
        if alertas:
            st.caption("Elige una alerta de la tabla para ver por qué saltó.")
        return
    elegida = next((a for a in alertas if a.id == elegida_id), None)
    if elegida is None:  # se cerró entre dos refrescos, o es de severidad info y ahora está oculta
        st.caption("La alerta elegida ya no está activa (o está oculta por el filtro).")
    else:
        _dibujar_detalle(elegida)

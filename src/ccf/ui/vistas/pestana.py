"""Contenido de una pestaña (LD/MD o Cercanías): mapa, tablas e incidencias (diseño 5.4, 5.5, 5.7).

`mostrar_pestana` es un FRAGMENTO que se refresca solo. Dentro de él se piden los datos a la API, se
dibuja y se manejan los clics del mapa y de la tabla sin volver a ejecutar toda la página.
"""

from collections.abc import MutableMapping, Sequence
from typing import Any

import streamlit as st

from ccf.api.esquemas import AlertaSalida, IncidenciaSalida, TrenSalida, UmbralesSalida
from ccf.cliente_api import APINoDisponible, ClienteAPI, ErrorAPI
from ccf.processing.modelos import Segmento
from ccf.ui.conexion import REFRESCO_S
from ccf.ui.estado import CLAVE_NUCLEO, CLAVE_SELECTOR_NUCLEO, CLAVE_TREN, CLAVE_VISTA_MAPA
from ccf.ui.mapa_logica import (
    VISTA_ESPANA,
    Vista,
    encuadre,
    filtrar_incidencias_por_nucleo,
    nucleos_con_trenes,
    resumir,
)
from ccf.ui.vistas.barra_lateral import Filtros
from ccf.ui.vistas.mapa import mostrar_mapa
from ccf.ui.vistas.panel_tren import SIN_DATO, mostrar_panel_tren
from ccf.ui.vistas.tablas import tabla_incidencias, tabla_retrasos


def vista_del_mapa(
    estado: MutableMapping[str, Any], clave_mapa: str, trenes: Sequence[TrenSalida], nucleo: str | None
) -> Vista:
    """Vista inicial del mapa: se calcula UNA vez por clave de mapa y se reutiliza mientras la clave no cambie.

    Por qué: el frontend de Streamlit compara en profundidad el `initialViewState` de cada pasada y, si
    difiere en lo más mínimo, mueve la cámara y el usuario pierde su zoom. `encuadre(trenes)` depende de
    las posiciones VIVAS, que cambian en cada refresco; sin guardarlo, el zoom se reseteaba cada 10 s.
    Solo "misma clave + vista idéntica" conserva el zoom.

    Se recalcula si cambia la clave (otro núcleo: la cámara debe saltar a su encuadre) o si lo guardado era
    España porque entonces no había trenes y ahora sí. Sin núcleo (LD, o "Todos") la vista es siempre España.
    """
    if not nucleo:
        return VISTA_ESPANA
    guardada = estado.get(CLAVE_VISTA_MAPA)
    if guardada is not None and guardada[0] == clave_mapa and not (guardada[1] == VISTA_ESPANA and trenes):
        return guardada[1]
    vista = encuadre(trenes)
    estado[CLAVE_VISTA_MAPA] = (clave_mapa, vista)
    return vista


def _trenes_y_nucleo_elegido(cliente: ClienteAPI, filtros: Filtros) -> tuple[list[TrenSalida], str | None]:
    """Dibuja el selector de núcleo de Cercanías y devuelve (trenes a mostrar, núcleo elegido o None).

    Las opciones salen de TODOS los trenes de Cercanías, pedidos sin núcleo y sin el filtro de retraso:
    así un núcleo no desaparece del selector porque el filtro de la barra lateral oculte sus trenes.
    """
    todos = cliente.trenes("cercanias")
    opciones = nucleos_con_trenes(todos)
    valores = [None] + [valor for valor, _ in opciones]  # None es "Todos"
    etiquetas = dict(opciones)  # valor de la API -> etiqueta

    # Si el núcleo guardado ya no tiene trenes, hay que olvidarlo ANTES de crear el widget: Streamlit
    # lanza una excepción si el valor guardado bajo la clave de un selectbox no está entre sus opciones.
    if st.session_state.get(CLAVE_NUCLEO) not in valores:
        st.session_state[CLAVE_NUCLEO] = None

    # Clave ESPEJO. Streamlit borra del `session_state` el estado de un widget cuando una pasada completa
    # no lo dibuja (aquí: el usuario va a la pestaña LD, las pestañas son perezosas y Cercanías no se
    # ejecuta). Si el selectbox usara CLAVE_NUCLEO como `key`, el núcleo elegido se perdería al volver.
    # Por eso el widget tiene su propia clave (desechable) y el valor "de verdad" vive en CLAVE_NUCLEO,
    # que no es de ningún widget y no se borra. Antes de crear el widget se le copia ese valor, y
    # `on_change` copia de vuelta lo que el usuario elija. `seleccionar_tren` (salto desde las alertas)
    # escribe CLAVE_NUCLEO, y el espejo lo recoge aquí en la pasada siguiente.
    st.session_state[CLAVE_SELECTOR_NUCLEO] = st.session_state[CLAVE_NUCLEO]

    def _copiar_al_estado() -> None:
        st.session_state[CLAVE_NUCLEO] = st.session_state[CLAVE_SELECTOR_NUCLEO]

    nucleo = st.selectbox(
        "Núcleo",
        valores,
        format_func=lambda valor: "Todos" if valor is None else etiquetas[valor],  # `valores` sale de `etiquetas`
        key=CLAVE_SELECTOR_NUCLEO,
        on_change=_copiar_al_estado,
    )

    # Sin núcleo ni filtro de retraso, la lista ya pedida es justo la que hay que mostrar: se reutiliza
    # y se evita una segunda petición. En otro caso se pide filtrada con la API, que sabe aplicar bien
    # `nucleo` y `retraso_min` (no se repite aquí su lógica).
    if nucleo is None and filtros.retraso_min is None:
        return todos, None
    return cliente.trenes("cercanias", nucleo=nucleo, retraso_min=filtros.retraso_min), nucleo


def _indicadores(
    trenes: Sequence[TrenSalida],
    incidencias: Sequence[IncidenciaSalida],
    alertas: Sequence[AlertaSalida] | None,
    segmento: Segmento,
    umbral: UmbralesSalida,
) -> None:
    """Fila de cifras sobre el mapa: el "estado de la red de un vistazo" (diseño §1; añadido en la fase 11).

    Todo sale de datos que la pestaña ya ha pedido: no hay peticiones nuevas. Las cuentas por color usan la
    misma regla que los puntos del mapa (`resumir` -> `color_retraso`), así que cifras y mapa cuadran siempre.
    """
    resumen = resumir(trenes, umbral)
    puntualidad = SIN_DATO if resumen.puntualidad is None else f"{round(resumen.puntualidad * 100)} %"
    # Alertas de ESTA red (las de `segmento=None` afectan a las dos) y sin las informativas.
    n_alertas = (
        SIN_DATO if alertas is None
        else sum(a.severidad != "info" and a.segmento in (segmento, None) for a in alertas)
    )
    cifras = [
        ("Trenes", resumen.total, "En circulación, con los filtros de la barra lateral."),
        ("En hora", puntualidad, f"Retraso menor de {umbral.aviso_min} min, sobre los trenes con dato."),
        ("Aviso", resumen.aviso, f"Retraso de {umbral.aviso_min} min o más (puntos ámbar)."),
        ("Grave", resumen.grave, f"Retraso de {umbral.grave_min} min o más (puntos rojos)."),
        ("Alertas", n_alertas, "Alertas activas de esta red, sin las informativas."),
        ("Incidencias", len(incidencias), "Incidencias activas publicadas por Renfe/Adif."),
    ]
    # `border=True` dibuja cada cifra como una tarjeta; seis columnas iguales en el ancho de la página.
    for columna, (etiqueta, valor, ayuda) in zip(st.columns(len(cifras)), cifras, strict=True):
        columna.metric(etiqueta, valor, help=ayuda, border=True)


def _leyenda(umbral: UmbralesSalida) -> None:
    """Qué significa cada color y símbolo del mapa (los colores de Markdown de Streamlit se parecen a los
    del mapa; los umbrales son los del segmento, que el operador puede cambiar en la barra lateral)."""
    st.caption(
        f":green[●] en hora (< {umbral.aviso_min} min) · :orange[●] aviso (≥ {umbral.aviso_min} min) · "
        f":red[●] grave (≥ {umbral.grave_min} min) · :gray[●] sin dato · :violet[▲] incidencia · ○ tren elegido"
    )


@st.fragment(run_every=REFRESCO_S)
def mostrar_pestana(cliente: ClienteAPI, segmento: Segmento, filtros: Filtros) -> None:
    """Pide a la API los datos del segmento y dibuja mapa, tabla de retrasos e incidencias.

    `@st.fragment(run_every=...)`: Streamlit vuelve a ejecutar SOLO esta función cada REFRESCO_S segundos
    (y cuando se interactúa con un widget de dentro), sin tocar la barra lateral ni el resto de la
    página. Los argumentos se conservan entre ejecuciones; si cambian los filtros de la barra lateral,
    se re-ejecuta el script entero y el fragmento recibe los nuevos.

    En Cercanías la pestaña añade, dentro del propio fragmento, el selector de núcleo (D10, D11); en
    LD/MD no hay núcleos y `nucleo` es siempre None.
    """
    nucleo = None
    try:
        if segmento == "cercanias":
            trenes, nucleo = _trenes_y_nucleo_elegido(cliente, filtros)
        else:
            trenes = cliente.trenes(segmento, retraso_min=filtros.retraso_min)
        # La API y las fuentes llaman distinto a los núcleos: se pide por segmento y se filtra aquí.
        incidencias = filtrar_incidencias_por_nucleo(cliente.incidencias(segmento=segmento), nucleo)
        umbral = cliente.umbrales().get(segmento)
    except APINoDisponible as error:
        st.error(f"No se pueden pedir los trenes: la API en {error.url} no responde. Se reintentará en el refresco.")
        return
    except ErrorAPI as error:
        st.error(f"No se pueden pedir los trenes: la API respondió con un error ({error.codigo}).")
        return
    if umbral is None:  # /umbrales no trae este segmento: no debería pasar, pero no se rompe la página
        st.error("No se pueden pedir los trenes: la API no devuelve los umbrales de este segmento.")
        return

    # Las alertas activas se piden UNA vez por refresco y el panel filtra las de su tren. Se piden aparte del
    # bloque anterior: si fallan, la pestaña no se pierde y el panel lo cuenta con una nota (None = fallaron).
    alertas: list[AlertaSalida] | None
    try:
        alertas = cliente.alertas(estado="activas").items
    except (APINoDisponible, ErrorAPI):
        alertas = None

    _indicadores(trenes, incidencias, alertas, segmento, umbral)
    if not trenes:
        st.info("No hay trenes en este momento con los filtros elegidos.")

    # Mapa ancho a la izquierda y panel del tren a la derecha. El panel se dibuja dentro de este fragmento: así,
    # al pulsar un tren en el mapa (que solo vuelve a ejecutar el fragmento) el panel se actualiza.
    columna_mapa, columna_panel = st.columns([3, 1])
    with columna_mapa:
        # LD: siempre España entera. Cercanías con núcleo: la vista encuadra sus trenes (sin trenes, España).
        # La clave incluye segmento y núcleo: al cambiar de núcleo la clave cambia, el mapa se crea de nuevo
        # y la cámara salta al nuevo encuadre; entre refrescos la clave y la vista son idénticas (la vista
        # se guarda, ver `vista_del_mapa`) y el mapa conserva el zoom que el usuario haya puesto.
        clave_mapa = f"mapa-{segmento}-{nucleo or 'todos'}"
        vista = vista_del_mapa(st.session_state, clave_mapa, trenes, nucleo)
        mostrar_mapa(trenes, incidencias, umbral, vista, st.session_state.get(CLAVE_TREN), clave=clave_mapa)
        _leyenda(umbral)
    with columna_panel, st.container(border=True):  # el borde separa el panel del mapa (fase 11)
        mostrar_panel_tren(cliente, alertas, segmento)

    tab_retrasos, tab_incidencias = st.tabs(["Retrasos", "Incidencias"])
    with tab_retrasos:
        tabla_retrasos(trenes, clave=f"tabla_retrasos-{segmento}-{nucleo or 'todos'}")
    with tab_incidencias:
        if incidencias:
            tabla_incidencias(incidencias)
        else:
            st.caption("No hay incidencias activas.")

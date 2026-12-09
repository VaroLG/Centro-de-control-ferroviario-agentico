"""Dobles de prueba para el panel: un cliente de API falso, sin red ni servidor.

`ClienteFalso` tiene la misma interfaz que `ccf.cliente_api.ClienteAPI`, pero devuelve lo que se deja
en sus atributos y apunta cada llamada en `llamadas`. Los tests de la UI lo inyectan en
`st.session_state["_cliente_api"]` (ver `ccf.ui.conexion`) antes de ejecutar la app con `AppTest`.

Las tareas siguientes (pestañas, mapa, alertas) solo tienen que rellenar los atributos que necesiten.
"""

from datetime import UTC, date, datetime

from ccf.api.esquemas import (
    AlertaSalida,
    CitaSalida,
    ConsultaSalida,
    ConversacionSalida,
    EstacionAfectadaSalida,
    IncidenciaSalida,
    ObservacionSalida,
    Pagina,
    Salud,
    TrenDetalle,
    TrenSalida,
    TurnoSalida,
    UmbralesSalida,
)
from ccf.cliente_api import APINoDisponible, ErrorAPI
from ccf.detection.modelos import EvidenciaRetraso

AHORA = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def tren_falso(
    codigo="1", segmento="ld", lat=40.4, lon=-3.7, retraso=0, nucleo=None, linea=None, **extra
) -> TrenSalida:
    """Un `TrenSalida` mínimo y válido; `extra` sobrescribe cualquier otro campo."""
    campos = {
        "id": f"{segmento}-{codigo}-2026-12-03", "codigo_tren": codigo, "segmento": segmento,
        "fecha_salida": date(2026, 12, 3), "producto": "AVE", "linea": linea, "nucleo": nucleo,
        "origen_codigo": "10000", "origen_nombre": "Madrid", "destino_nombre": "Sevilla", "lat": lat, "lon": lon,
        "posicion_estimada": False, "posicion_horario": False, "retraso_min": retraso, "material": [],
        "obsoleto": False, "dato_incompleto": False, "ts_posicion": AHORA, "ts_fuente": AHORA,
        "ts_ingesta": AHORA, "fuente": "radar",
    }
    return TrenSalida(**{**campos, **extra})


def incidencia_falsa(id="i1", segmento="ld", nucleo=None, titulo="Corte de vía", estaciones=None) -> IncidenciaSalida:
    """Una `IncidenciaSalida` mínima y válida (por defecto con una estación con coordenadas)."""
    if estaciones is None:
        estaciones = [EstacionAfectadaSalida(nombre="Atocha", lat=40.41, lon=-3.69)]
    return IncidenciaSalida(
        id=id, fuente_original="ADIF", titulo=titulo, texto="texto", nivel="afecta", segmento=segmento,
        nucleo=nucleo, lineas=["C-1"], estaciones=estaciones, trenes=[], primera_vez_vista=AHORA, activa=True,
        ts_fuente=AHORA, ts_ingesta=AHORA,
    )


def detalle_falso(codigo="1", segmento="ld", observaciones=None, **extra) -> TrenDetalle:
    """Un `TrenDetalle` válido (un `TrenSalida` más `observaciones`); por defecto una sola fuente, "radar"."""
    if observaciones is None:
        ahora = datetime.now(UTC)
        observaciones = [
            ObservacionSalida(fuente="radar", retraso_min=12, posicion_estimada=False, ts_fuente=ahora, ts_ingesta=ahora)
        ]
    base = tren_falso(codigo, segmento, **extra)
    return TrenDetalle(**base.model_dump(), observaciones=observaciones)


def alerta_falsa(
    id="a1", trenes=("ld-1-2026-12-03",), severidad="aviso", titulo="Retraso de 35 min", evidencia=None, **extra
) -> AlertaSalida:
    """Una `AlertaSalida` de retraso mínima y válida que afecta a los trenes dados.

    `evidencia` sustituye a la de retraso por defecto; `extra` sobrescribe cualquier otro campo (`segmento`, `nucleo`...).
    """
    if evidencia is None:
        tren = trenes[0] if trenes else "ld-9-2026-12-03"  # la evidencia de retraso siempre nombra un tren
        evidencia = EvidenciaRetraso(tren_id=tren, retraso_min=35, ts=AHORA, aviso_min=30, grave_min=60)
    campos = {
        "id": id, "tipo": evidencia.tipo, "clave": evidencia.clave, "activa": True, "severidad": severidad,
        "severidad_max": severidad, "titulo": titulo, "segmento": "ld", "trenes": list(trenes), "estaciones": [],
        "evidencia": evidencia, "primera_vez": AHORA, "ultima_vez": AHORA,
    }
    return AlertaSalida(**{**campos, **extra})


def cita_falsa(marca="F1", vigente=True, **extra) -> CitaSalida:
    """Una `CitaSalida` mínima y válida (un fragmento de la normativa citado como [F…])."""
    campos = {
        "marca": marca, "doc": "rcf", "titulo_doc": "Reglamento de circulación", "seccion": "Art. 1",
        "url_origen": "https://www.boe.es/rcf", "vigente": vigente,
    }
    return CitaSalida(**{**campos, **extra})


def consulta_falsa(conversacion_id="c1", respuesta="Respuesta del asistente", **extra) -> ConsultaSalida:
    """Una `ConsultaSalida` mínima y válida (lo que devuelve POST /consulta); `extra` sobrescribe cualquier campo."""
    campos = {
        "conversacion_id": conversacion_id, "respuesta": respuesta, "citas": [], "fuentes": [],
        "herramientas_usadas": [], "rechazada": False, "motivo": None, "proveedor": "falso", "modelo": "falso",
        "latencia_ms": 1500, "tokens_entrada": 40, "tokens_salida": 20,
    }
    return ConsultaSalida(**{**campos, **extra})


class ClienteFalso:
    """Imita a `ClienteAPI`: datos en atributos, registro de llamadas y modo "API caída"."""

    url = "http://api-falsa:8000"

    def __init__(self, **atributos) -> None:
        # Valores por defecto razonables: todo vacío y los umbrales de fábrica.
        self.salud_respuesta = Salud(estado="ok", ultima_actualizacion=datetime.now(UTC), antiguedad_s=8.0)
        self.trenes_por_segmento: dict[str, list[TrenSalida]] = {"ld": [], "cercanias": []}
        self.detalles: dict[str, TrenDetalle] = {}
        self.incidencias_lista: list[IncidenciaSalida] = []
        self.alertas_lista: list[AlertaSalida] = []
        self.alertas_total: int | None = None  # si se pone, es el `total` que declara la página (p. ej. 600)
        self.error_alertas: ErrorAPI | None = None  # si se pone, `alertas` lo lanza (el resto sigue bien)
        self.umbrales_dict = {
            "ld": UmbralesSalida(segmento="ld", aviso_min=30, grave_min=60),
            "cercanias": UmbralesSalida(segmento="cercanias", aviso_min=15, grave_min=30),
        }
        self.error_al_guardar: ErrorAPI | None = None  # si se pone, `guardar_umbrales` lo lanza
        # Chat (Tarea 9): conversaciones guardadas por id y, si se pone, el error que lanza `consultar`.
        self.conversaciones: dict[str, ConversacionSalida] = {}
        self.error_consulta: ErrorAPI | None = None
        self.caida = False  # True: todos los métodos lanzan APINoDisponible
        self.llamadas: list[tuple] = []  # (nombre del método, *valores de los argumentos)
        for nombre, valor in atributos.items():  # ClienteFalso(caida=True, ...) para ajustar en una línea
            setattr(self, nombre, valor)

    def _registrar(self, metodo: str, *valores) -> None:
        """Apunta la llamada y simula la caída si toca."""
        self.llamadas.append((metodo, *valores))
        if self.caida:
            raise APINoDisponible(self.url)

    def salud(self) -> Salud:
        self._registrar("salud")
        return self.salud_respuesta

    def trenes(self, segmento=None, nucleo=None, retraso_min=None) -> list[TrenSalida]:
        self._registrar("trenes", segmento, nucleo, retraso_min)
        return list(self.trenes_por_segmento.get(segmento, []))

    def tren(self, tren_id: str) -> TrenDetalle | None:
        self._registrar("tren", tren_id)
        return self.detalles.get(tren_id)

    def incidencias(self, segmento=None, nucleo=None, estado="activas") -> list[IncidenciaSalida]:
        self._registrar("incidencias", segmento, nucleo, estado)
        return list(self.incidencias_lista)

    def alertas(self, estado="activas", severidad_min=None, limit=500, offset=0) -> Pagina[AlertaSalida]:
        self._registrar("alertas", estado, severidad_min, limit, offset)
        if self.error_alertas is not None:
            raise self.error_alertas
        total = len(self.alertas_lista) if self.alertas_total is None else self.alertas_total
        return Pagina[AlertaSalida](total=total, limit=limit, offset=offset, items=list(self.alertas_lista))

    def umbrales(self) -> dict[str, UmbralesSalida]:
        self._registrar("umbrales")
        return dict(self.umbrales_dict)

    def guardar_umbrales(self, segmento, aviso_min, grave_min, clave) -> UmbralesSalida:
        self._registrar("guardar_umbrales", segmento, aviso_min, grave_min, clave)
        if self.error_al_guardar is not None:
            raise self.error_al_guardar
        nuevos = UmbralesSalida(
            segmento=segmento, aviso_min=aviso_min, grave_min=grave_min, actualizado=datetime.now(UTC)
        )
        self.umbrales_dict[segmento] = nuevos
        return nuevos

    def consultar(self, pregunta, conversacion_id=None) -> ConsultaSalida:
        """Responde siempre lo mismo y, como la API real, guarda el turno en la conversación."""
        self._registrar("consultar", pregunta, conversacion_id)
        if self.error_consulta is not None:
            raise self.error_consulta
        salida = consulta_falsa(conversacion_id=conversacion_id, respuesta=f"Respuesta a: {pregunta}")
        guardada = self.conversaciones.setdefault(
            conversacion_id, ConversacionSalida(conversacion_id=conversacion_id, turnos=[])
        )
        guardada.turnos.append(TurnoSalida(pregunta=pregunta, respuesta=salida))
        return salida

    def conversacion(self, conversacion_id) -> ConversacionSalida | None:
        self._registrar("conversacion", conversacion_id)
        return self.conversaciones.get(conversacion_id)

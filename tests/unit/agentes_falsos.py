"""Dobles de prueba compartidos por los tests de los agentes (Tarea 4 y siguientes de docs/plan_agentes.md).

Son FUNCIONES normales, no fixtures: cada archivo de tests declara sus fixtures llamándolas. Así no hace falta
`conftest.py` ni imports "mágicos" de fixtures, y la Tarea 6 (grafo) puede reutilizar la misma base.

- `base_de_ejemplo()`: base SQLite en memoria con trenes, estaciones, incidencias, alertas y eventos.
- `cliente_contra(motor)`: `ClienteAPI` que habla con la API REAL en memoria (TestClient), como en
  test_cliente_api.py: si la API cambia un esquema, estos tests rompen.
- `cliente_sin_api()`: `ClienteAPI` cuya red siempre falla (APINoDisponible en cada llamada).
- `api_con_agente(guion)`: la API en memoria con un `ServicioAgente` de prueba (Tarea 8).
- `BuscadorFalso`: sustituye a `ccf.rag.busqueda.buscar` y apunta con qué argumentos lo llamaron.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool

from ccf.api.app import crear_app
from ccf.api.dependencias import ahora
from ccf.cliente_api import ClienteAPI
from ccf.detection.modelos import Alerta, EvidenciaRetraso
from ccf.processing.modelos import (
    Cancelacion,
    Estacion,
    EstacionAfectada,
    EventoRetraso,
    Incidencia,
    ParadaRecorrido,
    Tren,
)
from ccf.rag.modelos import Filtros, Fragmento, FragmentoEncontrado, ResultadoBusqueda
from ccf.storage import tablas
from ccf.storage.conexion import crear_motor
from ccf.storage.repositorio import upsert

# 12:00 UTC = 13:00 en Madrid (invierno). Todos los trenes salen "hoy", el 9 de diciembre.
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
HOY = date(2026, 12, 9)
AVILA = "37200"
TREN_QUE_YA_LLEGO = "999"  # tiene eventos pero ya no está en /trenes (llegó a destino)
TEXTO_LARGO = "Obras en la estación de Ávila. " * 20  # ~620 caracteres: la herramienta debe recortarlo


def tren(codigo: str, **cambios) -> Tren:
    """Un `Tren` de LD válido que sale hoy; `cambios` sobrescribe cualquier campo."""
    datos = {
        "codigo_tren": codigo, "segmento": "ld", "fecha_salida": HOY, "producto": "AVE",
        "origen_codigo": "60000", "origen_nombre": "Madrid", "destino_nombre": "Sevilla",
        "lat": 40.4, "lon": -3.7, "posicion_estimada": False, "obsoleto": False,
        "retraso_min": 10, "retraso_registrado_min": 10,
        "ts_posicion": T0, "ts_fuente": T0, "ts_ingesta": T0, "fuente": "radar",
    }
    datos.update(cambios)
    return Tren(**datos)


def _poblar(motor) -> None:
    # 15 trenes con retraso de 6 a 20 min; el de 20 se ingirió un minuto más tarde (para probar `hora`).
    trenes = [
        tren(str(100 + i), retraso_min=6 + i, retraso_registrado_min=6 + i,
             ts_ingesta=T0 + timedelta(minutes=1) if i == 14 else T0, fuente="trenalia" if i == 14 else "radar")
        for i in range(15)
    ]
    trenes += [
        tren("200", retraso_min=2, retraso_registrado_min=2),  # por debajo del mínimo
        tren("201", retraso_min=None, retraso_registrado_min=None),  # retraso desconocido
        # El 00622 circula dos días seguidos (salió ayer y sale hoy): estado_tren debe devolver los dos.
        # Operador Renfe: el grafo lo toma de aquí si la pregunta no lo dice (diseno_agentes A9).
        tren("00622", retraso_min=3, retraso_registrado_min=3, proxima_estacion_codigo=AVILA,
             proxima_estacion_nombre="Ávila", operador="Renfe"),
        tren("00622", fecha_salida=HOY - timedelta(days=1), retraso_min=0, retraso_registrado_min=0,
             proxima_estacion_codigo=AVILA, proxima_estacion_nombre="Ávila", operador="Renfe"),
        # Acaba de pasar por Ávila camino de Chamartín. Sin recorrido (como Cercanías): solo se sabe su última estación.
        tren("300", retraso_min=1, retraso_registrado_min=1, ultima_estacion_codigo=AVILA,
             proxima_estacion_codigo="17000", proxima_estacion_nombre="Madrid-Chamartín"),
        # Cercanías congelado (posición fija, retraso que sube con el reloj): obsoleto. No debe salir como el más retrasado.
        tren("15255", segmento="cercanias", producto="Cercanías", retraso_min=379, retraso_registrado_min=379, obsoleto=True),
        # Cercanías camino de Atocha Cercanías (retraso < 5: no cambia las cuentas de trenes_con_retraso).
        tren("20113", segmento="cercanias", producto="Cercanías", retraso_min=3, retraso_registrado_min=3,
             proxima_estacion_codigo="18000", proxima_estacion_nombre="Madrid - Atocha Cercanías"),
        # En el andén de Ávila: Radar da la misma estación como última y como próxima. Aún no ha pasado por ella.
        tren("301", retraso_min=1, retraso_registrado_min=1, ultima_estacion_codigo=AVILA,
             proxima_estacion_codigo=AVILA, proxima_estacion_nombre="Ávila"),
    ]
    # Tres LD con recorrido (retraso < 5 para no cambiar las cuentas de trenes_con_retraso):
    # 00400 pasó por Ávila a las 11:26 (11:22 + 4); 00402 salió de Ávila a las 09:00; 00403 aún no ha llegado.
    trenes += [
        tren("00400", retraso_min=4, retraso_registrado_min=4, ultima_estacion_codigo=AVILA,
             proxima_estacion_codigo="11000", proxima_estacion_nombre="Medina del Campo", destino_nombre="Salamanca"),
        tren("00402", retraso_min=0, retraso_registrado_min=0, origen_codigo=AVILA, origen_nombre="Ávila",
             ultima_estacion_codigo="17000", proxima_estacion_codigo="60000", proxima_estacion_nombre="Madrid-Puerta de Atocha", destino_nombre="Madrid",
             destino_codigo="60000"),
        tren("00403", retraso_min=2, retraso_registrado_min=2, proxima_estacion_codigo=AVILA, proxima_estacion_nombre="Ávila",
             destino_nombre="Ávila"),
        # Madrid → Pamplona con 6 paradas, camino de la 2.ª (Guadalajara): 5 por delante, para T3 (2026-12-11).
        tren("00605", retraso_min=3, retraso_registrado_min=3, ultima_estacion_codigo="60000",
             proxima_estacion_codigo="70200", proxima_estacion_nombre="Guadalajara", destino_codigo="80100",
             destino_nombre="Pamplona/Iruña", anden_proximo="3", velocidad_kmh=180, material=["S-120"], accesible=True),
    ]

    def recorrido(codigo: str, *paradas: tuple[str, str, datetime | None, datetime | None]) -> list[ParadaRecorrido]:
        return [
            ParadaRecorrido(tren_id=f"ld-{codigo}-{HOY}", orden=i, estacion_codigo=c, estacion_nombre=n,
                            llegada_prevista=llegada, salida_prevista=salida)
            for i, (c, n, llegada, salida) in enumerate(paradas, start=1)
        ]

    def a_las(hora: int, minuto: int) -> datetime:
        return T0.replace(hour=hora, minute=minuto)

    paradas = [
        *recorrido("00400", ("60000", "Madrid-Puerta de Atocha", None, a_las(10, 0)), (AVILA, "Ávila", a_las(11, 20), a_las(11, 22)),
                   ("11000", "Medina del Campo", a_las(12, 10), a_las(12, 12)), ("30100", "Salamanca", a_las(13, 0), None)),
        *recorrido("00402", (AVILA, "Ávila", None, a_las(9, 0)), ("17000", "Madrid-Chamartín", a_las(10, 30), a_las(10, 32)),
                   ("60000", "Madrid-Puerta de Atocha", a_las(10, 45), None)),
        *recorrido("00403", ("60000", "Madrid-Puerta de Atocha", None, a_las(11, 30)), (AVILA, "Ávila", a_las(12, 50), None)),
        *recorrido("00605", ("60000", "Madrid-Puerta de Atocha", None, a_las(8, 0)),
                   ("70200", "Guadalajara", a_las(8, 30), a_las(8, 31)), ("70600", "Calatayud", a_las(9, 20), a_las(9, 22)),
                   ("71801", "Zaragoza-Delicias", a_las(10, 0), a_las(10, 5)), ("80001", "Tudela de Navarra", a_las(10, 50),
                   a_las(10, 52)), ("80100", "Pamplona/Iruña", a_las(11, 40), None)),
    ]
    estaciones = [
        Estacion(codigo=AVILA, nombre="Ávila", lat=40.66, lon=-4.68, ciudad="Ávila", es_cercanias=False, accesibilidad=2),
        Estacion(codigo="37201", nombre="Ávila-Norte", lat=40.67, lon=-4.69, ciudad="Ávila", es_cercanias=False),
        Estacion(codigo="17000", nombre="Madrid-Chamartín", lat=40.47, lon=-3.68, ciudad="Madrid", es_cercanias=True),
        # Con 60000, el complejo "Atocha" de data/estaciones_alias.json (E2, 2026-12-11).
        Estacion(codigo="18000", nombre="Madrid - Atocha Cercanías", lat=40.41, lon=-3.69, ciudad="Madrid",
                 es_cercanias=True),
        # Dos estaciones con el MISMO nombre, como en el catálogo real (E1): solo se distinguen por el código.
        Estacion(codigo="05951", nombre="Cartagena", lat=37.60, lon=-0.98, es_cercanias=False),
        Estacion(codigo="61307", nombre="Cartagena", lat=37.61, lon=-0.98, ciudad="Cartagena", es_cercanias=False),
        Estacion(codigo="80100", nombre="Pamplona/Iruña", lat=42.83, lon=-1.66, ciudad="Pamplona", es_cercanias=False),
        Estacion(codigo="60000", nombre="Madrid-Puerta de Atocha", lat=40.41, lon=-3.69, ciudad="Madrid",
                 es_cercanias=True),
    ]
    base_incidencia = {
        "fuente_original": "ADIF", "nivel": "afecta", "segmento": "ld", "primera_vez_vista": T0, "activa": True,
        "ts_fuente": T0, "ts_ingesta": T0, "url": "https://www.adif.es/aviso",
    }
    incidencias = [
        Incidencia(id="I-AVILA", titulo="Obras en Ávila", texto=TEXTO_LARGO,
                   estaciones=[EstacionAfectada(nombre="Ávila", codigo=AVILA)], **base_incidencia),
        Incidencia(id="I-OTRA", titulo="Avería en Sevilla", texto="Avería.", nucleo="sevilla",  # así lo da Renfe
                   estaciones=[EstacionAfectada(nombre="Sevilla")], **base_incidencia),
    ]
    evidencia = EvidenciaRetraso(tren_id=f"ld-00622-{HOY}", retraso_min=35, ts=T0, aviso_min=30, grave_min=60)
    alertas = [
        Alerta(evidencia=evidencia, severidad="aviso", titulo="Retraso en Ávila", segmento="ld",
               estaciones=[AVILA], primera_vez=T0, ultima_vez=T0),
        # Otra evidencia (otro tren): el id de la alerta sale de (tipo, clave, primera_vez) y si no se pisarían.
        Alerta(evidencia=evidencia.model_copy(update={"tren_id": f"ld-100-{HOY}"}), severidad="grave",
               titulo="Retraso en otro sitio", segmento="ld",
               primera_vez=T0, ultima_vez=T0),
    ]
    # 12 eventos, uno por minuto de 12:00 a 12:11 UTC, de un tren que ya no circula.
    id_que_llego = f"ld-00999-{HOY}"
    eventos = [
        EventoRetraso(tren_id=id_que_llego, codigo_tren="00999", segmento="ld", ts=T0 + timedelta(minutes=m),
                      tipo="aparece" if m == 0 else "cambio_retraso", retraso_min=m,
                      retraso_anterior_min=None if m == 0 else m - 1, proxima_estacion_codigo=AVILA)
        for m in range(12)
    ]
    # Cancelaciones de Renfe (C3, 2026-12-11): el 00777 no circula; el 00622 SÍ (la fecha del trip_id de Renfe no es
    # la del tren: puede ser de otro día o parcial); la del 00400 ya no está vigente.
    cancelaciones = [
        Cancelacion(trip_id=f"{c}1{HOY}", segmento="ld", fecha_salida=HOY, codigo_tren=c, primera_vez_vista=T0,
                    ts_fuente=T0, vigente=vigente)
        for c, vigente in [("00777", True), ("00622", True), ("00400", False)]
    ]
    with motor.begin() as con:
        for tabla, modelos in [
            (tablas.trenes, trenes), (tablas.paradas_recorrido, paradas),  # paradas detrás: clave foránea
            (tablas.estaciones, estaciones), (tablas.incidencias, incidencias),
            (tablas.alertas, alertas), (tablas.eventos_retraso, eventos), (tablas.cancelaciones, cancelaciones),
        ]:
            upsert(con, tabla, modelos)


def base_de_ejemplo():
    """Motor SQLite en memoria (compartido entre hilos, como en test_api.py) ya poblado."""
    motor = crear_motor("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    tablas.metadata.create_all(motor)
    _poblar(motor)
    return motor


@contextmanager
def cliente_contra(motor):
    """`ClienteAPI` sobre la API real en memoria. Uso: `with cliente_contra(motor) as cliente: ...`."""
    app = crear_app(motor, agente=None)  # sin agente: el de verdad leería LLM_* y abriría data/conversaciones.db
    app.dependency_overrides[ahora] = lambda: T0  # reloj fijo
    with TestClient(app) as http:
        yield ClienteAPI(http=http)


@contextmanager
def api_con_agente(guion=(), grafo=None, tiempo_maximo_s: float = 90):
    """TestClient de la API con un `ServicioAgente` de prueba en `app.state.agente`. Da `(http, llm)`.

    Orden obligado: primero el TestClient y después el servicio, porque sus herramientas leen la API por HTTP
    a través de ese mismo cliente (como el agente de verdad, que llama a su propia API). `grafo` sustituye al
    de verdad (p. ej. uno que tarda más que `tiempo_maximo_s`)."""
    # Imports aquí dentro: el resto de este módulo no necesita el extra `agentes`.
    from langgraph.checkpoint.memory import InMemorySaver

    from ccf.agentes.grafo import construir_grafo
    from ccf.agentes.herramientas import Herramientas
    from ccf.agentes.llm import ModeloFalso
    from ccf.agentes.servicio import ServicioAgente

    app = crear_app(base_de_ejemplo(), agente=None)
    app.dependency_overrides[ahora] = lambda: T0
    with TestClient(app) as http:
        llm = ModeloFalso(guion=list(guion))
        herramientas = Herramientas(ClienteAPI(http=http), BuscadorFalso(), ahora=lambda: T0, glosario={})
        checkpointer = InMemorySaver()
        grafo = grafo or construir_grafo(llm, herramientas, checkpointer, {}, lambda: T0)
        app.state.agente = ServicioAgente(grafo, checkpointer, "falso", "falso", tiempo_maximo_s)
        try:
            yield http, llm
        finally:
            app.state.agente.cerrar()


def cliente_sin_api() -> ClienteAPI:
    """Toda petición falla con ConnectError → el cliente lanza APINoDisponible."""

    def sin_red(peticion: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sin red", request=peticion)

    return ClienteAPI(http=httpx.Client(transport=httpx.MockTransport(sin_red), base_url="http://api-caida"))


def fragmento_encontrado(texto: str = "Una LTV es una limitación temporal de velocidad.") -> FragmentoEncontrado:
    fragmento = Fragmento(
        id="rcf:art_1#0", doc="rcf", titulo_doc="Reglamento de Circulación Ferroviaria", ruta="RCF > Artículo 1",
        seccion="art_1", ambito="circulacion", url_origen="https://www.boe.es/rcf", texto=texto,
    )
    return FragmentoEncontrado(fragmento=fragmento, puntuacion=0.9, puntuacion_fusion=0.03)


class BuscadorFalso:
    """Hace de `buscar(pregunta, k, filtros)`. `rechazar=True` simula que el RAG no encontró nada fiable."""

    def __init__(self, rechazar: bool = False) -> None:
        self.rechazar = rechazar
        self.llamadas: list[tuple[str, int, Filtros | None]] = []

    def __call__(self, pregunta: str, k: int, filtros: Filtros | None) -> ResultadoBusqueda:
        self.llamadas.append((pregunta, k, filtros))
        if self.rechazar:
            return ResultadoBusqueda(pregunta=pregunta, rechazada=True, motivo_rechazo="por debajo del umbral")
        return ResultadoBusqueda(pregunta=pregunta, fragmentos=[fragmento_encontrado()])

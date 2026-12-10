"""Tests del cliente tipado de la API (ccf/cliente_api.py).

Son tests de CONTRATO: el cliente habla con la API REAL (FastAPI en memoria, vía TestClient) y no con un
doble inventado. Así, si la API cambia un esquema, estos tests rompen aquí y no en la UI.
Los dos casos de red caída o 503 de /health usan `httpx.MockTransport`, que simula el servidor a mano.
"""

from datetime import UTC, date, datetime, timedelta
from typing import get_args

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool

from ccf.api.app import crear_app
from ccf.api.dependencias import ahora
from ccf.api.esquemas import Salud, TipoAlerta
from ccf.cliente_api import APINoDisponible, ClienteAPI, ErrorAPI, RespuestaInesperada
from ccf.detection.modelos import (
    Alerta,
    Evidencia,
    EvidenciaCorredor,
    EvidenciaFalloFuente,
    EvidenciaIncidencia,
    EvidenciaPerdidaSeguimiento,
    EvidenciaRetraso,
    EvidenciaSaltoPosicion,
    TrenRetrasado,
)
from ccf.processing.modelos import Estacion, EventoRetraso, ParadaRecorrido, Tren
from ccf.storage import tablas
from ccf.storage.conexion import crear_motor
from ccf.storage.repositorio import upsert

T0 = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
CLAVE = "clave-de-prueba"

# -------------------------------------------------------------------------------------
# Preparación: mismas fixtures que tests/unit/test_api.py (duplicadas a propósito, ~15 líneas,
# para no tocar ese archivo; si cambian allí, hay que cambiarlas aquí).
# -------------------------------------------------------------------------------------


@pytest.fixture
def motor():
    """Base en memoria compartida entre hilos (StaticPool + check_same_thread=False), como en test_api.py."""
    m = crear_motor("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    tablas.metadata.create_all(m)
    yield m
    m.dispose()


@pytest.fixture
def app(motor):
    aplicacion = crear_app(motor)
    aplicacion.dependency_overrides[ahora] = lambda: T0  # reloj fijo
    return aplicacion


@pytest.fixture
def cliente_api(app):
    # El TestClient es un httpx.Client: se pasa como `http=` y el ClienteAPI lo usa tal cual.
    with TestClient(app) as http:
        yield ClienteAPI(http=http)


def guardar(motor, tabla, modelos) -> None:
    with motor.begin() as con:
        upsert(con, tabla, modelos)


def tren(codigo: str, **cambios) -> Tren:
    datos = {
        "codigo_tren": codigo, "segmento": "ld", "fecha_salida": date(2026, 12, 3), "producto": "AVE",
        "origen_codigo": "60000", "lat": 40.4, "lon": -3.7, "posicion_estimada": False, "obsoleto": False,
        "retraso_min": 10, "retraso_registrado_min": 10,
        "ts_posicion": T0, "ts_fuente": T0, "ts_ingesta": T0, "fuente": "radar",
    }
    datos.update(cambios)
    return Tren(**datos)


def una_evidencia_de_cada_tipo() -> list:
    """Una evidencia por cada clase de la unión `Evidencia` (las seis)."""
    retrasados = [TrenRetrasado(tren_id="ld-1-2026-12-03", retraso_min=40)]
    return [
        EvidenciaRetraso(tren_id="ld-1-2026-12-03", retraso_min=35, ts=T0, aviso_min=30, grave_min=60),
        EvidenciaCorredor(
            segmento="cercanias", nucleo="Madrid", linea="C5", ts=T0, trenes_retrasados=retrasados,
            minimo_trenes=3, aviso_min=15,
        ),
        EvidenciaIncidencia(
            incidencia_id="AVISO 12/3", fuente_original="ADIF", titulo_incidencia="Obras", ts=T0,
            trenes_retrasados=retrasados, aviso_min=30, grave_min=60,
        ),
        EvidenciaPerdidaSeguimiento(tren_id="ld-2-2026-12-03", visto_por_ultima_vez=T0),
        EvidenciaFalloFuente(
            motivo="caida_nucleo", segmento="cercanias", nucleo="Madrid", ts=T0, trenes_caidos=["cercanias-3-2026-12-03"]
        ),
        EvidenciaSaltoPosicion(
            tren_id="ld-04086-2026-12-03", fuente="radar", ts_desde=T0, lat_desde=40.4, lon_desde=-3.7,
            ts_hasta=T0 + timedelta(seconds=17), lat_hasta=41.6, lon_hasta=-3.9,
        ),
    ]


# -------------------------------------------------------------------------------------
# Contra la API real
# -------------------------------------------------------------------------------------


def test_alertas_de_los_seis_tipos_ida_y_vuelta(cliente_api, motor):
    """D22: la evidencia sale con campos calculados; el cliente debe poder reconstruirla igualmente."""
    evidencias = una_evidencia_de_cada_tipo()
    # Si alguien añade un tipo a la unión, este test avisa de que falta su ejemplo.
    assert {type(e) for e in evidencias} == set(get_args(get_args(Evidencia)[0]))
    guardar(motor, tablas.alertas, [
        Alerta(evidencia=e, severidad="aviso", titulo="Prueba", primera_vez=T0, ultima_vez=T0) for e in evidencias
    ])

    pagina = cliente_api.alertas(estado="todas")

    assert pagina.total == 6
    assert {a.tipo for a in pagina.items} == set(get_args(TipoAlerta))
    salto = next(a for a in pagina.items if a.tipo == "salto_posicion")
    assert salto.evidencia.distancia_km > 0  # recalculado, no leído del JSON


def test_alertas_con_severidad_minima(cliente_api, motor):
    ev = una_evidencia_de_cada_tipo()[0]
    guardar(motor, tablas.alertas, [Alerta(evidencia=ev, severidad="info", titulo="x", primera_vez=T0, ultima_vez=T0)])
    assert cliente_api.alertas(severidad_min="aviso").items == []
    assert len(cliente_api.alertas(severidad_min="info").items) == 1


def test_trenes_con_filtros(cliente_api, motor):
    guardar(motor, tablas.trenes, [
        tren("1", retraso_min=5),
        tren("2", retraso_min=40),
        tren("3", segmento="cercanias", nucleo="10", retraso_min=40),
    ])
    assert len(cliente_api.trenes()) == 3
    assert [t.codigo_tren for t in cliente_api.trenes(segmento="ld", retraso_min=30)] == ["2"]
    assert [t.codigo_tren for t in cliente_api.trenes(nucleo="10")] == ["3"]


def test_tren_con_detalle(cliente_api, motor):
    guardar(motor, tablas.trenes, [tren("1")])
    detalle = cliente_api.tren("ld-1-2026-12-03")
    assert detalle is not None
    assert detalle.codigo_tren == "1"


def test_tren_inexistente_devuelve_none(cliente_api):
    assert cliente_api.tren("ld-0-2026-12-03") is None


def test_trenes_por_codigo_y_estacion(cliente_api, motor):
    guardar(motor, tablas.trenes, [tren("00622", proxima_estacion_codigo="04040"), tren("2")])
    assert [t.codigo_tren for t in cliente_api.trenes(codigo="622")] == ["00622"]
    assert [t.codigo_tren for t in cliente_api.trenes(estacion="04040")] == ["00622"]


def test_recorrido_y_pasados(cliente_api, motor):
    t = tren("00622", proxima_estacion_codigo="04040", retraso_min=5)
    guardar(motor, tablas.trenes, [t, tren("2", ultima_estacion_codigo="04040", proxima_estacion_codigo="05000")])
    guardar(motor, tablas.paradas_recorrido, [
        ParadaRecorrido(tren_id=t.id, orden=1, estacion_codigo="60000", estacion_nombre="Madrid", salida_prevista=T0),
        ParadaRecorrido(tren_id=t.id, orden=2, estacion_codigo="04040", estacion_nombre="Zaragoza", llegada_prevista=T0),
    ])
    recorrido = cliente_api.recorrido(t.id)
    assert recorrido is not None and [(p.estacion_codigo, p.pasada) for p in recorrido] == [("60000", True), ("04040", False)]
    assert recorrido[0].hora_aprox == T0 + timedelta(minutes=5)
    assert cliente_api.recorrido("ld-0-2026-12-03") is None  # 404: no circula
    pasados = cliente_api.pasados("60000")
    assert [(p.tren.codigo_tren, p.hora_paso) for p in pasados] == [("00622", T0 + timedelta(minutes=5))]
    assert [p.tren.codigo_tren for p in cliente_api.pasados("4040")] == ["2"]  # sin recorrido: su última estación


def test_cliente_eventos_tren_y_none_si_404(cliente_api, motor):
    # Id con espacio y ñ: quote(safe="") los codifica y "/eventos" detrás debe seguir resolviendo.
    t = tren("Ñ 1")
    ev = EventoRetraso(tren_id=t.id, codigo_tren=t.codigo_tren, segmento="ld", tipo="aparece", ts=T0, retraso_min=3)
    guardar(motor, tablas.eventos_retraso, [ev])
    eventos = cliente_api.eventos_tren(t.id)
    assert eventos is not None and [e.retraso_min for e in eventos] == [3]
    assert cliente_api.eventos_tren(t.id, desde=T0 + timedelta(minutes=1)) == []  # datetime con zona viaja bien
    assert cliente_api.eventos_tren("ld-0-2026-12-03") is None


def test_cliente_alertas_pasa_filtros_nuevos(cliente_api, motor):
    retraso, corredor = una_evidencia_de_cada_tipo()[:2]
    guardar(motor, tablas.alertas, [
        Alerta(evidencia=retraso, severidad="aviso", titulo="r", segmento="ld", primera_vez=T0, ultima_vez=T0),
        Alerta(evidencia=corredor, severidad="aviso", titulo="c", segmento="cercanias", nucleo="10",
               primera_vez=T0, ultima_vez=T0),
    ])
    assert [a.titulo for a in cliente_api.alertas(segmento="cercanias").items] == ["c"]
    assert [a.titulo for a in cliente_api.alertas(nucleo="10").items] == ["c"]
    assert [a.titulo for a in cliente_api.alertas(tipo="retraso").items] == ["r"]
    # Intervalo que no toca T0 → ninguna (desde/hasta, datetimes con zona, llegan bien a la API).
    despues = T0 + timedelta(hours=1)
    assert cliente_api.alertas(desde=despues, hasta=despues + timedelta(hours=1)).items == []
    assert len(cliente_api.alertas(desde=T0 - timedelta(hours=1), hasta=despues).items) == 2


def test_estaciones_por_nombre(cliente_api, motor):
    # D1 (Tarea 4 de la fase 7): la herramienta `estado_estacion` busca la estación por nombre con este método.
    guardar(motor, tablas.estaciones, [
        Estacion(codigo="37200", nombre="Ávila", lat=40.6, lon=-4.7, es_cercanias=False),
        Estacion(codigo="04040", nombre="Madrid-Chamartín", lat=40.5, lon=-3.7, ciudad="Madrid", es_cercanias=True),
    ])
    assert [e.codigo for e in cliente_api.estaciones(q="avila")] == ["37200"]
    assert [e.codigo for e in cliente_api.estaciones(cercanias=True)] == ["04040"]


def test_incidencias_vacias(cliente_api):
    assert cliente_api.incidencias(segmento="ld", estado="todas") == []


def test_salud_sin_datos(cliente_api):
    assert cliente_api.salud().estado == "sin_datos"


def test_umbrales_por_segmento(cliente_api):
    assert set(cliente_api.umbrales()) == {"ld", "cercanias"}


def test_guardar_umbrales_con_clave(cliente_api, monkeypatch):
    monkeypatch.setenv("CCF_API_KEY", CLAVE)
    nuevos = cliente_api.guardar_umbrales("ld", aviso_min=20, grave_min=45, clave=CLAVE)
    assert (nuevos.aviso_min, nuevos.grave_min) == (20, 45)
    assert cliente_api.umbrales()["ld"].grave_min == 45


@pytest.mark.parametrize(("clave_servidor", "clave", "codigo"), [(None, "x", 503), ("buena", "mala", 401)])
def test_guardar_umbrales_errores(cliente_api, monkeypatch, clave_servidor, clave, codigo):
    if clave_servidor is None:
        monkeypatch.delenv("CCF_API_KEY", raising=False)
    else:
        monkeypatch.setenv("CCF_API_KEY", clave_servidor)
    with pytest.raises(ErrorAPI) as error:
        cliente_api.guardar_umbrales("ld", aviso_min=20, grave_min=45, clave=clave)
    assert error.value.codigo == codigo
    assert error.value.detalle  # el `detail` de FastAPI
    assert clave not in str(error.value)  # D20: la clave nunca aparece en los mensajes de error


# -------------------------------------------------------------------------------------
# Servidor simulado con httpx.MockTransport
# -------------------------------------------------------------------------------------


def test_api_caida_lanza_api_no_disponible():
    def handler(peticion: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("conexión rechazada", request=peticion)

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://api.test")
    with pytest.raises(APINoDisponible) as error:
        ClienteAPI("http://api.test", http=http).trenes()
    assert error.value.url == "http://api.test"


def test_salud_503_devuelve_estado_error():
    def handler(peticion: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json=Salud(estado="error").model_dump(mode="json"))

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://api.test")
    assert ClienteAPI(http=http).salud().estado == "error"


def test_parametros_none_no_se_envian_y_hay_user_agent():
    vistas: list[httpx.Request] = []

    def handler(peticion: httpx.Request) -> httpx.Response:
        vistas.append(peticion)
        return httpx.Response(200, json=[])

    ClienteAPI("http://api.test", http=httpx.Client(transport=httpx.MockTransport(handler), base_url="http://api.test")).trenes(nucleo="10")
    assert dict(vistas[0].url.params) == {"nucleo": "10"}

    assert vistas[0].headers["User-Agent"] == "ccf-ui"


def test_tren_id_se_escapa_en_la_ruta():
    vistas: list[httpx.Request] = []

    def handler(peticion: httpx.Request) -> httpx.Response:
        vistas.append(peticion)
        return httpx.Response(404, json={"detail": "no"})

    ClienteAPI("http://api.test", http=httpx.Client(transport=httpx.MockTransport(handler), base_url="http://api.test")).tren("a b/c")
    assert vistas[0].url.raw_path == b"/trenes/a%20b%2Fc"


# --- Respuestas 2xx inesperadas (revisión final, I2) --------------------------------------------------------


def _cliente_que_responde(**respuesta) -> ClienteAPI:
    http = httpx.Client(transport=httpx.MockTransport(lambda peticion: httpx.Response(200, **respuesta)), base_url="http://api.test")
    return ClienteAPI("http://api.test", http=http)


def test_cuerpo_no_json_es_respuesta_inesperada():
    with pytest.raises(RespuestaInesperada) as error:
        _cliente_que_responde(text="<html>proxy</html>").trenes()
    assert error.value.codigo == 200
    assert "<html>" not in str(error.value)  # el detalle no copia el cuerpo recibido


def test_esquema_que_no_cuadra_es_respuesta_inesperada():
    with pytest.raises(RespuestaInesperada):
        _cliente_que_responde(json=[{"id": "x"}]).trenes()
    with pytest.raises(RespuestaInesperada):
        _cliente_que_responde(json={"estado": 3}).salud()


def test_tipo_de_evidencia_desconocido_es_respuesta_inesperada():
    cuerpo = {"total": 1, "limit": 500, "offset": 0, "items": [{"evidencia": {"tipo": "imagen_separada"}}]}
    with pytest.raises(RespuestaInesperada):
        _cliente_que_responde(json=cuerpo).alertas()


def test_respuesta_inesperada_es_un_error_api():
    assert issubclass(RespuestaInesperada, ErrorAPI)


def test_tiempo_agotado_es_api_no_disponible():
    def handler(peticion: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("tiempo agotado", request=peticion)

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://api.test")
    with pytest.raises(APINoDisponible):
        ClienteAPI("http://api.test", http=http).trenes()


# --- Agente: consultar y conversacion (fase 7, Tarea 9) -------------------------------------------------------


def test_consultar_y_conversacion_contra_la_api(monkeypatch):
    """Contrato: el cliente habla con la API real en memoria, con un agente cuyo LLM sigue un guion."""
    pytest.importorskip("langgraph")  # el agente necesita el extra `agentes`
    monkeypatch.setenv("LLM_PROVIDER", "falso")
    from agentes_falsos import api_con_agente
    from test_api_consulta import MIXTA, PREGUNTA

    with api_con_agente(MIXTA) as (http, _):
        cliente = ClienteAPI(http=http)
        salida = cliente.consultar(PREGUNTA, "conv-1")
        guardada = cliente.conversacion("conv-1")
        inexistente = cliente.conversacion("no-existe")
    assert salida.conversacion_id == "conv-1" and [c.marca for c in salida.citas] == ["F1"]
    assert [t.pregunta for t in guardada.turnos] == [PREGUNTA]
    assert guardada.turnos[0].respuesta.respuesta == salida.respuesta
    assert inexistente is None  # 404: la conversación no existe o se borró


def test_consultar_espera_190_s_y_el_resto_no():
    # El agente puede tardar hasta 180 s (A11): con el timeout general de 5 s, la UI cortaría antes de que llegue
    # la respuesta. Por eso SOLO /consulta lleva un timeout propio, algo mayor que esos 180 s.
    vistos = {}

    def handler(peticion: httpx.Request) -> httpx.Response:
        vistos[peticion.url.path] = peticion.extensions["timeout"]["read"]
        return httpx.Response(503, json={"detail": "sin agente"})

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://api.test", timeout=5)
    cliente = ClienteAPI("http://api.test", http=http)
    with pytest.raises(ErrorAPI) as error:  # un 503 de /consulta es un ErrorAPI normal
        cliente.consultar("hola")
    assert error.value.codigo == 503
    with pytest.raises(ErrorAPI):
        cliente.conversacion("c1")
    assert vistos == {"/consulta": 190, "/conversaciones/c1": 5}

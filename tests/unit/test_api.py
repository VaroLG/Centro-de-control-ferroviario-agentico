"""Tests de la API (ccf/api): cada endpoint con una base SQLite en memoria y el TestClient de FastAPI.

TestClient simula peticiones HTTP sin levantar un servidor: `cliente.get("/trenes")` pasa por todo el
camino real (validación de parámetros, dependencias, ruta, esquema de salida) y devuelve la respuesta.
"""

from datetime import UTC, date, datetime, timedelta
from typing import get_args

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool

from ccf.api.app import crear_app
from ccf.api.dependencias import ahora
from ccf.api.esquemas import TipoAlerta
from ccf.detection.modelos import Alerta, Evidencia, EvidenciaRetraso, EvidenciaSaltoPosicion
from ccf.processing.modelos import Estacion, EstadoFuente, EventoRetraso, Incidencia, ObservacionFuente, Tren
from ccf.storage import tablas
from ccf.storage.conexion import crear_motor
from ccf.storage.repositorio import upsert

T0 = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
CLAVE = "clave-de-prueba"


# -------------------------------------------------------------------------------------
# Preparación
# -------------------------------------------------------------------------------------


@pytest.fixture
def motor():
    """Base en memoria COMPARTIDA entre hilos.

    FastAPI ejecuta las rutas `def` en un hilo aparte. Con "sqlite://" normal, cada hilo tendría su
    propia base en memoria (vacía). StaticPool = una única conexión para todos, y check_same_thread=False
    le dice a sqlite3 que no proteste porque la use otro hilo (en los tests no hay peticiones simultáneas).
    """
    m = crear_motor("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    tablas.metadata.create_all(m)
    yield m
    m.dispose()


@pytest.fixture
def app(motor):
    aplicacion = crear_app(motor)
    # Reloj fijo: /health y PUT /umbrales usan `ahora`; así los resultados no dependen de la hora real.
    aplicacion.dependency_overrides[ahora] = lambda: T0
    return aplicacion


@pytest.fixture
def cliente(app):
    # `with`: ejecuta el lifespan de la app (arranque y parada), como haría el servidor de verdad.
    with TestClient(app) as c:
        yield c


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


def alerta_retraso(tren_id: str, inicio: datetime, **cambios) -> Alerta:
    ev = EvidenciaRetraso(tren_id=tren_id, retraso_min=35, ts=inicio, aviso_min=30, grave_min=60)
    datos = {
        "evidencia": ev, "severidad": "aviso", "titulo": "Retraso", "segmento": "ld", "trenes": [tren_id],
        "primera_vez": inicio, "ultima_vez": inicio,
    }
    datos.update(cambios)
    return Alerta(**datos)


# -------------------------------------------------------------------------------------
# Documentación y esquemas
# -------------------------------------------------------------------------------------


def test_documentacion_openapi_disponible(cliente):
    assert cliente.get("/docs").status_code == 200
    rutas = cliente.get("/openapi.json").json()["paths"]
    for ruta in ("/trenes", "/trenes/{tren_id}", "/estaciones", "/incidencias", "/alertas",
                 "/alertas/{alerta_id}", "/umbrales", "/umbrales/{segmento}", "/health"):
        assert ruta in rutas


def test_tipo_alerta_coincide_con_las_evidencias():
    """Si se añade un tipo de evidencia en detection/modelos.py, hay que añadirlo también a TipoAlerta."""
    variantes = get_args(get_args(Evidencia)[0])  # Annotated[Union[...], ...] -> las clases de la unión
    tipos_evidencia = {v.model_fields["tipo"].default for v in variantes}
    assert tipos_evidencia == set(get_args(TipoAlerta))


# -------------------------------------------------------------------------------------
# /health
# -------------------------------------------------------------------------------------


def test_health_sin_datos(cliente):
    respuesta = cliente.get("/health")
    assert respuesta.status_code == 200
    assert respuesta.json()["estado"] == "sin_datos"


@pytest.mark.parametrize(
    ("hace", "estado"), [(timedelta(seconds=30), "ok"), (timedelta(minutes=5), "datos_antiguos")]
)
def test_health_segun_la_antiguedad_de_los_datos(cliente, motor, hace, estado):
    guardar(motor, tablas.estado_fuentes, [EstadoFuente(fuente="radar", endpoint="/fleet", ultimo_ok=T0 - hace)])
    cuerpo = cliente.get("/health").json()
    assert cuerpo["estado"] == estado
    assert cuerpo["antiguedad_s"] == hace.total_seconds()


def test_health_503_si_la_base_falla():
    motor_vacio = crear_motor("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with TestClient(crear_app(motor_vacio)) as c:  # base sin tablas: la consulta falla
        respuesta = c.get("/health")
    assert respuesta.status_code == 503
    assert respuesta.json()["estado"] == "error"


# -------------------------------------------------------------------------------------
# /trenes
# -------------------------------------------------------------------------------------


def test_trenes_con_filtros(cliente, motor):
    guardar(motor, tablas.trenes, [tren("1", retraso_min=40), tren("2"), tren("3", segmento="cercanias")])
    assert len(cliente.get("/trenes").json()) == 3
    assert [t["codigo_tren"] for t in cliente.get("/trenes", params={"segmento": "ld"}).json()] == ["1", "2"]
    assert [t["codigo_tren"] for t in cliente.get("/trenes", params={"retraso_min": 30}).json()] == ["1"]


def test_trenes_segmento_invalido_da_422(cliente):
    assert cliente.get("/trenes", params={"segmento": "ave"}).status_code == 422


def test_detalle_de_tren_con_observaciones_y_sin_campos_internos(cliente, motor):
    t = tren("1")
    guardar(motor, tablas.trenes, [t])
    guardar(motor, tablas.observaciones_fuente, [
        ObservacionFuente(tren_id=t.id, fuente="radar", retraso_min=10, ts_fuente=T0, ts_ingesta=T0)
    ])
    cuerpo = cliente.get(f"/trenes/{t.id}").json()
    assert cuerpo["id"] == t.id
    assert [o["fuente"] for o in cuerpo["observaciones"]] == ["radar"]
    assert "retraso_registrado_min" not in cuerpo  # contabilidad interna: no se publica


def test_detalle_de_tren_inexistente_da_404(cliente):
    assert cliente.get("/trenes/ld-0-2026-12-03").status_code == 404


def test_trenes_filtro_codigo_y_estacion(cliente, motor):
    guardar(motor, tablas.trenes, [tren("00622", proxima_estacion_codigo="04040"), tren("2")])
    assert [t["codigo_tren"] for t in cliente.get("/trenes", params={"codigo": "622"}).json()] == ["00622"]
    # La estación pasa por el mismo normalizador que el dominio: "4040" → "04040".
    assert [t["codigo_tren"] for t in cliente.get("/trenes", params={"estacion": "4040"}).json()] == ["00622"]
    assert cliente.get("/trenes", params={"estacion": "Atocha"}).status_code == 422


def evento(t: Tren, tipo: str, minutos: int, **cambios) -> EventoRetraso:
    datos = {"tren_id": t.id, "codigo_tren": t.codigo_tren, "segmento": t.segmento, "tipo": tipo,
             "ts": T0 + timedelta(minutes=minutos)}
    datos.update(cambios)
    return EventoRetraso(**datos)


def test_eventos_de_un_tren_ordenados_y_desde(cliente, motor):
    t = tren("1")
    guardar(motor, tablas.eventos_retraso, [
        evento(t, "cambio_retraso", 10, retraso_anterior_min=0, retraso_min=7),
        evento(t, "aparece", 0, retraso_min=0),
    ])
    cuerpo = cliente.get(f"/trenes/{t.id}/eventos").json()
    assert [e["tipo"] for e in cuerpo] == ["aparece", "cambio_retraso"]
    assert "id" not in cuerpo[0]  # autoincremental de la base: no se publica
    desde = (T0 + timedelta(minutes=5)).isoformat()
    assert [e["retraso_min"] for e in cliente.get(f"/trenes/{t.id}/eventos", params={"desde": desde}).json()] == [7]
    # Con eventos pero ninguno desde esa hora: lista vacía, no 404 (el tren existe).
    tarde = (T0 + timedelta(hours=1)).isoformat()
    assert cliente.get(f"/trenes/{t.id}/eventos", params={"desde": tarde}).json() == []
    # Hora sin zona: ambigua → 422, como en /alertas.
    assert cliente.get(f"/trenes/{t.id}/eventos", params={"desde": "2026-12-03T12:00:00"}).status_code == 422


def test_eventos_tren_en_circulacion_sin_eventos_es_lista_vacia(cliente, motor):
    t = tren("1")
    guardar(motor, tablas.trenes, [t])
    assert cliente.get(f"/trenes/{t.id}/eventos").json() == []


def test_eventos_tren_inexistente_404(cliente):
    assert cliente.get("/trenes/ld-0-2026-12-03/eventos").status_code == 404


# -------------------------------------------------------------------------------------
# /estaciones e /incidencias
# -------------------------------------------------------------------------------------


def test_estaciones_busqueda(cliente, motor):
    guardar(motor, tablas.estaciones, [
        Estacion(codigo="37200", nombre="Ávila", lat=40.6, lon=-4.7, es_cercanias=False),
        Estacion(codigo="04040", nombre="Madrid-Puerta de Atocha", lat=40.4, lon=-3.7, es_cercanias=True),
    ])
    assert [e["codigo"] for e in cliente.get("/estaciones", params={"q": "avila"}).json()] == ["37200"]
    assert [e["codigo"] for e in cliente.get("/estaciones", params={"cercanias": True}).json()] == ["04040"]


def test_estaciones_alias_complejo_y_orden_por_importancia(cliente, motor):
    # Revisión anticipada del 2026-12-11 (E2-E5): "Gerona" y "Puerta de Atocha" no existían, "Atocha" eran dos
    # estaciones sin más y en "Madrid" las principales quedaban fuera de las 10 primeras (orden alfabético).
    def estacion(codigo, nombre, nivel):
        return Estacion(codigo=codigo, nombre=nombre, lat=40.4, lon=-3.7, es_cercanias=True, nivel_servicio=nivel)

    guardar(motor, tablas.estaciones, [
        estacion("79300", "Girona", 1), estacion("60000", "Madrid Pta.Atocha - Almudena Grandes", 1),
        estacion("18000", "Madrid - Atocha Cercanías", 1), estacion("70002", "Asamblea de Madrid-Entrevías", 3),
        estacion("70100", "Alcobendas Madrid Norte", None),
    ])

    def buscar(q):
        return cliente.get("/estaciones", params={"q": q}).json()

    assert [e["nombre"] for e in buscar("Gerona")] == ["Girona"]  # alias
    assert [e["codigo"] for e in buscar("PUERTA DE ATOCHA")] == ["60000"]  # alias, sin mayúsculas ni tildes
    atocha = buscar("Atocha")
    assert {e["codigo"] for e in atocha} == {"60000", "18000"} and {e["complejo"] for e in atocha} == {"Atocha"}
    assert buscar("Gerona")[0]["complejo"] is None  # un alias de una sola estación no es un complejo
    # Por nivel de servicio (1 = principal; sin nivel, al final) y luego por nombre.
    assert [e["codigo"] for e in buscar("Madrid")] == ["18000", "60000", "70002", "70100"]


def test_incidencias_activas_por_defecto(cliente, motor):
    base = {"fuente_original": "ADIF", "titulo": "t", "texto": "x", "nivel": "afecta", "segmento": "ld",
            "primera_vez_vista": T0, "ts_fuente": T0, "ts_ingesta": T0}
    guardar(motor, tablas.incidencias, [Incidencia(id="A", activa=True, **base),
                                        Incidencia(id="B", activa=False, **base)])
    assert [i["id"] for i in cliente.get("/incidencias").json()] == ["A"]
    assert len(cliente.get("/incidencias", params={"estado": "todas"}).json()) == 2


# -------------------------------------------------------------------------------------
# /alertas
# -------------------------------------------------------------------------------------


def test_alertas_paginadas_en_un_sobre(cliente, motor):
    guardar(motor, tablas.alertas, [alerta_retraso(f"ld-{i}-2026-12-03", T0 + timedelta(minutes=i)) for i in range(3)])
    cuerpo = cliente.get("/alertas", params={"limit": 2}).json()
    assert (cuerpo["total"], cuerpo["limit"], cuerpo["offset"]) == (3, 2, 0)
    assert [a["clave"] for a in cuerpo["items"]] == ["ld-2-2026-12-03", "ld-1-2026-12-03"]


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 501},  # por encima del máximo
        {"offset": -1},
        {"desde": "2026-12-03T12:00:00"},  # hora sin zona: ambigua
        {"desde": "2026-12-03T13:00:00Z", "hasta": "2026-12-03T12:00:00Z"},  # al revés
        {"tipo": "inventado"},
    ],
)
def test_alertas_parametros_invalidos_dan_422(cliente, params):
    assert cliente.get("/alertas", params=params).status_code == 422


def test_detalle_de_alerta_con_evidencia_completa(cliente, motor):
    """La evidencia sale con sus campos CALCULADOS, que la tabla no guarda (decisión 1-B)."""
    ev = EvidenciaSaltoPosicion(
        tren_id="ld-04086-2026-12-03", fuente="radar", ts_desde=T0, lat_desde=40.4, lon_desde=-3.7,
        ts_hasta=T0 + timedelta(seconds=17), lat_hasta=41.6, lon_hasta=-3.9,
    )
    a = Alerta(evidencia=ev, severidad="info", titulo="Salto", segmento="ld", trenes=[ev.tren_id],
               primera_vez=T0, ultima_vez=T0)
    guardar(motor, tablas.alertas, [a])
    cuerpo = cliente.get(f"/alertas/{a.id}").json()
    assert cuerpo["tipo"] == "salto_posicion"
    assert 130 < cuerpo["evidencia"]["distancia_km"] < 140
    assert cuerpo["evidencia"]["velocidad_aparente_kmh"] > 420


def test_detalle_de_alerta_con_caracteres_raros_en_el_id(cliente, motor):
    """La clave de una incidencia viene de Trenalia: el id puede llevar espacios o "/"."""
    from ccf.detection.modelos import EvidenciaIncidencia, TrenRetrasado

    ev = EvidenciaIncidencia(
        incidencia_id="AVISO 12/3", fuente_original="ADIF", titulo_incidencia="Obras", ts=T0,
        trenes_retrasados=[TrenRetrasado(tren_id="ld-1-2026-12-03", retraso_min=40)], aviso_min=30, grave_min=60,
    )
    a = Alerta(evidencia=ev, severidad="aviso", titulo="Incidencia", primera_vez=T0, ultima_vez=T0)
    guardar(motor, tablas.alertas, [a])
    respuesta = cliente.get(f"/alertas/{a.id}")
    assert respuesta.status_code == 200
    assert respuesta.json()["clave"] == "AVISO 12/3"


def test_detalle_de_alerta_inexistente_da_404(cliente):
    assert cliente.get("/alertas/no-existe").status_code == 404


# -------------------------------------------------------------------------------------
# /umbrales
# -------------------------------------------------------------------------------------


def test_umbrales_por_defecto(cliente):
    cuerpo = cliente.get("/umbrales").json()
    assert [(u["segmento"], u["aviso_min"], u["grave_min"], u["por_defecto"]) for u in cuerpo] == [
        ("cercanias", 15, 30, True),
        ("ld", 30, 60, True),
    ]


def test_cambiar_umbrales_con_clave(cliente, monkeypatch):
    monkeypatch.setenv("CCF_API_KEY", CLAVE)
    respuesta = cliente.put("/umbrales/ld", json={"aviso_min": 20, "grave_min": 45}, headers={"X-API-Key": CLAVE})
    assert respuesta.status_code == 200
    assert respuesta.json()["por_defecto"] is False
    ld = next(u for u in cliente.get("/umbrales").json() if u["segmento"] == "ld")
    assert (ld["aviso_min"], ld["grave_min"]) == (20, 45)
    assert datetime.fromisoformat(ld["actualizado"]) == T0  # lo pone el servidor, con su reloj


@pytest.mark.parametrize(("cabeceras", "codigo"), [({}, 401), ({"X-API-Key": "otra"}, 401)])
def test_cambiar_umbrales_sin_clave_valida_da_401(cliente, monkeypatch, cabeceras, codigo):
    monkeypatch.setenv("CCF_API_KEY", CLAVE)
    respuesta = cliente.put("/umbrales/ld", json={"aviso_min": 20, "grave_min": 45}, headers=cabeceras)
    assert respuesta.status_code == codigo
    assert cliente.get("/umbrales").json()[1]["por_defecto"] is True  # no se ha guardado nada


def test_sin_clave_configurada_la_escritura_esta_deshabilitada(cliente, monkeypatch):
    monkeypatch.delenv("CCF_API_KEY", raising=False)
    respuesta = cliente.put("/umbrales/ld", json={"aviso_min": 20, "grave_min": 45}, headers={"X-API-Key": "x"})
    assert respuesta.status_code == 503


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"aviso_min": 30, "grave_min": 30},  # grave debe ser MAYOR que aviso
        {"aviso_min": 0, "grave_min": 30},
        {"aviso_min": 30, "grave_min": 2000},  # más de 24 h
        {"aviso_min": 30, "grave_min": 60, "avisomin": 5},  # campo desconocido
    ],
)
def test_cambiar_umbrales_invalidos_da_422(cliente, monkeypatch, cuerpo):
    monkeypatch.setenv("CCF_API_KEY", CLAVE)
    assert cliente.put("/umbrales/ld", json=cuerpo, headers={"X-API-Key": CLAVE}).status_code == 422


def test_cambiar_umbrales_de_segmento_inexistente_da_422(cliente, monkeypatch):
    monkeypatch.setenv("CCF_API_KEY", CLAVE)
    respuesta = cliente.put("/umbrales/ave", json={"aviso_min": 20, "grave_min": 45}, headers={"X-API-Key": CLAVE})
    assert respuesta.status_code == 422

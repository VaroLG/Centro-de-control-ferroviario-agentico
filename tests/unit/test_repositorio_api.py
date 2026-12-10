"""Tests de las consultas de solo lectura que usa la API (storage/repositorio.py, fase 4)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from ccf.detection.modelos import Alerta, EvidenciaRetraso
from ccf.processing.modelos import (
    Estacion,
    EstadoFuente,
    EventoRetraso,
    Incidencia,
    ObservacionFuente,
    ParadaRecorrido,
    Tren,
)
from ccf.storage import tablas
from ccf.storage.repositorio import (
    buscar_alertas,
    buscar_trenes,
    leer_alerta,
    leer_estaciones,
    leer_eventos,
    leer_incidencias,
    leer_observaciones,
    leer_recorrido,
    leer_tren,
    severidades_desde,
    trenes_que_pasaron_por,
    ultima_actualizacion,
    upsert,
)

T0 = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


# -------------------------------------------------------------------------------------
# Constructores de datos de prueba: valores mínimos válidos + lo que cambie cada test
# -------------------------------------------------------------------------------------


def tren(codigo: str, **cambios) -> Tren:
    datos = {
        "codigo_tren": codigo, "segmento": "ld", "fecha_salida": date(2026, 12, 3), "producto": "AVE",
        "origen_codigo": "60000", "lat": 40.4, "lon": -3.7, "posicion_estimada": False, "obsoleto": False,
        "ts_posicion": T0, "ts_fuente": T0, "ts_ingesta": T0, "fuente": "radar",
    }
    datos.update(cambios)
    return Tren(**datos)


def estacion(codigo: str, nombre: str, **cambios) -> Estacion:
    datos = {"codigo": codigo, "nombre": nombre, "lat": 40.0, "lon": -3.0, "es_cercanias": False}
    datos.update(cambios)
    return Estacion(**datos)


def incidencia(id_: str, **cambios) -> Incidencia:
    datos = {
        "id": id_, "fuente_original": "ADIF", "titulo": "t", "texto": "x", "nivel": "afecta",
        "segmento": "ld", "primera_vez_vista": T0, "activa": True, "ts_fuente": T0, "ts_ingesta": T0,
    }
    datos.update(cambios)
    return Incidencia(**datos)


def alerta(tren_id: str, inicio: datetime, fin: datetime | None = None, *, severidad="aviso", **cambios) -> Alerta:
    """Alerta de retraso de `tren_id`, activa desde `inicio`; si se da `fin`, cerrada en `fin`."""
    ev = EvidenciaRetraso(tren_id=tren_id, retraso_min=35, ts=inicio, aviso_min=30, grave_min=60)
    datos = {
        "evidencia": ev, "severidad": severidad, "titulo": "Retraso", "segmento": "ld", "trenes": [tren_id],
        "primera_vez": inicio, "ultima_vez": fin or inicio, "cerrada_en": fin,
    }
    datos.update(cambios)
    return Alerta(**datos)


@pytest.fixture
def motor(motor_memoria):
    tablas.metadata.create_all(motor_memoria)
    return motor_memoria


# -------------------------------------------------------------------------------------
# Trenes
# -------------------------------------------------------------------------------------


def test_buscar_trenes_filtra_por_segmento_nucleo_y_retraso(motor):
    trenes = [
        tren("1", retraso_min=40),
        tren("2", retraso_min=5),
        tren("3", retraso_min=None),  # sin dato: nunca cumple "≥ X"
        tren("4", segmento="cercanias", nucleo="10", retraso_min=20),
    ]
    with motor.begin() as con:
        upsert(con, tablas.trenes, trenes)
        # Orden por id = "{segmento}-{código}-{fecha}": "cercanias-4-..." va antes que "ld-1-...".
        assert [t.codigo_tren for t in buscar_trenes(con)] == ["4", "1", "2", "3"]
        assert [t.codigo_tren for t in buscar_trenes(con, segmento="ld")] == ["1", "2", "3"]
        assert [t.codigo_tren for t in buscar_trenes(con, retraso_min=15)] == ["4", "1"]
        assert [t.codigo_tren for t in buscar_trenes(con, nucleo="10")] == ["4"]


def test_leer_tren_y_sus_observaciones(motor):
    t = tren("1")
    obs = [
        ObservacionFuente(tren_id=t.id, fuente="trenalia", retraso_min=6, ts_fuente=T0, ts_ingesta=T0),
        ObservacionFuente(tren_id=t.id, fuente="radar", retraso_min=5, ts_fuente=T0, ts_ingesta=T0),
    ]
    with motor.begin() as con:
        upsert(con, tablas.trenes, [t])
        upsert(con, tablas.observaciones_fuente, obs)
        assert leer_tren(con, t.id) == t
        assert leer_tren(con, "ld-no-existe-2026-12-03") is None
        assert [o.fuente for o in leer_observaciones(con, t.id)] == ["radar", "trenalia"]


def test_filtro_codigo_devuelve_todas_sus_fechas(motor):
    # Mismo código, dos días (p. ej. el de anoche aún en marcha y el de hoy): el agente decide cuál quiere.
    hoy, ayer = date(2026, 12, 3), date(2026, 12, 2)
    with motor.begin() as con:
        upsert(con, tablas.trenes, [tren("00622", fecha_salida=hoy), tren("00622", fecha_salida=ayer), tren("1")])
        assert [t.fecha_salida for t in buscar_trenes(con, codigo="00622")] == [ayer, hoy]
        # Sin ceros a la izquierda (como lo diría una persona) encuentra lo mismo: "622" → "00622".
        assert len(buscar_trenes(con, codigo="622")) == 2
        assert buscar_trenes(con, codigo="999") == []


def test_filtro_estacion_es_la_proxima(motor):
    with motor.begin() as con:
        upsert(con, tablas.trenes, [
            tren("1", proxima_estacion_codigo="04040"),
            tren("2", ultima_estacion_codigo="04040"),  # ya pasó por ella: no cuenta
        ])
        assert [t.codigo_tren for t in buscar_trenes(con, estacion="04040")] == ["1"]


def test_candidatos_a_haber_pasado_por_una_estacion(motor):
    # Candidatos (processing/recorrido.paso_por decide): con recorrido, si la estación está en él; sin recorrido,
    # si es su última estación. El orden de las paradas se conserva.
    con_parada, sin_ella, sin_recorrido = tren("1"), tren("2", ultima_estacion_codigo="04040"), tren("3", ultima_estacion_codigo="04040")
    paradas = [
        ParadaRecorrido(tren_id=con_parada.id, orden=o, estacion_codigo=c, estacion_nombre=c) for o, c in [(2, "04040"), (1, "60000")]
    ] + [ParadaRecorrido(tren_id=sin_ella.id, orden=1, estacion_codigo="60000", estacion_nombre="60000")]
    with motor.begin() as con:
        upsert(con, tablas.trenes, [con_parada, sin_ella, sin_recorrido])
        upsert(con, tablas.paradas_recorrido, paradas)
        candidatos = trenes_que_pasaron_por(con, "04040")
    assert [(t.codigo_tren, [p.orden for p in r]) for t, r in candidatos] == [("1", [1, 2]), ("3", [])]
    with motor.connect() as con:
        assert [p.orden for p in leer_recorrido(con, con_parada.id)] == [1, 2]


def evento(t: Tren, tipo: str, minutos: int, **cambios) -> EventoRetraso:
    """Evento de `t` a T0 + `minutos`."""
    datos = {"tren_id": t.id, "codigo_tren": t.codigo_tren, "segmento": t.segmento, "tipo": tipo,
             "ts": T0 + timedelta(minutes=minutos)}
    datos.update(cambios)
    return EventoRetraso(**datos)


def test_eventos_de_un_tren_ordenados_y_desde(motor):
    t, otro = tren("1"), tren("2")
    eventos = [
        evento(t, "cambio_retraso", 10, retraso_anterior_min=0, retraso_min=7),  # insertado antes, pero va después
        evento(t, "aparece", 0, retraso_min=0),
        evento(otro, "aparece", 5),
    ]
    with motor.begin() as con:
        upsert(con, tablas.eventos_retraso, eventos)
        assert [e.tipo for e in leer_eventos(con, t.id)] == ["aparece", "cambio_retraso"]
        assert [e.tipo for e in leer_eventos(con, t.id, desde=T0 + timedelta(minutes=10))] == ["cambio_retraso"]
        assert leer_eventos(con, "ld-no-existe-2026-12-03") == []


# -------------------------------------------------------------------------------------
# Estaciones
# -------------------------------------------------------------------------------------


def test_leer_estaciones_busca_sin_tildes_ni_mayusculas(motor):
    catalogo = [
        estacion("37200", "Ávila"),
        estacion("04040", "Madrid-Puerta de Atocha", ciudad="Madrid", es_cercanias=True),
        estacion("71801", "Barcelona-Sants", ciudad="Barcelona", es_cercanias=True),
    ]
    with motor.begin() as con:
        upsert(con, tablas.estaciones, catalogo)
        assert [e.nombre for e in leer_estaciones(con)] == ["Barcelona-Sants", "Madrid-Puerta de Atocha", "Ávila"]
        assert [e.codigo for e in leer_estaciones(con, q="AVILA")] == ["37200"]
        assert [e.codigo for e in leer_estaciones(con, q="madrid")] == ["04040"]  # también por ciudad
        assert [e.codigo for e in leer_estaciones(con, cercanias=False)] == ["37200"]


def test_leer_estaciones_busca_por_palabras_sin_signos_ni_orden(motor):
    # El catálogo real escribe "Zaragoza - Delicias" (144 nombres con " - ") y la gente "Zaragoza-Delicias":
    # los signos cuentan como espacios y basta con que estén todas las palabras, en cualquier orden.
    catalogo = [
        estacion("04040", "Zaragoza - Delicias", ciudad="Zaragoza"),
        estacion("60000", "Madrid Pta.Atocha - Almudena Grandes", ciudad="Madrid"),
        estacion("18004", "Delicias"),  # otra "Delicias" (Madrid, Cercanías), sin ciudad
    ]
    with motor.begin() as con:
        upsert(con, tablas.estaciones, catalogo)
        for q in ("Zaragoza-Delicias", "zaragoza delicias", "Delicias, Zaragoza"):
            assert [e.codigo for e in leer_estaciones(con, q=q)] == ["04040"], q
        assert [e.codigo for e in leer_estaciones(con, q="atocha madrid")] == ["60000"]
        assert [e.codigo for e in leer_estaciones(con, q="pta.atocha")] == ["60000"]
        assert {e.codigo for e in leer_estaciones(con, q="delicias")} == {"04040", "18004"}  # ambigua: las dos


# -------------------------------------------------------------------------------------
# Incidencias
# -------------------------------------------------------------------------------------


def test_leer_incidencias_por_estado_y_segmento(motor):
    incs = [
        incidencia("A", primera_vez_vista=T0),
        incidencia("B", primera_vez_vista=T0 + timedelta(hours=1), segmento="cercanias", nucleo="10"),
        incidencia("C", activa=False),
    ]
    with motor.begin() as con:
        upsert(con, tablas.incidencias, incs)
        assert [i.id for i in leer_incidencias(con)] == ["B", "A"]  # activas, la más reciente primero
        assert [i.id for i in leer_incidencias(con, estado="cerradas")] == ["C"]
        assert len(leer_incidencias(con, estado="todas")) == 3
        assert [i.id for i in leer_incidencias(con, segmento="cercanias", nucleo="10")] == ["B"]


# -------------------------------------------------------------------------------------
# Alertas
# -------------------------------------------------------------------------------------


def test_severidades_desde():
    assert severidades_desde("info") == ["info", "aviso", "grave"]
    assert severidades_desde("aviso") == ["aviso", "grave"]
    assert severidades_desde("grave") == ["grave"]


def test_buscar_alertas_pagina_y_cuenta_el_total(motor):
    # 5 alertas activas que empiezan con 1 min de diferencia: la más reciente es la "ld-4".
    alertas = [alerta(f"ld-{i}-2026-12-03", T0 + timedelta(minutes=i)) for i in range(5)]
    with motor.begin() as con:
        upsert(con, tablas.alertas, alertas)
        total, pagina1 = buscar_alertas(con, limit=2)
        _, pagina3 = buscar_alertas(con, limit=2, offset=4)
    assert total == 5  # todas las que cumplen, no solo las de la página
    assert [a.clave for a in pagina1] == ["ld-4-2026-12-03", "ld-3-2026-12-03"]
    assert [a.clave for a in pagina3] == ["ld-0-2026-12-03"]


def test_buscar_alertas_por_estado_y_severidad(motor):
    alertas = [
        alerta("ld-1-2026-12-03", T0, severidad="info"),
        alerta("ld-2-2026-12-03", T0, severidad="grave"),
        alerta("ld-3-2026-12-03", T0, T0 + timedelta(minutes=5)),  # cerrada
    ]
    with motor.begin() as con:
        upsert(con, tablas.alertas, alertas)
        assert buscar_alertas(con)[0] == 2  # por defecto, solo activas
        assert [a.clave for a in buscar_alertas(con, estado="cerradas")[1]] == ["ld-3-2026-12-03"]
        assert buscar_alertas(con, estado="todas")[0] == 3
        assert [a.clave for a in buscar_alertas(con, severidad_min="aviso")[1]] == ["ld-2-2026-12-03"]
        assert buscar_alertas(con, tipo="corredor")[0] == 0


def test_buscar_alertas_por_intervalo_usa_solapamiento(motor):
    """Una alerta de 12:00 a 12:30 sale al pedir 12:20-13:00 aunque empezó antes del intervalo."""
    larga = alerta("ld-1-2026-12-03", T0, T0 + timedelta(minutes=30))
    vieja = alerta("ld-2-2026-12-03", T0 - timedelta(hours=3), T0 - timedelta(hours=2))
    with motor.begin() as con:
        upsert(con, tablas.alertas, [larga, vieja])
        _, encontradas = buscar_alertas(
            con, estado="todas", desde=T0 + timedelta(minutes=20), hasta=T0 + timedelta(hours=1)
        )
    assert [a.clave for a in encontradas] == ["ld-1-2026-12-03"]


def test_leer_alerta_por_id(motor):
    a = alerta("ld-1-2026-12-03", T0)
    with motor.begin() as con:
        upsert(con, tablas.alertas, [a])
        assert leer_alerta(con, a.id) == a
        assert leer_alerta(con, "no-existe") is None


# -------------------------------------------------------------------------------------
# Salud
# -------------------------------------------------------------------------------------


def test_ultima_actualizacion_es_el_ultimo_ok_de_cualquier_fuente(motor):
    with motor.begin() as con:
        assert ultima_actualizacion(con) is None  # base vacía: el sondeo nunca ha corrido
        upsert(con, tablas.estado_fuentes, [
            EstadoFuente(fuente="radar", endpoint="/fleet?type=ld", ultimo_ok=T0),
            EstadoFuente(fuente="trenalia", endpoint="/trains", ultimo_ok=T0 + timedelta(seconds=7)),
            EstadoFuente(fuente="renfe", endpoint="/tu", ultimo_error=T0 + timedelta(minutes=1)),
        ])
        assert ultima_actualizacion(con) == T0 + timedelta(seconds=7)

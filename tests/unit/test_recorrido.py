"""Tests de processing/recorrido.py: por qué paradas ha pasado ya un tren LD y a qué hora aproximada.

Reglas (decididas el 2026-12-10):
- Pasada = va ANTES de la próxima estación del tren en su recorrido. Sin próxima estación, terminó: todas pasadas.
- Hora aproximada = salida prevista (o llegada, si no hay salida: el destino) + retraso ACTUAL del tren.
- Sin recorrido (Cercanías, LD solo de Trenalia): solo se sabe la última estación, y sin hora.
"""

from datetime import UTC, date, datetime

from ccf.processing.modelos import ParadaRecorrido, Tren
from ccf.processing.recorrido import marcar_recorrido, paso_por


def h(hora: int, minuto: int) -> datetime:
    return datetime(2026, 12, 10, hora, minuto, tzinfo=UTC)


def tren(**cambios) -> Tren:
    datos = {
        "codigo_tren": "00605", "segmento": "ld", "fecha_salida": date(2026, 12, 10), "producto": "Alvia",
        "origen_codigo": "60000", "lat": 41.3, "lon": -1.6, "posicion_estimada": False, "obsoleto": False,
        "retraso_min": 7, "ts_posicion": h(12, 0), "ts_fuente": h(12, 0), "ts_ingesta": h(12, 0), "fuente": "radar",
    }
    return Tren(**{**datos, **cambios})


def parada(orden: int, codigo: str, llegada: datetime | None = None, salida: datetime | None = None) -> ParadaRecorrido:
    return ParadaRecorrido(
        tren_id="ld-00605-2026-12-10", orden=orden, estacion_codigo=codigo, estacion_nombre=f"Estación {codigo}",
        llegada_prevista=llegada, salida_prevista=salida,
    )


# El 00605 real (2026-12-10), recortado: Madrid → Guadalajara → Calatayud → Pamplona.
RECORRIDO = [
    parada(1, "60000", salida=h(9, 32)),  # origen: sin llegada
    parada(2, "04007", h(10, 3), h(10, 4)),
    parada(3, "70600", h(10, 57), h(10, 58)),
    parada(4, "80100", llegada=h(12, 59)),  # destino: sin salida
]


def test_pasadas_las_de_antes_de_la_proxima_con_prevista_mas_retraso():
    marcas = marcar_recorrido(tren(proxima_estacion_codigo="70600", retraso_min=7), RECORRIDO)
    assert [m.pasada for m in marcas] == [True, True, False, False]
    # La salida si la hay; si no (destino), la llegada. Siempre + el retraso actual (7 min).
    assert [m.hora_aprox for m in marcas] == [h(9, 39), h(10, 11), h(11, 5), h(13, 6)]


def test_en_el_anden_la_proxima_aun_no_esta_pasada():
    # Radar da última = próxima cuando el tren está en el andén (no_repetir, Agentes): aún no ha salido de ella.
    marcas = marcar_recorrido(tren(ultima_estacion_codigo="04007", proxima_estacion_codigo="04007"), RECORRIDO)
    assert [m.pasada for m in marcas] == [True, False, False, False]


def test_sin_proxima_estacion_termino_y_todas_estan_pasadas():
    assert all(m.pasada for m in marcar_recorrido(tren(proxima_estacion_codigo=None), RECORRIDO))


def test_proxima_fuera_del_recorrido_no_marca_ninguna():
    # No se sabe dónde está: mejor no afirmar nada que inventar un "ya pasó".
    assert not any(m.pasada for m in marcar_recorrido(tren(proxima_estacion_codigo="99999"), RECORRIDO))


def test_sin_retraso_conocido_hora_prevista_y_sin_horas_ninguna():
    sin_horas = [parada(1, "80100"), parada(2, "81202", salida=h(14, 0))]  # como el 00606
    marcas = marcar_recorrido(tren(proxima_estacion_codigo=None, retraso_min=None), sin_horas)
    assert [m.hora_aprox for m in marcas] == [None, h(14, 0)]


def test_paso_por_una_estacion_con_recorrido():
    t = tren(proxima_estacion_codigo="70600", retraso_min=7)
    assert paso_por(t, RECORRIDO, "04007") == (True, h(10, 11))
    assert paso_por(t, RECORRIDO, "80100") == (False, h(13, 6))  # aún no: la hora es la estimada de llegada
    assert paso_por(t, RECORRIDO, "11000") == (False, None)  # no está en su recorrido


def test_paso_por_sin_recorrido_usa_la_ultima_estacion_sin_hora():
    assert paso_por(tren(ultima_estacion_codigo="04007", proxima_estacion_codigo="70600"), [], "04007") == (True, None)
    # En el andén: última = próxima = la estación. Todavía no ha pasado.
    assert paso_por(tren(ultima_estacion_codigo="04007", proxima_estacion_codigo="04007"), [], "04007") == (False, None)
    assert paso_por(tren(ultima_estacion_codigo="60000"), [], "04007") == (False, None)

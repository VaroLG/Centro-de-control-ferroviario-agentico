"""Tests del modelo Alerta (detection/modelos.py): ids, unión discriminada y reglas entre campos."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import TypeAdapter, ValidationError

from ccf.detection.modelos import (
    UMBRALES_POR_DEFECTO,
    Alerta,
    Evidencia,
    EvidenciaPerdidaSeguimiento,
    EvidenciaRetraso,
    EvidenciaSaltoPosicion,
    UmbralesAlerta,
)

AHORA = datetime(2026, 12, 2, 11, 44, tzinfo=UTC)
TREN = "ld-04086-2026-12-02"


def salto(**cambios) -> dict:
    """Salto real del notebook 02 §7d (tren 04086): ~131,8 km en 17 s."""
    datos = {
        "tipo": "salto_posicion", "tren_id": TREN, "fuente": "radar",
        "ts_desde": AHORA, "lat_desde": 40.4, "lon_desde": -3.7,
        "ts_hasta": AHORA + timedelta(seconds=17), "lat_hasta": 41.6, "lon_hasta": -3.9,
    }
    datos.update(cambios)
    return datos


def perdida(**cambios) -> dict:
    datos = {
        "tipo": "perdida_seguimiento", "tren_id": "cercanias-71891-2026-12-02",
        "visto_por_ultima_vez": AHORA - timedelta(minutes=5), "en_marcha": True,
        "velocidad_kmh": 80, "simultaneos": 1,
    }
    datos.update(cambios)
    return datos


def alerta(evidencia: dict | None = None, **cambios) -> dict:
    datos = {
        "evidencia": evidencia or salto(), "severidad": "aviso", "titulo": "Posición imposible",
        "segmento": "ld", "trenes": [TREN], "primera_vez": AHORA, "ultima_vez": AHORA,
    }
    datos.update(cambios)
    return datos


# -------------------------------------------------------------------------------------
# Evidencias
# -------------------------------------------------------------------------------------


def test_salto_calcula_distancia_y_velocidad():
    ev = EvidenciaSaltoPosicion(**salto())
    assert 130 < ev.distancia_km < 140
    assert ev.velocidad_aparente_kmh > 420  # el umbral del notebook 02 §7d
    assert ev.model_dump()["velocidad_aparente_kmh"] == ev.velocidad_aparente_kmh  # va en el JSON


@pytest.mark.parametrize("segundos", [0, -10])
def test_salto_con_horas_al_reves_falla(segundos):
    with pytest.raises(ValidationError, match="posterior"):
        EvidenciaSaltoPosicion(**salto(ts_hasta=AHORA + timedelta(seconds=segundos)))


def test_discriminador_elige_la_clase_correcta():
    # Simula leer de la base: el JSON trae `tipo` y Pydantic decide qué clase construir.
    adaptador = TypeAdapter(Evidencia)
    assert isinstance(adaptador.validate_python(salto()), EvidenciaSaltoPosicion)
    assert isinstance(adaptador.validate_python(perdida()), EvidenciaPerdidaSeguimiento)


def test_tipo_desconocido_falla():
    with pytest.raises(ValidationError):
        TypeAdapter(Evidencia).validate_python({**salto(), "tipo": "salto"})


def test_campos_de_otra_evidencia_fallan():
    # extra="forbid": un campo de pérdida de seguimiento en un salto es un error, no se ignora.
    with pytest.raises(ValidationError):
        EvidenciaSaltoPosicion(**salto(simultaneos=1))


def test_simultaneos_minimo_uno():
    with pytest.raises(ValidationError):
        EvidenciaPerdidaSeguimiento(**perdida(simultaneos=0))


# -------------------------------------------------------------------------------------
# Alerta: campos calculados
# -------------------------------------------------------------------------------------


def test_id_tipo_y_clave_salen_de_la_evidencia():
    a = Alerta(**alerta())
    assert a.tipo == "salto_posicion"
    assert a.clave == TREN
    assert a.id == f"salto_posicion-{TREN}-20261202T114400Z"


def test_misma_clave_otro_inicio_es_otra_alerta():
    primera = Alerta(**alerta())
    vuelve = Alerta(**alerta(primera_vez=AHORA + timedelta(hours=1), ultima_vez=AHORA + timedelta(hours=1)))
    assert primera.clave == vuelve.clave
    assert primera.id != vuelve.id


def test_activa_depende_de_cerrada_en():
    assert Alerta(**alerta()).activa is True
    assert Alerta(**alerta(cerrada_en=AHORA + timedelta(minutes=10))).activa is False


@pytest.mark.parametrize("campo", ["id", "tipo", "clave", "activa"])
def test_calculados_no_se_pasan_a_mano(campo):
    with pytest.raises(ValidationError):
        Alerta(**alerta(**{campo: "x"}))


@pytest.mark.parametrize("evidencia", [salto(), perdida()])
def test_ida_y_vuelta_por_json(evidencia):
    # Lo que hará la tabla: guardar en JSON y reconstruir. Hay que guardar SIN los campos
    # calculados (también los de la evidencia anidada): con extra="forbid", volver a leerlos
    # fallaría. exclude_computed_fields existe desde Pydantic 2.12 (el lock fija 2.14).
    a = Alerta(**alerta(evidencia=evidencia))
    datos = a.model_dump(mode="json", exclude_computed_fields=True)
    assert "velocidad_aparente_kmh" not in datos["evidencia"]
    otra = Alerta.model_validate(datos)
    assert otra == a
    assert type(otra.evidencia) is type(a.evidencia)


# -------------------------------------------------------------------------------------
# Alerta: reglas entre campos
# -------------------------------------------------------------------------------------


def test_ultima_vez_anterior_a_primera_falla():
    with pytest.raises(ValidationError, match="ultima_vez"):
        Alerta(**alerta(ultima_vez=AHORA - timedelta(seconds=1)))


def test_cerrada_antes_de_ultima_vez_falla():
    with pytest.raises(ValidationError, match="cerrada_en"):
        Alerta(**alerta(ultima_vez=AHORA + timedelta(minutes=5), cerrada_en=AHORA + timedelta(minutes=1)))


def test_severidad_fuera_de_lista_falla():
    with pytest.raises(ValidationError):
        Alerta(**alerta(severidad="critica"))


def test_codigos_de_estacion_se_normalizan():
    assert Alerta(**alerta(estaciones=[4040])).estaciones == ["04040"]


# -------------------------------------------------------------------------------------
# Retraso y configuración de la detección
# -------------------------------------------------------------------------------------


def retraso(**cambios) -> dict:
    datos = {"tipo": "retraso", "tren_id": TREN, "retraso_min": 35, "ts": AHORA, "aviso_min": 30, "grave_min": 60}
    datos.update(cambios)
    return datos


def test_discriminador_reconoce_el_retraso():
    assert isinstance(TypeAdapter(Evidencia).validate_python(retraso()), EvidenciaRetraso)


def test_inusual_sin_referencia_falla():
    with pytest.raises(ValidationError, match="referencia"):
        EvidenciaRetraso(**retraso(inusual=True))


def test_referencia_a_medias_falla():
    with pytest.raises(ValidationError, match="juntos"):
        EvidenciaRetraso(**retraso(referencia_nivel="tren"))


def test_umbral_grave_debe_superar_al_de_aviso():
    with pytest.raises(ValidationError, match="grave_min"):
        UmbralesAlerta(segmento="ld", aviso_min=30, grave_min=30)


def test_umbrales_por_defecto_del_notebook():
    assert (UMBRALES_POR_DEFECTO["ld"].aviso_min, UMBRALES_POR_DEFECTO["ld"].grave_min) == (30, 60)
    assert (UMBRALES_POR_DEFECTO["cercanias"].aviso_min, UMBRALES_POR_DEFECTO["cercanias"].grave_min) == (15, 30)


# -------------------------------------------------------------------------------------
# Severidad máxima y volcado de la evidencia
# -------------------------------------------------------------------------------------


def test_severidad_max_por_defecto_es_la_actual():
    assert Alerta(**alerta(severidad="aviso")).severidad_max == "aviso"


def test_severidad_max_menor_que_actual_falla():
    with pytest.raises(ValidationError, match="severidad_max"):
        Alerta(**alerta(severidad="grave", severidad_max="aviso"))


def test_evidencia_se_vuelca_lista_para_json():
    datos = Alerta(**alerta()).model_dump()
    assert datos["evidencia"]["ts_desde"] == "2026-12-02T11:44:00Z"  # texto ISO, no datetime
    assert "distancia_km" not in datos["evidencia"]  # sin calculados: se recalculan al leer

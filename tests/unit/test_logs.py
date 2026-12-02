"""Tests de observability/logs.py: una línea JSON por evento, con los campos de `extra`."""

import json
import logging

import pytest

from ccf.observability.logs import configurar_logging


@pytest.fixture
def raiz_limpia():
    """Guarda y restaura el logger raíz: configurar_logging lo cambia para todo el proceso."""
    raiz = logging.getLogger()
    antes = (raiz.handlers[:], raiz.level)
    yield
    raiz.handlers[:], nivel = antes
    raiz.setLevel(nivel)


def test_json_con_campos_extra(raiz_limpia, capsys):
    configurar_logging("json", "INFO")
    logging.getLogger("ccf.prueba").warning("429 de %s", "radar", extra={"evento": "rate_limited", "espera_s": 30})
    linea = json.loads(capsys.readouterr().out)  # falla si no es exactamente un JSON válido
    assert linea["nivel"] == "WARNING" and linea["modulo"] == "ccf.prueba"
    assert linea["mensaje"] == "429 de radar"
    assert (linea["evento"], linea["espera_s"]) == ("rate_limited", 30)
    assert linea["ts"].endswith("+00:00")  # hora UTC con zona


def test_json_incluye_la_excepcion(raiz_limpia, capsys):
    configurar_logging("json", "INFO")
    try:
        raise ZeroDivisionError("prueba")
    except ZeroDivisionError:
        logging.getLogger("ccf.prueba").exception("vuelta fallida")
    assert "ZeroDivisionError" in json.loads(capsys.readouterr().out)["excepcion"]


def test_valores_no_serializables_no_rompen_el_log(raiz_limpia, capsys):
    configurar_logging("json", "INFO")
    logging.getLogger("ccf.prueba").info("x", extra={"conjunto": {1, 2}})
    assert json.loads(capsys.readouterr().out)["conjunto"] in ("{1, 2}", "{2, 1}")


def test_formato_texto_y_nivel(raiz_limpia, capsys):
    configurar_logging("texto", "WARNING")
    log = logging.getLogger("ccf.prueba")
    log.info("no sale: por debajo del nivel")
    log.warning("sale", extra={"evento": "aviso"})
    salida = capsys.readouterr().out
    assert "no sale" not in salida
    assert "ccf.prueba: sale" in salida and "evento=aviso" in salida

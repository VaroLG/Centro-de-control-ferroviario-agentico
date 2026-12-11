"""Test de scripts/medir_emparejamiento.py: la medición que justifica emparejar por código + origen."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("medir_emparejamiento", Path("scripts/medir_emparejamiento.py"))
medir = importlib.util.module_from_spec(spec)
spec.loader.exec_module(medir)


def test_compara_origen_y_destino_y_mide_la_distancia_solo_en_vivo():
    radar = [
        {"trainCode": "15856", "originCode": "79315", "destinationCode": "79100", "latitude": 41.4, "longitude": 2.2,
         "delayMinutes": 3},
        {"trainCode": "99999", "originCode": "71801", "destinationCode": "04040", "latitude": 41.4, "longitude": 2.2,
         "delayMinutes": 0},  # Trenalia no lo da: no sale
    ]
    trenalia = {"15856": {"origin": {"code": 79315}, "dest": {"code": 71801}, "lat": 41.4, "lon": 2.2, "live": False,
                          "delay": 4}}
    (fila,) = medir.comparar(radar, trenalia, "commuter")
    assert (fila["mismo_origen"], fila["mismo_destino"], fila["km"], fila["retrasos"]) == (True, False, None, (3, 4))

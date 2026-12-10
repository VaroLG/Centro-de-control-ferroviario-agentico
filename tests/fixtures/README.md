# Fixtures de test

Muestras **reales y recortadas** de las respuestas de las APIs, para que los tests (y GitHub Actions)
no dependan de `data/raw/` (ignorado en git) ni llamen nunca a las APIs reales (ADR 0007 §2).

- Se generan con `uv run python scripts/recortar_fixtures.py` a partir de las capturas de `data/raw/`.
- Cada muestra incluye a propósito los casos raros vistos en los datos (campos ausentes, nulos,
  mayúsculas distintas…). Las reglas de selección están comentadas en el script.
- El campo `count` conserva el total original: no coincide con la longitud de la lista recortada.
- No editar a mano: si hace falta un caso nuevo, añadir la regla al script y regenerar.

| Archivo | Origen | Captura |
|---|---|---|
| `radar_flota_ld.json` | RadarDeTrenes `/fleet?type=ld` | 2026-12-02 10:40 |
| `radar_flota_cercanias.json` | RadarDeTrenes `/fleet?type=commuter` | 2026-12-02 10:40 |
| `radar_estaciones.json` | RadarDeTrenes `/stations` | 2026-12-02 hora punta |
| `radar_paradas_tren.json` | RadarDeTrenes `/trains/{id}/stops` | 2026-12-02 hora punta |
| `radar_paradas_tren_2026-12-10.json` | RadarDeTrenes `/trains/{id}/stops` (00605: origen sin llegada, destino sin salida) | 2026-12-10 13:50 |
| `radar_paradas_origen_sin_horas.json` | RadarDeTrenes `/trains/{id}/stops` (00606: sin horas previstas) | 2026-12-10 13:50 |
| `trenalia_trenes.json` | Trenalia `/trains` | 2026-12-02 hora punta |
| `trenalia_incidencias.json` | Trenalia `/incidents` | 2026-12-02 hora punta |
| `trenalia_avisos_servicio.json` | Trenalia `/service-alerts` | 2026-12-02 hora punta |
| `renfe_trip_updates_ld.json` | Renfe Data `trip_updates_LD.json` | 2026-12-02 10:57 |
| `renfe_trip_updates_cercanias.json` | Renfe Data `trip_updates.json` | 2026-12-02 10:57 |

## Atribución
- Datos vía RadarDeTrenes (https://radardetrenes.com).
- Trenalia (trenalia.org), a partir de datos públicos de Renfe y ADIF (CC BY 4.0).
- Origen de los datos: Renfe Operadora (CC BY 4.0) y ADIF.

Muestra mínima usada solo para pruebas automáticas; no es una réplica ni un espejo de ninguna API.

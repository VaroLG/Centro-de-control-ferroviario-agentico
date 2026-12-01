"""Ingesta de datos de la red ferroviaria.

Un cliente por fuente (radardetrenes, trenalia, renfe_data), con:
- User-Agent descriptivo, caché con ETag/If-None-Match y respeto de límites (429 + Retry-After).
- Salida: datos crudos sin transformar -> data/raw/ o directamente a processing.
Ver docs/fuentes_datos.md."""

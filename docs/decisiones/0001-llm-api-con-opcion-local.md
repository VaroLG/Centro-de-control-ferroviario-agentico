# 0001 — LLM: API comercial por defecto, opción local
Fecha: 2026-12-01 · Estado: aceptada

## Contexto
Los agentes necesitan buen uso de herramientas. El portátil de desarrollo solo tiene GPU integrada.

## Decisión
API comercial como modo principal. Capa de abstracción propia (proveedor + modelo por variables
de entorno) para poder cambiar a un modelo local (Ollama / LM Studio) sin tocar el código de los agentes.

## Consecuencias
- Coste por uso y datos enviados al proveedor → medir tokens en observability.
- Proveedor comercial concreto: pendiente.

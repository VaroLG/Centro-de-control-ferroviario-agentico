# 0007 — Cumplimiento de límites y condiciones de las fuentes en la arquitectura
Fecha: 2026-12-02 · Estado: aceptada

## Contexto
Detalle en `docs/fuentes_datos.md`. Resumen: ninguna fuente pide clave; solo RadarDeTrenes publica un límite
(100 req/s por IP); las tres exigen atribución; ninguna garantiza disponibilidad; las dos intermediarias no son
oficiales y avisan de que sus datos son orientativos.

## Decisiones

### 1. Un único punto de acceso a las fuentes
Solo el proceso de ingesta habla con las APIs externas. API, UI y agentes leen de nuestra base de datos.
→ La carga sobre las fuentes no crece con los usuarios ni con las preguntas al agente (uso responsable)
  y nuestra API no actúa como espejo de la API de terceros.

### 2. Cliente HTTP "educado" (`ingestion/`)
- `User-Agent` con URL del repositorio.
- Peticiones condicionales `ETag` / `If-None-Match` (304 = sin cambios, no se reprocesa).
- Intervalo de sondeo ≥ ritmo real de cada fuente y ≥ su `max-age`: Radar flota 10 s, Trenalia 15–60 s, Renfe ≥ 15–30 s.
- Limitador por fuente (token bucket) muy por debajo de los límites: ~1 req/s a Trenalia y Renfe (sin límite publicado).
- 429 → esperar `Retry-After`; errores 5xx o de red → reintento con backoff exponencial y tope.
- Tests y CI **nunca** llaman a las APIs reales: usan las respuestas guardadas en `data/raw/` (evita "degradar el servicio").

### 3. Robustez ante cambios y caídas
- Modelos Pydantic que **ignoran campos desconocidos** (Radar añade campos sin aviso).
- Registrar como aviso las cabeceras `Deprecation` / `Sunset` y la versión `X-Radar-Version`.
- Si una fuente cae, se sigue sirviendo el último dato con su antigüedad visible; si hay alternativa, se usa.
- Estado de cada fuente (última respuesta correcta, errores, desfase) como métrica del dato (fase 8).

### 4. Atribución visible
- UI: pie permanente con las fuentes y sus licencias + **hora de última actualización por fuente**
  (condición de Renfe y buena práctica).
- API: campo `attribution` en las respuestas.
- README y documento explicativo: sección de fuentes y licencias.
- Textos:
  - "Origen de los datos: Renfe Operadora" (CC BY 4.0) y ADIF.
  - "Datos vía RadarDeTrenes (https://radardetrenes.com)".
  - "Trenalia (trenalia.org), a partir de datos públicos de Renfe y ADIF" (CC BY 4.0).
  - "© colaboradores de OpenStreetMap".
- Aviso: "Proyecto académico no oficial. Sin relación con Renfe, ADIF ni otros operadores. Información orientativa."

### 5. Consecuencias para detección y agentes
- **La ausencia de un tren no se interpreta como cancelación** (aviso de RadarDeTrenes). Las cancelaciones solo
  salen de un dato explícito (`CANCELED` en los trip updates de Renfe).
- Las hipótesis y alertas de Trenalia se presentan como **hipótesis de un tercero**, nunca como hecho, y no
  disparan acciones (su aviso legal lo prohíbe para decisiones operativas).
- Guardrail del agente: respuestas orientativas que citan fuente y antigüedad del dato; propone, no decide;
  remite a canales oficiales cuando la decisión lo requiere.
- Criterio de puntualidad alineado con las fuentes: Cercanías ≤ 3 min, resto ≤ 5 min.

### 6. Fuente de la verdad por dato
RadarDeTrenes y Trenalia ya procesan los datos originales de Renfe y ADIF (nombres, uniones con horarios,
retrasos en minutos, estadísticas). Usarlas directamente evita rehacer ese trabajo; al ser independientes
entre sí, compararlas da una métrica de calidad del dato.

| Dato | Fuente de la verdad | Contraste / respaldo |
|---|---|---|
| Trenes AV/LD/MD (posición, retraso) | RadarDeTrenes `/fleet?type=ld` | Trenalia `/trains` |
| Trenes Cercanías (posición, retraso) | RadarDeTrenes `/fleet?type=commuter` | Trenalia |
| Incidencias y avisos | Trenalia `/incidents`, `/service-alerts` | RadarDeTrenes `/stations/{code}/alerts` |
| Cancelaciones | **Renfe Data** trip updates (`CANCELED`), LD/MD y Cercanías | — (Trenalia `/schedule-changes` devolvió 0 con 15 cancelaciones reales) |
| Paneles de estación | RadarDeTrenes `/board-renfe` | — |
| "Lo normal" (detección) | RadarDeTrenes `/stats/*` + CSV de Trenalia | — |

- Renfe Data (fuente original, también con tiempo real de Cercanías): fuente directa de las **cancelaciones**,
  se cita en la atribución y queda como respaldo si ambas intermediarias fallan.
  Sondeo: trip updates LD cada 30 s, Cercanías cada 20 s (su ritmo publicado).
- GTFS estático de Renfe: mejora opcional; se reconsidera en la fase 3 si la detección por corredores lo necesita.

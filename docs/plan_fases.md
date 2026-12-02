# Plan por fases

Orden según dependencias: cada fase usa lo que deja la anterior. Una fase se cierra cuando cumple
su criterio de "hecho", con tests en verde y commit.
Estado: ✅ hecha · 🔄 en curso · ⏳ pendiente

| Fase | Contenido | Estado |
|---|---|---|
| 0 | Base del repo | ✅ |
| 1 | Exploración de datos | ✅ |
| 2 | Capa de datos | 🔄 |
| 3 | Detección de anomalías | ⏳ |
| 4 | API (FastAPI) | ⏳ |
| 5 | UI v1: panel de estado | ⏳ |
| 6 | RAG | ⏳ |
| 7 | Agentes (LangGraph) + chat | ⏳ |
| 8 | Monitorización | ⏳ |
| 9 | Contenedores (opcional) | ⏳ |
| 10 | CI/CD completo + IaC (opcional) | ⏳ |
| 11 | Entrega | ⏳ |

---

## 0 · Base del repo ✅
Estructura modular, GitHub, uv + uv.lock, decisiones de stack (ADR 0001–0004).

## 1 · Exploración de datos ✅
- Notebook 01, hallazgos en `docs/exploracion_datos.md`.
- Frescura: RadarDeTrenes publica cada 20 s → sondeo cada 10 s (ADR 0005).
- Repetido en hora punta (2026-12-02): volúmenes y calidad del dato en `docs/exploracion_datos.md`.
- Hecho cuando: sabemos qué endpoints usar, cada cuánto consultarlos y la clave de unión entre fuentes.

## 2 · Capa de datos 🔄
- ✅ Esquema común diseñado: `docs/esquema_datos.md` (Tren, ObservacionFuente, Estación, Incidencia, EventoRetraso, Cancelación, EstadoFuente).
- Modelos Pydantic del esquema.
- Clientes en `ingestion/` (RadarDeTrenes, Trenalia, Renfe Data trip updates para cancelaciones): User-Agent, ETag, reintentos con 429/Retry-After.
- `processing/`: normalización (horas → UTC, unidades, unión por `trainCode`), validación, duplicados.
- `storage/`: estado actual + histórico.
- Bucle de sondeo según lo medido en la fase 1.
- Logging estructurado desde el principio.
- Calidad: tests con las respuestas reales de `data/raw/` como fixtures; ruff (linter); CI mínimo en GitHub Actions (tests en cada push).
- Decidido: SQLAlchemy + SQLite (ADR 0006), sondeo (ADR 0005), fuentes por dato (ADR 0007). Pendiente: dónde corre el bucle.
- Hecho cuando: un comando mantiene el estado y el histórico actualizados, y los tests pasan.

## 3 · Detección de anomalías (sin LLM)
- "Lo normal": estadísticas por estación (`/stats/station`) + CSV de histórico de Trenalia.
- Reglas iniciales: retraso por encima de lo habitual (percentil por producto/estación/hora); incidencias que afectan a varios servicios; varios trenes retrasados en el mismo corredor.
- Salida: modelo `Alerta` (tipo, severidad, trenes/estaciones afectados, evidencia).
- Decisiones a tomar: umbrales, ventanas temporales, cómo evitar alertas duplicadas.
- Hecho cuando: la detección es reproducible y está testeada con casos reales y sintéticos.
- Alertas de **pérdida de seguimiento** (petición 2026-12-02): tren en marcha que deja de dar señal a mitad de trayecto.
  Datos ya guardados en el `desaparece` (motivo, en_marcha, velocidad, simultaneos, visto_por_ultima_vez). Gravedad a definir
  con datos (notebook 02 §9: ≈ 16/h sin filtrar, ≈ 6/h si cae solo); muchos trenes del mismo núcleo a la vez = fallo de fuente.
- Integridad del dato: saltos de posición imposibles (> 420 km/h). Notebook 02 §7d: 100 saltos > 20 km en 1 h son errores
  reales (p. ej. un tren que salta 130 km una y otra vez: ¿dos trenes con el mismo número?); los < 5 km parecen ruido de horas.
- Referencia: trenes.pro (capas de seguridad: sin señal GPS > 180 s, saltos, detenido en plena vía como aviso a verificar).
  Sus reglas por antigüedad de la hora no detectan congelados con datos de Renfe (medido 2026-12-02).
- El análisis de cada decisión en un notebook reproducible (como el 02): no vale un análisis hecho fuera del código.

## 4 · API (FastAPI)
- Endpoints: `/trenes?segmento=`, `/estaciones`, `/incidencias`, `/alertas`, `/health`.
- Middleware de métricas (peticiones, latencias, errores): primer paso de la monitorización.
- Hecho cuando: la documentación OpenAPI (`/docs`) funciona y hay tests de los endpoints.

## 5 · UI v1: panel de estado (Streamlit)
- Pestañas LD/MD y Cercanías: mapa, retrasos, incidencias. Zona común: alertas.
- Solo consume la API.
- Hecho cuando: el panel se refresca solo y muestra datos reales.

## 6 · RAG
- Elegir documentos (procedimientos y protocolos públicos de Adif/Renfe; anotar fuente y licencia).
- Troceado, embeddings, base vectorial, recuperación con cita (documento + sección/página).
- Evaluación mínima: preguntas de prueba con la respuesta esperada.
- Decisiones a tomar: documentos, modelo de embeddings, base vectorial.
- Hecho cuando: una pregunta devuelve fragmentos relevantes con su cita.

## 7 · Agentes (LangGraph) + chat
- Elegir proveedor de LLM + capa de abstracción (API / local).
- Tools: estado de un tren o estación, alertas activas, histórico, buscar en procedimientos (RAG).
- Guardrails: ámbito ferroviario, solo lectura, citas obligatorias, rechazo de inyección de prompts.
- Grafo: entender la pregunta → herramientas → validar → responder. Endpoint `/consulta` + chat en la UI.
- Hecho cuando: el agente responde con datos y citas, rechaza lo que está fuera de ámbito, y hay tests de los guardrails.

## 8 · Monitorización
- Sistema: peticiones, latencias, errores, tokens y coste del LLM.
- Dato: frescura, nº de trenes, fuentes caídas, alertas generadas.
- Panel de seguimiento (Prometheus + Grafana u otra opción).
- Hecho cuando: el panel muestra las dos familias de métricas en vivo.

## 9 · Contenedores (opcional)
Dockerfiles (api, ui, ingesta) + `docker-compose.yml` con monitorización → `docker compose up`.

## 10 · CI/CD completo + IaC (opcional)
Pipeline: lint + tests + build de imágenes + despliegue. Infraestructura en Terraform (herramientas de la asignatura).

## 11 · Entrega
README final, capturas o demo. Documento explicativo **redactado por Álvaro** (apoyo: `docs/decisiones/`,
`docs/exploracion_datos.md`, "No repetir" de ESTADO.md).

---
Transversal: la observabilidad se va añadiendo en cada fase (logs en la 2, métricas en la 4, uso del LLM en la 7)
y se cierra en la 8.

---

## Protocolo de cierre de fase
Al cumplir el criterio de "hecho" de una fase:
1. Tests en verde y commit + push.
2. Actualizar `ESTADO.md` (decisiones, estado, próximo paso) y marcar la fase en la tabla de este documento.
3. Claude recuerda **abrir una conversación nueva** para la siguiente fase y da el mensaje de arranque ya relleno.

### Plantilla del mensaje de arranque
```
Proyecto: Centro de control ferroviario (carpeta "Centro de control ferroviario", repo
https://github.com/VaroLG/Centro-de-control-ferroviario-agentico).
Empezamos la FASE <N> — <nombre>.
1. Lee primero ESTADO.md y después docs/plan_fases.md (sección de la fase <N>).
2. Lee solo los documentos que ESTADO.md señale para esta fase: <lista>.
Cómo terminó la fase anterior: <2-3 líneas: qué quedó hecho y qué quedó pendiente>.
Primera tarea: <tarea concreta>.
Trabajamos paso a paso: pregúntame antes de cada decisión de diseño, código con comentarios pedagógicos.
```

# Plan por fases

Orden según dependencias: cada fase usa lo que deja la anterior. Una fase se cierra cuando cumple
su criterio de "hecho", con tests en verde y commit.
Estado: ✅ hecha · 🔄 en curso · ⏳ pendiente

| Fase | Contenido | Estado |
|---|---|---|
| 0 | Base del repo | ✅ |
| 1 | Exploración de datos | ✅ |
| 2 | Capa de datos | ✅ |
| 3 | Detección de anomalías | ✅ |
| 4 | API (FastAPI) | ✅ |
| 5 | UI v1: panel de estado | ✅ |
| 6 | RAG | ✅ |
| 7 | Agentes (LangGraph) + chat | ✅ |
| 8 | Monitorización | ✅ |
| 9 | Contenedores (opcional) | ✅ |
| 10 | CI/CD completo + IaC (opcional) | 🔄 parcial (CI; sin IaC) |
| 11 | Entrega | 🔄 |

---

## 0 · Base del repo ✅
Estructura modular, GitHub, uv + uv.lock, decisiones de stack (ADR 0001–0004).

## 1 · Exploración de datos ✅
- Notebook 01, hallazgos en `docs/exploracion_datos.md`.
- Frescura: RadarDeTrenes publica cada 20 s → sondeo cada 10 s (ADR 0005).
- Repetido en hora punta (2026-12-02): volúmenes y calidad del dato en `docs/exploracion_datos.md`.
- Hecho cuando: sabemos qué endpoints usar, cada cuánto consultarlos y la clave de unión entre fuentes.

## 2 · Capa de datos ✅
- ✅ Esquema común diseñado: `docs/esquema_datos.md` (Tren, ObservacionFuente, Estación, Incidencia, EventoRetraso, Cancelación, EstadoFuente).
- ✅ Modelos Pydantic del esquema (fuente y dominio).
- ✅ Clientes en `ingestion/` (`cliente.py`, `fuentes.py`): User-Agent, ETag/304 con el último dato bueno, un reintento, 429/Retry-After por host, "disponible" = válido y < 120 s (notebook 02 §12).
- ✅ `processing/`: normalización, validación, consolidación, regla D, plan de eventos (`eventos.py`), vigencia de cancelaciones e incidencias (`vigencia.py`).
- ✅ `storage/`: tablas SQLAlchemy Core + Alembic; estado actual + histórico; una transacción por vuelta.
- ✅ Bucle de sondeo: `uv run ccf-sondeo` (`ingestion/bucle.py`), cada endpoint a su ritmo.
- ✅ Logging estructurado: JSON por línea a stdout (`observability/logs.py`).
- ✅ Calidad: tests con fixtures reales y red simulada; ruff fijado con reglas explícitas; CI en GitHub Actions (ruff + pytest).
- Decidido: SQLAlchemy + SQLite (ADR 0006), sondeo (ADR 0005), fuentes por dato (ADR 0007); el bucle corre en local
  (`ccf-sondeo`), en Docker en la fase 9.
- Hecho cuando: un comando mantiene el estado y el histórico actualizados, y los tests pasan.
  Comprobado 2026-12-02: `ccf-sondeo` con red real (~565 trenes/vuelta, ~1 s) y CI en verde en GitHub.

## 3 · Detección de anomalías (sin LLM) ✅
- "Lo normal": estadísticas por estación (`/stats/station`) + CSV de histórico de Trenalia.
- Reglas iniciales: retraso por encima de lo habitual (percentil por producto/estación/hora); incidencias que afectan a varios servicios; varios trenes retrasados en el mismo corredor.
- Salida: modelo `Alerta` (tipo, severidad, trenes/estaciones afectados, evidencia).
- Decisiones a tomar: umbrales, ventanas temporales, cómo evitar alertas duplicadas.
- Hecho cuando: la detección es reproducible y está testeada con casos reales y sintéticos.
- Alertas de **pérdida de seguimiento** (petición 2026-12-02): tren en marcha que deja de dar señal a mitad de trayecto.
  Datos ya guardados en el `desaparece` (motivo, en_marcha, velocidad, simultaneos, visto_por_ultima_vez). Gravedad a definir
  con datos (notebook 02 §9: ≈ 16/h sin filtrar, ≈ 6/h si cae solo); muchos trenes del mismo núcleo a la vez = fallo de fuente.
- Hueco del propio sondeo (visto 2026-12-02): al reiniciar `ccf-sondeo` tras 23 min parado, la primera vuelta registró 106
  `desaparece` de trenes que terminaron mientras no mirábamos (ts = la vuelta, no el momento real). Las alertas deben
  reconocerlo: `ts - visto_por_ultima_vez` muy por encima de 5 min = hueco nuestro, no pérdida de seguimiento.
- Integridad del dato: saltos de posición imposibles (> 420 km/h). Notebook 02 §7d: 100 saltos > 20 km en 1 h son errores
  reales (p. ej. un tren que salta 130 km una y otra vez: ¿dos trenes con el mismo número?); los < 5 km parecen ruido de horas.
- Referencia: trenes.pro (capas de seguridad: sin señal GPS > 180 s, saltos, detenido en plena vía como aviso a verificar).
  Sus reglas por antigüedad de la hora no detectan congelados con datos de Renfe (medido 2026-12-02).
- El análisis de cada decisión en un notebook reproducible (como el 02): no vale un análisis hecho fuera del código.
- **Decisiones tomadas (fase 3, 2026-12-02; análisis en notebooks/03):**
  - `Alerta` (`detection/modelos.py`): estado con clave, no evento; id = tipo + clave + inicio (si vuelve tras cerrarse,
    alerta nueva); evidencia tipada (unión discriminada), la clave sale de la evidencia; severidad info/aviso/grave.
    Implementadas: pérdida de seguimiento y salto de posición. Las demás evidencias, con su regla.
  - Retraso: **los minutos mandan y el percentil matiza**. Umbrales aviso/grave por segmento, **configurables desde la
    UI** (por defecto LD 30/60, Cercanías 15/30); cada alerta guarda el umbral usado. La UI tendrá además un filtro de vista
    "retraso ≥ X min" que no crea alertas.
  - "Inusual" (sube un nivel; por debajo de aviso = info): retraso > max(p95 + 5, 10) min de ese tren × estación (≥ 20
    obs), respaldo producto × estación. Referencia: CSV `journeys` de Trenalia (solo LD; sin hora en el 97 %; nombres de
    producto con traducción). Cercanías: sin "inusual" hasta tener histórico propio. Extremos del CSV: se conservan.
  - (2026-12-03) Referencia y umbrales en tablas de la base; `ccf-referencia --mes` manual. Detección dentro de ccf-sondeo, en
    la transacción de la vuelta. Cierre: gracia 2 min (todas) + histéresis 2 min (retraso). severidad + severidad_max.
  - Pérdida de seguimiento (aviso): sin señal, en marcha y aislada; dura hasta que el tren vuelve o 20 min. Fallo de fuente:
    caída de un núcleo (≥ 5 trenes a la vez, aviso) u hueco del sondeo (> 10 min sin ver, info). Salto: > 20 km y > 420 km/h,
    info, se mantiene 20 min tras el último salto (notebook 03 §5 y §7).
  - Incidencia (1 tren basta): incidencia activa de nivel "afecta" (también obras) con trenes afectados (línea en su núcleo,
    trenes o estaciones que nombra) por encima del aviso de su segmento; severidad = la del peor. Une causa y efecto.
  - Corredor: línea dentro del núcleo (Cercanías) y trayecto entre estaciones consecutivas (LD); ≥ 2 trenes retrasados (LD) o
    ≥ 3 (Cercanías), aviso; grave con el doble. La línea oficial del Catálogo RFIG (Orden FOM/710/2015) no se pudo usar: el WFS
    de ADIF (ideadif.adif.es) responde 403 a todo el dominio y el BOE no da estaciones intermedias. Mejora posible: BOE + red
    de tramos del IDEE (api-features.idee.es).

## 4 · API (FastAPI) ✅
- Endpoints: `/trenes?segmento=`, `/estaciones`, `/incidencias`, `/alertas`, `/health`. ✅ (diseño: ADR 0008)
- Umbrales de alerta configurables (fase 3): leer y cambiar `umbrales_alerta` (`repositorio.leer_umbrales` / `guardar_umbrales`). ✅ PUT con `X-API-Key`
- Middleware de métricas (peticiones, latencias, errores): primer paso de la monitorización. ✅ Prometheus en `/metrics`
- Hecho cuando: la documentación OpenAPI (`/docs`) funciona y hay tests de los endpoints.

## 5 · UI v1: panel de estado (Streamlit) ✅ (cerrada 2026-12-04; diseño: docs/diseno_ui.md, ADR 0009)
- Pestañas LD/MD y Cercanías: mapa, retrasos, incidencias. Zona común: alertas.
- De la fase 3: editar los umbrales de aviso/grave por segmento; filtro de vista "retraso ≥ X min" (no crea alertas);
  poder ocultar las alertas info.
- Solo consume la API.
- Hecho cuando: el panel se refresca solo y muestra datos reales.

## 6 · RAG ✅ (cerrada 2026-12-09; diseño: docs/diseno_rag.md, ADR 0010; configuración: ADR 0011, notebook 06)
- Elegir documentos (procedimientos y protocolos públicos de Adif/Renfe; anotar fuente y licencia).
- Troceado, embeddings, base vectorial, recuperación con cita (documento + sección/página).
- Evaluación mínima: preguntas de prueba con la respuesta esperada.
- Decisiones a tomar: documentos, modelo de embeddings, base vectorial.
- Hecho cuando: una pregunta devuelve fragmentos relevantes con su cita.

## 7 · Agentes (LangGraph) + chat ✅ (cerrada 2026-12-13; diseño: docs/diseno_agentes.md, ADR 0012; plan:
docs/plan_agentes.md; verificación: diseno_agentes §9; evaluación: 41/41, ADR 0012)
- Elegir proveedor de LLM + capa de abstracción (API / local).
- Tools: estado de un tren o estación, alertas activas, histórico, buscar en procedimientos (RAG).
- Guardrails: ámbito ferroviario, solo lectura, citas obligatorias, rechazo de inyección de prompts.
- Grafo: entender la pregunta → herramientas → validar → responder. Endpoint `/consulta` + chat en la UI.
- Hecho cuando: el agente responde con datos y citas, rechaza lo que está fuera de ámbito, y hay tests de los guardrails.

## 8 · Monitorización ✅ (cerrada 2026-12-13; diseño y verificación: ADR 0013; captura:
docs/img/panel_grafana_2026-12-13.png)
- Sistema: peticiones, latencias, errores, tokens y coste del LLM.
- Dato: frescura, nº de trenes, fuentes caídas, alertas generadas.
- Panel de seguimiento (Prometheus + Grafana u otra opción).
- Hecho cuando: el panel muestra las dos familias de métricas en vivo.

## 9 · Contenedores (opcional) ✅ (cerrada 2026-12-14, versión reducida: SQLite en volumen, sin PostgreSQL; ADR 0014)
Dockerfiles (api, ui, ingesta) + `docker-compose.yml` con monitorización → `docker compose up`.
- Hecho: un Dockerfile con 3 etapas (`docker/Dockerfile`), `docker-compose.yml` en la raíz con `include:` de
  `monitoring/`, verificado en vivo (ADR 0014 §Verificación).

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

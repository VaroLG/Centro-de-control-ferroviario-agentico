# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-03

## Cómo trabajamos
- Una conversación por fase. Al cerrar una fase, Claude recuerda cambiar de conversación y da el mensaje de arranque (plantilla en docs/plan_fases.md).
- Mensajes de commit cortos, sin línea Co-Authored-By. Preguntar antes de cada decisión de diseño; código con comentarios pedagógicos.
- Todo análisis de datos que justifique una decisión va en un notebook reproducible (02 fase 2, 03 fase 3), nunca solo en el chat.

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA). Centro de control ferroviario
con IA agéntica: datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización.

## Objetivo actual
Fases 0-4 ✅ (fase 4 cerrada el 2026-12-03). Siguiente: fase 5 (UI v1 en Streamlit), en conversación nueva.

## Decisiones tomadas (detalle: docs/esquema_datos.md "Implementación" y §6, plan_fases §3, notebooks 02 y 03)
- 2026-12-01 · Python, src layout, paquete `ccf`; detección determinista separada de los agentes; agentes solo lectura
- 2026-12-01 · LLM por API + opción local (ADR 0001) · LangGraph (0002) · uv + uv.lock (0003) · Streamlit + FastAPI (0004)
- 2026-12-02 · Sondeo cada 10 s (0005) · SQLAlchemy Core + SQLite, PostgreSQL en fase 9 (0006) · fuentes por dato (0007)
- 2026-12-02 · Esquema en español; tren = segmento + código + fecha; Radar manda, Trenalia enriquece · una transacción por vuelta;
  histéresis 2 min · ingesta síncrona (304, Retry-After); ccf-sondeo 10 s / 30 s / 60 s / 24 h; logs JSON; CI ruff + pytest
- 2026-12-03 · Alertas (7 tipos, reglas y umbrales: esquema_datos §6, notebook 03): estado con clave, evidencia tipada,
  severidad + severidad_max, gracia 2 min; umbrales de retraso por segmento en tabla (LD 30/60, Cercanías 15/30) + "inusual"
- 2026-12-03 · API (ADR 0008): esquemas propios · `/alertas` con estado/filtros y sobre {total, limit, offset, items} ·
  PUT umbrales con `X-API-Key` (CCF_API_KEY; sin ella, 503) · monitorización Prometheus + Grafana: /metrics (ruta = plantilla)

## Estado
- Real 2026-12-03: 36 min → 161 alertas; `ccf-api` probada con una copia de esa base (endpoints, PUT 401/200, /metrics).
- 394 tests, ruff limpio. 4 migraciones. CI en verde (fase 2; fases 3-4 se comprueban al subirlas). `.env` ya se carga.
- Pendientes menores: /stops rechazados (diagnosticar con `error=` si reaparecen);
  núcleo "45" sin traducir en NUCLEOS; corredor por línea oficial RFIG (BOE + red del IDEE) si hace falta.

## Próximo paso concreto
Fase 5 (UI v1 Streamlit): pestañas LD/MD y Cercanías (mapa, retrasos, incidencias) + alertas comunes; editar umbrales
(PUT con X-API-Key); filtro "retraso ≥ X"; ocultar alertas info (severidad_min=aviso). Solo consume la API.
Leer: plan_fases §5, ADR 0004 y 0008, src/ccf/api/esquemas.py (lo que devuelve la API).

## Mapa de archivos
- Repo: https://github.com/VaroLG/Centro-de-control-ferroviario-agentico · README.md → visión general y puesta en marcha
- docs/plan_fases.md → fases y criterio de 'hecho' · docs/decisiones/ → ADRs · docs/fuentes_datos.md → endpoints, límites, licencias
- docs/esquema_datos.md → esquema campo a campo (§6: alertas, umbrales, referencia) + reglas
- src/ccf/ingestion/ → modelos_fuente, cliente (HTTP), fuentes (endpoints), bucle (ccf-sondeo, llama a la detección)
- src/ccf/processing/ → modelos de dominio, validación, normalización, consolidación, desaparición, eventos, vigencia
- src/ccf/detection/ → modelos (Alerta, evidencias, umbrales, referencia), detector (todas las reglas), retraso, corredor,
  incidencia, seguimiento, salto, ciclo (abrir/actualizar/cerrar), referencia (ccf-referencia)
- src/ccf/storage/ → tablas, tipos, conexion (+ comprobar_esquema), repositorio · alembic.ini + migraciones/ · observability/logs.py
- src/ccf/api/ → app (crear_app, ccf-api), dependencias (conexión, reloj, clave), esquemas, metricas (/metrics), rutas/
- notebooks/02 → decisiones fase 2 · notebooks/03 → decisiones fase 3 (§1-7) · tests/fixtures/ → respuestas reales recortadas

## Datos y recursos
- Unión entre fuentes: trainCode (Radar) = id (Trenalia) = 5 primeros dígitos del tripId LD (Renfe); Cercanías: tripId Radar = Renfe
- Base por defecto: sqlite:///data/ccf.db (ignorada por git) · referencia: `uv run ccf-referencia --mes AAAA-MM` (mes cerrado)
- data/raw/opendata/journeys-2026-11.csv → Trenalia CC BY 4.0 (sin Cercanías, sin hora en el 97 %)

## No repetir
- updatedAt de Radar se renueva aunque el tren esté congelado: mirar `stale` + detector. El mismo número puede ser Cercanías y MD.
- Fecha del tripId LD de Renfe y launchingDate de Radar no son la del tren. Radar manda códigos vacíos (""): vacio_a_none.
- Alembic NO detecta cambios en CHECK (migración a mano; por eso `alertas.tipo` no lleva CHECK). Ejecutar desde la raíz.
- El entorno de Claude y la VM no llegan a las APIs ni a ideadif.adif.es (403 Akamai también en navegador): las llamadas las hace Álvaro.
- Claude usa UV_PROJECT_ENVIRONMENT fuera del repo; desde la VM, leer data/ccf.db da 'disk I/O error': copiarla y leer la copia.
- No editar un notebook que Álvaro tenga abierto en VS Code (su Ctrl+S lo pisa): avisar y esperar.
- Los `aparece` de la 1.ª vuelta incluyen todos los trenes: no contar alertas/h con ellos.
- El documento explicativo lo redacta Álvaro, no la IA (requisito de la entrega).
- Tests de la API: SQLite en memoria con StaticPool + check_same_thread=False (las rutas def corren en otro hilo).
- En la VM, `pkill -f ccf-api` mata también el propio shell: parar el servidor por PID.

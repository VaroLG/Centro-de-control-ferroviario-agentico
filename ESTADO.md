# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-02

## Cómo trabajamos
- Una conversación por fase. Al cerrar una fase, Claude recuerda cambiar de conversación y da el mensaje de arranque (plantilla en docs/plan_fases.md).
- Mensajes de commit cortos, sin línea Co-Authored-By. Preguntar antes de cada decisión de diseño; código con comentarios pedagógicos.
- Todo análisis de datos que justifique una decisión va en un notebook reproducible (notebooks/02), nunca solo en el chat.

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA). Centro de control ferroviario
con IA agéntica: datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización.

## Objetivo actual
Fase 2 (capa de datos) ✅ cerrada el 2026-12-02. Siguiente: fase 3 (detección de anomalías sin LLM), en conversación nueva.

## Decisiones tomadas (detalle en docs/esquema_datos.md "Implementación" y notebooks/02)
- 2026-12-01 · Python, src layout, paquete `ccf`; detección determinista separada de los agentes; agentes solo lectura
- 2026-12-01 · LLM por API + opción local (ADR 0001) · LangGraph (0002) · uv + uv.lock (0003) · Streamlit + FastAPI (0004)
- 2026-12-02 · Sondeo cada 10 s (ADR 0005) · SQLAlchemy + SQLite, PostgreSQL en fase 9 (0006) · fuentes por dato (0007)
- 2026-12-02 · Esquema en español; clave tren = segmento + código + fecha de salida; modelos fuente/dominio; validación tren a tren
- 2026-12-02 · Consolidación: unión código + origen + destino (emparejar admite el mismo número en LD y Cercanías); Radar manda, Trenalia enriquece/respalda
- 2026-12-02 · `desaparece` con regla D (5 min o destino + Renfe) y contexto para alertas; sin flota de Radar en un segmento, no se evalúa
- 2026-12-02 · storage: SQLAlchemy Core, listas JSON, CHECK desde los Literal, FK solo observaciones→trenes (CASCADE), HoraUTCSQL, Alembic en raíz
- 2026-12-02 · Eventos: processing/eventos.calcular_cambios (puro) → storage aplica; una transacción por vuelta; el tren desaparecido se borra de `trenes`
- 2026-12-02 · cambio_retraso con histéresis de 2 min sobre `retraso_registrado_min` (notebook 02 §13: -57 % de eventos, 76 % eran ±1 min reales, 4 % vaivén)
- 2026-12-02 · Vigencia: lo que falta de un feed leído bien → vigente/activa=False en la 1.ª ronda; feed no disponible o con descartes → no se toca
- 2026-12-02 · Ingesta: cliente síncrono; 304 = último dato bueno; 1 reintento; 429 respeta Retry-After por host; disponible = válido y < 120 s
- 2026-12-02 · Bucle `ccf-sondeo` local: ritmos 10 s / Renfe 30 s / incidencias 60 s / estaciones 24 h; LD nuevo sin /stops espera; memoria + base al arrancar
- 2026-12-02 · Logs JSON por línea a stdout (LOG_FORMATO=texto para leer) · CI: ruff 0.17.6 fijado (reglas en pyproject) + pytest

## Estado
- Funciona con red real (Álvaro, 2026-12-02, ~7 min): ~565 trenes/vuelta, ~1 s/vuelta, fuentes disponibles; caída de Renfe absorbida (vuelta de 23 s).
- 241 tests, ruff limpio. 2 migraciones (tablas iniciales, retraso registrado). Upsert probado solo en SQLite.
- Abierto: 4–6 LD por vuelta con /stops rechazado (no entran: sin_fecha). El log ya muestra el motivo (`error=`): diagnosticar cuando reaparezca.
- 2.ª ejecución real (17:49, tras la migración): histéresis activa (~20–60 eventos por publicación de Radar, antes 50–80);
  sin /stops rechazados. Al reiniciar tras 23 min: 106 `desaparece` del hueco (anotado para la fase 3 en plan_fases).
- CI en verde en GitHub (ruff + pytest, 20 s). Acciones en versiones con Node 24 (checkout@v5, setup-uv@v7).
- Pendiente menor: cargar .env automáticamente (hoy solo variables del entorno; todo tiene valor por defecto).

## Próximo paso concreto
Fase 3: definir el modelo Alerta y de dónde sale "lo normal" (percentiles por producto/estación/hora).
Leer: docs/plan_fases.md §3, docs/esquema_datos.md §4 (EventoRetraso, contexto de desaparece), processing/modelos.py, notebooks/02 §7d, §9 y §13.
Pendientes menores: diagnosticar /stops rechazados si reaparecen (el log da `error=`); cargar .env automáticamente.

## Mapa de archivos
- Repo: https://github.com/VaroLG/Centro-de-control-ferroviario-agentico · README.md → visión general y puesta en marcha
- docs/plan_fases.md → fases y criterio de 'hecho' · docs/decisiones/ → ADRs · docs/fuentes_datos.md → endpoints, límites, licencias
- docs/esquema_datos.md → esquema campo a campo + reglas (consolidación, desaparición, vigencia, implementación)
- src/ccf/ingestion/ → modelos_fuente.py, cliente.py (HTTP), fuentes.py (endpoints, disponible, EstadoFuente), bucle.py (ccf-sondeo)
- src/ccf/processing/ → modelos.py, validacion.py, normalizacion.py, consolidacion.py, desaparicion.py, eventos.py, vigencia.py
- src/ccf/storage/ → tablas.py, tipos.py, conexion.py, repositorio.py · alembic.ini + migraciones/ · src/ccf/observability/logs.py
- tests/fixtures/ → respuestas reales recortadas · notebooks/02 → análisis de las decisiones de la fase 2 (§1–12, se ejecuta entero)
- scripts/capturar_comparacion.py (lo ejecuta Álvaro) · .github/workflows/ci.yml

## Datos y recursos
- Unión entre fuentes: trainCode (Radar) = id (Trenalia) = 5 primeros dígitos del tripId LD (Renfe); Cercanías: tripId Radar = Renfe
- Radar /fleet publica cada 20 s · Trenalia cachea 15 s · Renfe trip updates 20–30 s · antigüedad al llegar < 30 s (notebook 02 §12)
- Base por defecto: sqlite:///data/ccf.db (ignorada por git)

## No repetir
- updatedAt de Radar se renueva aunque el tren esté congelado: mirar `stale` + detector de congelados.
- Trenalia da "en vivo" los congelados de Renfe: no es respaldo. El mismo número puede ser Cercanías y MD a la vez.
- La fecha del tripId LD de Renfe no es la del tren. launchingDate de Radar tampoco. Trenalia /schedule-changes no da cancelaciones.
- Radar manda códigos vacíos (""): vacio_a_none. data/raw/ en .gitignore: los tests leen tests/fixtures/.
- Alembic NO detecta cambios en CHECK (migración a mano). Ejecutar alembic y ccf-sondeo desde la raíz del repo.
- El entorno de Claude no llega a las APIs (proxy): las llamadas reales las ejecuta Álvaro. Claude usa UV_PROJECT_ENVIRONMENT fuera del repo.
- El documento explicativo lo redacta Álvaro, no la IA (requisito de la entrega).

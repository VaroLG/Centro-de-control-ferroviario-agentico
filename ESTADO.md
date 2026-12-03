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
Fases 0-3 ✅ (fase 3 cerrada el 2026-12-03). Siguiente: fase 4 (API FastAPI), en conversación nueva.

## Decisiones tomadas (detalle: docs/esquema_datos.md "Implementación" y §6, plan_fases §3, notebooks 02 y 03)
- 2026-12-01 · Python, src layout, paquete `ccf`; detección determinista separada de los agentes; agentes solo lectura
- 2026-12-01 · LLM por API + opción local (ADR 0001) · LangGraph (0002) · uv + uv.lock (0003) · Streamlit + FastAPI (0004)
- 2026-12-02 · Sondeo cada 10 s (0005) · SQLAlchemy Core + SQLite, PostgreSQL en fase 9 (0006) · fuentes por dato (0007)
- 2026-12-02 · Esquema en español; tren = segmento + código + fecha de salida; Radar manda, Trenalia enriquece/respalda
- 2026-12-02 · `desaparece` con regla D + contexto; eventos puros → una transacción por vuelta; cambio_retraso con histéresis 2 min
- 2026-12-02 · Ingesta síncrona (304, 1 reintento, Retry-After); bucle ccf-sondeo 10 s / 30 s / 60 s / 24 h; logs JSON; CI ruff + pytest
- 2026-12-03 · Alerta = estado con clave (tipo + clave de la evidencia + inicio), evidencia tipada, severidad + severidad_max;
  detección en ccf-sondeo (misma transacción); cierre con gracia 2 min
- 2026-12-03 · Retraso: los minutos mandan (umbrales por segmento en tabla, configurables desde la UI; por defecto LD 30/60,
  Cercanías 15/30; histéresis 2 min); "inusual" (> max(p95+5, 10), tren × estación, CSV journeys de Trenalia, solo LD) sube un nivel
- 2026-12-03 · Corredor (línea en núcleo / trayecto LD; ≥ 2 LD, ≥ 3 Cercanías) · incidencia "afecta" con ≥ 1 tren retrasado ·
  pérdida de seguimiento (aislada, en marcha; 20 min) · fallo de fuente (≥ 5 a la vez / hueco > 10 min) · salto > 20 km (memoria 20 min)

## Estado
- Ejecución real 2026-12-03 (36 min): 161 alertas; retraso 13 % reaperturas; el hueco de la noche dio 2 alertas info.
- 348 tests, ruff limpio. 4 migraciones. CI en verde (fase 2; la fase 3 se comprueba al subirla).
- Pendientes menores: /stops rechazados (diagnosticar con `error=` si reaparecen); cargar .env automáticamente;
  núcleo "45" sin traducir en NUCLEOS; corredor por línea oficial RFIG (BOE + red del IDEE) si hace falta.

## Próximo paso concreto
Fase 4 (API FastAPI): endpoints de trenes, estaciones, incidencias, alertas (activas e histórico) y umbrales (leer/cambiar),
con tests. Leer: plan_fases §4, ADR 0004, storage/repositorio.py, detection/modelos.py (Alerta, UmbralesAlerta).

## Mapa de archivos
- Repo: https://github.com/VaroLG/Centro-de-control-ferroviario-agentico · README.md → visión general y puesta en marcha
- docs/plan_fases.md → fases y criterio de 'hecho' · docs/decisiones/ → ADRs · docs/fuentes_datos.md → endpoints, límites, licencias
- docs/esquema_datos.md → esquema campo a campo (§6: alertas, umbrales, referencia) + reglas
- src/ccf/ingestion/ → modelos_fuente, cliente (HTTP), fuentes (endpoints), bucle (ccf-sondeo, llama a la detección)
- src/ccf/processing/ → modelos de dominio, validación, normalización, consolidación, desaparición, eventos, vigencia
- src/ccf/detection/ → modelos (Alerta, evidencias, umbrales, referencia), detector (todas las reglas), retraso, corredor,
  incidencia, seguimiento, salto, ciclo (abrir/actualizar/cerrar), referencia (ccf-referencia)
- src/ccf/storage/ → tablas, tipos, conexion, repositorio · alembic.ini + migraciones/ · src/ccf/observability/logs.py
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

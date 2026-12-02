# Centro de Control Ferroviario — ESTADO
Actualizado: 2026-12-02

## Cómo trabajamos
- Una conversación por fase. Al cerrar una fase, Claude recuerda cambiar de conversación y da el mensaje de arranque (plantilla en docs/plan_fases.md).
- Mensajes de commit cortos, sin línea Co-Authored-By.

## Qué es
Práctica del Máster IA (Programación avanzada y entornos de IA). Centro de control ferroviario
con IA agéntica: datos en tiempo real + detección de anomalías + agentes con RAG + UI + monitorización.

## Objetivo actual
Fase 2 (capa de datos): procesado terminado y medido; tablas + Alembic + plan de eventos y upserts de trenes hechos. Faltan upserts del resto de tablas, clientes, bucle, logging y CI.

## Decisiones tomadas
- 2026-12-01 · Python, src layout, paquete `ccf`; detección determinista separada de los agentes; agentes solo lectura
- 2026-12-01 · LLM por API + opción local (ADR 0001) · LangGraph (ADR 0002) · uv + uv.lock (ADR 0003) · Streamlit + FastAPI (ADR 0004)
- 2026-12-02 · Sondeo, flota cada 10 s (ADR 0005) · SQLAlchemy + SQLite, PostgreSQL en fase 9 (ADR 0006) · cumplimiento y fuentes por dato (ADR 0007)
- 2026-12-02 · Esquema en español, clave tren = código + fecha de salida (docs/esquema_datos.md, lista "Decisiones" 1–12)
- 2026-12-02 · Modelos en dos capas: fuente (ingestion/) y dominio (processing/, aplica UTC, códigos de 5 dígitos, operador)
- 2026-12-02 · Validación tren a tren: el inválido se descarta con aviso (log + n_descartados + dato_incompleto)
- 2026-12-02 · Consolidación (medida con 2 capturas simultáneas): unión por código + origen + destino; Radar al día = < 60 s y no stale; Trenalia enriquece y es respaldo solo en tiempo real y, si Radar marca stale, solo si lo ve moverse (> 250 m); posición de horario (49–64 km de error) con icono propio, nunca de respaldo
- 2026-12-02 · `desaparece` con regla D: sin ninguna fuente ≥ 5 min, o inmediato si llegaba a destino y Renfe lo confirma; guarda contexto para alertas de pérdida de seguimiento (fase 3)
- 2026-12-02 · Todo análisis de datos que justifique una decisión va en un notebook reproducible (notebooks/02), nunca solo en el chat
- 2026-12-02 · Incidencia.activa = vigente ahora · Cancelaciones: fecha = día del feed, id = trip_id + fecha (la fecha del tripId LD es interna de Renfe) · fixtures en tests/fixtures/
- 2026-12-02 · storage: SQLAlchemy Core (Table, sin ORM) · listas en JSON · CHECK de valores cerrados (sacados de los Literal) · FK solo observaciones→trenes con CASCADE (histórico y cancelaciones sin FK) · horas con tipo HoraUTCSQL · Alembic en raíz (migraciones/) · DATABASE_URL vacía → sqlite:///data/ccf.db
- 2026-12-02 · Eventos: processing/eventos.calcular_cambios (puro) devuelve un PlanCambios; storage/ solo lo aplica · una transacción por sondeo · el tren desaparecido se BORRA de trenes (si vuelve, nuevo aparece) · cambio_retraso solo con ambos retrasos conocidos
- 2026-12-02 · obsoleto = stale de Radar o detector de congelados (misma estación + llegada pasada > 60 min) · posiciones de Renfe Data no se usan (mismos datos que Radar) · saltos imposibles → fase 3

## Estado
- Funciona: modelos, validación, normalización, emparejado y consolidación, detector de congelados, regla de desaparición con contexto.
- Funciona: storage/ tablas (7) + migración inicial; plan de cambios (aparece / cambio_retraso / desaparece / dato_incompleto) y repositorio (upsert genérico SQLite/PostgreSQL, leer_trenes, aplicar_plan). 185 tests, ruff limpio. Upsert probado solo en SQLite.
- Medido: 3 capturas de 20 min en data/raw/*_comparacion (la 3.ª con posiciones de Renfe); todo el análisis en notebooks/02 (se ejecuta entero).
- Pendiente: upserts de observaciones/estaciones/incidencias/cancelaciones/estado_fuentes, clientes HTTP (ingestion/), bucle de sondeo, logging estructurado, CI, cargar .env.

## Próximo paso concreto
Resto de storage/: upserts de ObservacionFuente, Estacion, Incidencia, EstadoFuente; Cancelacion (conservar primera_vez_vista con
no_actualizar; vigente=False si deja de salir en el feed de su segmento). Después: clientes HTTP y bucle de sondeo.

## Mapa de archivos
- Repo: https://github.com/VaroLG/Centro-de-control-ferroviario-agentico · README.md → visión general
- docs/plan_fases.md → fases y criterio de 'hecho' · docs/decisiones/ → ADRs
- docs/esquema_datos.md → esquema campo a campo + reglas de consolidación y desaparición
- docs/fuentes_datos.md → endpoints, límites, licencias · docs/exploracion_datos.md → hallazgos fase 1
- src/ccf/ingestion/modelos_fuente.py → modelos de cada API
- src/ccf/processing/ → modelos.py (esquema), validacion.py, normalizacion.py, consolidacion.py (emparejar + consolidar), desaparicion.py, eventos.py (plan de cambios de un sondeo)
- src/ccf/storage/ → tablas.py (Core, TABLA_DE_MODELO), tipos.py (HoraUTCSQL), conexion.py (crear_motor: FK + WAL), repositorio.py (a_fila/de_fila, upsert, aplicar_plan) · alembic.ini + migraciones/
- scripts/ → recortar_fixtures.py, capturar_comparacion.py (lo ejecuta Álvaro), analizar_comparacion.py
- tests/fixtures/ → respuestas reales recortadas · notebooks/01 (exploración) y 02 (análisis de las decisiones de la fase 2)

## Datos y recursos
- Unión entre fuentes: trainCode (Radar) = id (Trenalia) = 5 primeros dígitos del tripId LD (Renfe); Cercanías: tripId Radar = Renfe
- Radar /fleet publica cada 20 s · Trenalia cachea 15 s · Renfe trip updates 20–30 s
- RadarDeTrenes API v1 · Trenalia API v1 (CC BY 4.0) · Renfe Data GTFS-RT JSON (CC BY 4.0)

## No repetir
- updatedAt de Radar se renueva cada 20 s aunque un tren lleve horas congelado: mirar `stale`.
- Trenalia da "en vivo" los trenes congelados en la misma posición (ambas beben de Renfe): no es respaldo.
- El mismo número de tren puede ser dos trenes distintos (Cercanías vs MD): comprobar origen y destino.
- Renfe (y trenes.pro) renuevan la hora de los trenes congelados: la antigüedad del dato no detecta congelados.
- La fecha del tripId LD de Renfe no es la del tren; la cabecera de vehicle_positions_LD va 1 h por detrás.
- Los 100 m de codigo_por_coordenadas son tolerancia para identificar la MISMA estación, no un radio de aviso.
- Radar manda códigos vacíos (""): pasar por vacio_a_none. tripId de Cercanías no contiene el código de tren.
- data/raw/ está en .gitignore: los tests leen tests/fixtures/. Datos crudos organizados por ejecución.
- Trenalia /schedule-changes NO da cancelaciones; usar Renfe. launchingDate de Radar no es la fecha del tren.
- El entorno de Claude no llega a las APIs (proxy): las llamadas reales las ejecuta Álvaro.
- El documento explicativo lo redacta Álvaro, no la IA (requisito de la entrega).
- Al cambiar una tabla: `uv run alembic revision --autogenerate -m ...`; Alembic NO detecta cambios en CHECK (migración a mano).
- Claude ejecuta los tests en la VM con UV_PROJECT_ENVIRONMENT fuera del repo: no tocar el .venv de Windows.

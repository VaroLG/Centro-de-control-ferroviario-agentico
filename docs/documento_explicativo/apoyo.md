# Apoyo para el documento explicativo (datos y dónde mirar, no texto)

Ordenado por el guion exigido. Cada línea es un dato comprobable y su fuente; la redacción es de Álvaro.

## 1 · Qué hace la herramienta
- Sigue en tiempo real la red (LD/MD y Cercanías) con 3 fuentes cruzadas (Radar, Trenalia, Renfe) → docs/fuentes_datos.md
- Detecta 6 tipos de alerta por reglas y umbrales por segmento (retraso, salto de posición, corredor, incidencia,
  pérdida de seguimiento, fallo de fuente) → src/ccf/detection/modelos.py, ESTADO (F3-5)
- Responde en lenguaje natural sobre el estado actual y sobre normativa/derechos del viajero, con citas → ADR 0012, 0010
- Panel con mapa, tablas y alertas; monitorización en Grafana → capturas en docs/img/, README §Capturas
- Arquitectura en una figura → docs/arquitectura.md

## 2 · Cómo se ha desarrollado
- 12 fases con criterio de "hecho", tests y commit → docs/plan_fases.md (tabla de estados)
- Exploración primero (notebooks 01-02, docs/exploracion_datos.md), luego capa de datos, detección, API, UI, RAG,
  agentes, monitorización, contenedores, CI
- Decisiones de cada fase en un ADR (0001-0014); análisis que justifica una decisión, en notebook reproducible
  (03 detección, 06 RAG, 07 trenes congelados, 08 métricas en Docker)
- Calidad: 928 tests rápidos + 10 `lento`, ruff, CI en GitHub Actions (ruff + tests + imágenes en GHCR)

## 3 · Decisiones de diseño (una línea → el ADR)
- Sondeo cada 10 s en vez de SSE → 0005 · SQLite en volumen, sin PostgreSQL (un escritor, una máquina) → 0006, 0014
- API FastAPI entre los datos y todo lo demás; la UI y el agente usan el mismo cliente → 0004, 0008, 0009
- Detección sin LLM; el LLM solo explica y consulta → 0012
- RAG: troceado por artículo, bge-m3 denso + reordenador, umbral de rechazo 0,5; la parte léxica no ayudó → 0011, notebook 06
- Agente: LLM por API gratuita, nunca cambio de proveedor silencioso (reproducibilidad de la evaluación) → 0001, 0012
- Guardrails en 3 capas; los textos de fuera, delimitados y sin frases con forma de orden → diseno_agentes
- Monitorización: métricas del dato calculadas desde la base en cada lectura de /metrics → 0013

## 4 · Tecnologías y justificación
Python 3.12 + uv (0003) · SQLAlchemy + Alembic (0006) · FastAPI (0004, 0008) · Streamlit + pydeck (0009) ·
Qdrant + sentence-transformers (bge-m3, gte-reranker) (0010-0011) · LangGraph + NVIDIA Nemotron 3 Ultra (0002, 0012) ·
Prometheus + Grafana (0013) · Docker Compose (0014) · GitHub Actions + GHCR (ci.yml)

## 5 · Dificultades encontradas (detalle y fecha en docs/no_repetir.md)
- Datos: vaivén de Renfe en Cercanías (17 % → 3 % de trenes con saltos atrás tras el filtro de 5 min); trenes
  "congelados" de Radar (notebook 07); regionales repetidos en las dos flotas de Radar; cuota de Radar de 10/min
  descubierta por un 429 cada 30 s
- Agente: Nemotron razona por defecto (p50 33 s, p95 87 s); 429 y llamadas colgadas de la capa gratuita de NVIDIA;
  el modelo no deduce de campos sueltos (todo lo importante va en la `nota` de cada herramienta); una inyección
  delimitada no se obedece pero sí se copia
- RAG: PDFs que ninguna librería lee bien en los 4 documentos; webs montadas con JavaScript; textos no redistribuibles
- Monitorización: contadores que nacen en 1 no "aumentan" para Prometheus; histogramas con escalas mezcladas
- Contenedores: imagen de solo lectura (PermissionError tras 21 min de indexado); dos sondeos a la vez → 429

## 6 · Cifras de cierre (para resultados o conclusiones)
- RAG: Recall@5 = 0,94 · Agente: 41/41 en el escenario fijo
- 72 h en Docker (14-17 dic, notebook 08): 0 errores 5xx; dato con más de 120 s: 3 min (0,07 %); solo Radar /fleet
  cayó (7 min sueltos, 6 con 5xx, ningún 429); hasta 581 trenes a la vez; ~164 alertas nuevas por hora de media
- Pendientes conocidos (sección de limitaciones): ESTADO.md §Pendientes

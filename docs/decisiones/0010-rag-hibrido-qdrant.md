# 0010 — RAG: troceado por estructura, búsqueda híbrida en Qdrant y reordenación
Fecha: 2026-12-04 · Estado: aceptada · Detalle completo: docs/diseno_rag.md (decisiones R1-R13)

## Contexto
La fase 6 pide recuperar fragmentos de normativa y condiciones de viaje con su cita, para un único chatbot que
mezcla preguntas técnicas y de viajero. Corpus de 7 documentos (BOE, UE, Renfe, Ouigo, Iryo) con estructura
propia (artículos, apartados, desplegables) y trampas reales: un artículo con dos redacciones, artículos
derogados, siglas y números exactos (LTV, ASFA, 2.1.2.7). Todo debe funcionar en CPU, sin red al buscar.

## Opciones consideradas
- Troceado: tamaño fijo (simple, corta artículos) · por estructura (cita exacta, más trabajo) · semántico (caro, no reproducible).
- Embeddings: local (gratis, sin red, pesado) · API (calidad, red y clave) · ambos tras una interfaz.
- Parte léxica: BM25 (términos exactos, explicable) · disperso de bge-m3 (mismo modelo, peor con siglas).
- Base: Qdrant (denso + disperso + fusión nativos, embebido) · Chroma (solo denso) · pgvector (adelanta la fase 9) · LanceDB.
- Fusión: RRF (por posiciones, sin pesos) · suma ponderada (pesos que encajarían solo con 76 preguntas).

## Decisión
Troceado por estructura · interfaz de embeddings con `bge-m3` local por defecto · BM25 y disperso comparados en
el notebook 06 · Qdrant embebido · 20 + 20 candidatos → RRF → reordenación `bge-reranker-v2-m3` → 5 fragmentos,
con umbral de rechazo sobre la puntuación de la reordenación · filtros por vigencia y operador.
Revisión 2026-12-04 (implementación): los bloques caducados del BOE no se indexan; los derogados sí, y salen por
defecto marcados como tales (filtro `solo_vigentes` para excluirlos); el filtro por operador incluye las normas generales.
Revisión 2026-12-08 (notebook 06): bge-m3 solo denso (sin parte léxica), reordenador gte-multilingual-reranker-base
y umbral de rechazo 0,5 · ADR 0011.

## Consecuencias
- Nuevo extra `rag` y comando `ccf-indexar`; índice en `data/vectorstore/` (no se sube).
- Los textos de Renfe, Ouigo e Iryo solo viven en local (licencia); los tests usan documentos sintéticos.
- Modelos de ~4-5 GB descargados en el equipo de Álvaro; la CI usa un embedder falso.
- La fase 7 consume `buscar()` como herramienta del agente y filtra por operador cuando lo conoce.

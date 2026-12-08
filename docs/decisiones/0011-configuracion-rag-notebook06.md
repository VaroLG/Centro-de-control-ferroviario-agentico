# 0011 — RAG: configuración elegida con el notebook 06
Fecha: 2026-12-08 · Estado: aceptada · Completa el ADR 0010 · Evidencia: notebooks/06_evaluacion_rag.ipynb
(datos en data/evaluacion/resultados/) · Detalle: docs/diseno_rag.md (R5, R6, R8, R9, R12)

## Contexto
El ADR 0010 dejó tres decisiones para el notebook 06: el modelo de embeddings (R5), la parte léxica de la búsqueda
híbrida (R6) y el umbral de rechazo (R8), además del tamaño de trozo (provisional: 1.500 caracteres). Todo en la CPU
del portátil (Core Ultra 7 155H, sin GPU). Conjunto de evaluación: 77 preguntas, 66 con referencias y 11 fuera del
corpus. Con 66 preguntas, una pregunta son 1,5 puntos de Recall@5: las diferencias pequeñas se comprueban con las
preguntas discordantes (prueba de los signos), no solo con la media.

Cómo se midió: `scripts/evaluar_rag.py` por bloques en segundo plano (B1 bge-m3, B2 e5-large, B3 Qwen3, B4 latencia,
B5 tamaños de trozo, B6 reordenadores rápidos), con los resultados en disco y reanudable (`src/ccf/rag/experimentos.py`).
El notebook solo lee y analiza; recalcula las métricas con las referencias actuales del YAML.

## Opciones consideradas
- **Modelo (R5)** · con reordenación, Recall@5 / MRR: bge-m3 0,94 / 0,72 · multilingual-e5-large 0,94 / 0,71 ·
  Qwen3-Embedding-0.6B 0,94 / 0,75. Sin reordenación: 0,89 · 0,86 · 0,75.
- **Parte léxica (R6)** · ninguna · BM25 · disperso de bge-m3. Con los tres modelos, añadir BM25 o el disperso
  empata o empeora (p. ej. bge-m3 con reordenación: 0,94 solo denso, 0,92 disperso, 0,91 BM25), también en las
  preguntas de términos exactos, donde se esperaba que ayudara.
- **Reordenación (R8)**, sobre bge-m3 solo denso, medida sin caché (Recall@5 · mediana por pregunta):
  ninguna 0,89 · 0,15 s · bge-reranker-v2-m3 con 20 candidatos 0,94 · 27 s · el mismo con 10 candidatos 0,89 · 10 s ·
  gte-multilingual-reranker-base con 20 candidatos 0,94 · 10 s.
- **Umbral de rechazo** (sobre la puntuación del reordenador elegido), tres criterios: equilibrio (máximo rechazo
  correcto con falsos rechazos ≤ 5 %), prudente (≤ 2 %) o estricto (100 % de rechazo).
- **Tamaño de trozo** · 1.000 / 1.500 / 2.500 caracteres (con reordenación: 0,91 / 0,94 / 0,91).

## Decisión
| Parámetro | Valor | Por qué |
|---|---|---|
| Embeddings | `BAAI/bge-m3` (sin cambios) | Empata con e5 y Qwen3 (Qwen3 frente a bge-m3: 2 discordantes a cada lado, p = 1,0); es el más robusto sin reordenador, lee 8.192 tokens e indexa en la mitad de tiempo que Qwen3 |
| `LEXICO_TIPO` | `ninguno` (solo denso) | La parte léxica no ayuda con ningún modelo. El índice sigue llevando BM25 por si se quiere reactivar sin reindexar |
| `RAG_REORDENADOR` | `Alibaba-NLP/gte-multilingual-reranker-base`, 20 candidatos | Misma calidad que bge-reranker-v2-m3 (1 discordante a cada lado), 2,8 veces más rápido y rechaza mejor |
| `RAG_UMBRAL_RECHAZO` | `0.5` (criterio de equilibrio) | 91 % de las preguntas de fuera rechazadas, 3 % de las buenas rechazadas por error; el criterio se cumple entre 0,48 y 0,55, y 0,5 deja margen |
| Trozo | 1.500 caracteres, solapamiento 200 (sin cambios) | Ni 1.000 ni 2.500 aciertan nada que 1.500 falle; el índice ya estaba hecho |

Resultado de la configuración elegida: **Recall@5 0,94 · MRR 0,72 · rechazo correcto 91 % · falsos rechazos 3 % ·
Recall@5 con rechazo 0,91 · latencia mediana ~10 s en CPU** (p90 ~12,5 s). Línea base (solo BM25): Recall@5 0,55.

## Consecuencias
- Valores por defecto en `src/ccf/config` y `.env.example`. `RAG_UMBRAL_RECHAZO` vacío = 0,5 y `ninguno` lo desactiva;
  el umbral es propio de cada reordenador (con bge-reranker sería ~0,2): si se cambia el reordenador, hay que recalibrarlo.
- Embeddings y reordenadores se cargan siempre en float32: Qwen3 (bfloat16) y gte (float16) se emulaban en la CPU
  del portátil y eran muchísimo más lentos (Qwen3: ~6 h de indexado previstas frente a 42 min).
- Durante la evaluación se corrigieron dos preguntas mal etiquetadas como fuera del corpus (X06, X15: el corpus
  sí da el teléfono de Renfe y dice dónde está el de Iryo). Lección: las preguntas "casi del tema" son difíciles
  de diseñar porque casi siempre hay algo en el corpus que las responde a medias.
- Abierto para la fase 7: ~10 s por búsqueda en CPU (asumible con un LLM detrás, no rápido); las siglas del sector
  (T04, LTV) no se relacionan con su forma larga (el agente podría expandirlas antes de buscar); el intento de
  manipulación X13 saca 0,478, muy cerca del umbral (el agente debe defenderse por su cuenta); el umbral se apoya
  en solo 11 preguntas de fuera.

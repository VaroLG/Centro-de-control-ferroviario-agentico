# Diseño del RAG sobre normativa y condiciones de viaje (fase 6)
Fecha: 2026-12-04 · Estado: aprobado (2026-12-04) · Decisión resumida: ADR 0010

Leyenda: **[Á]** lo decidió Álvaro · **[C]** propuesta de Claude, aceptada al aprobar este documento.
Para corregir algo, cita su número (**R1…R13**) o la sección.

## 1. Para qué
Un único chatbot de preguntas y respuestas sobre la red ferroviaria española, que mezcla en la misma conversación
preguntas técnicas (normativa de circulación) y de viajero (retrasos, reembolsos, equipaje…) [Á]. Esta fase
construye solo la parte de **documentos**: dada una pregunta, devolver los fragmentos relevantes **con su cita**.
Los datos en directo (estado de un tren, trenes por segmento) los resolverá el agente en la fase 7 con la API.
Criterio de "hecho" (plan_fases §6): una pregunta devuelve fragmentos relevantes con su cita.

## 2. Objetivos, no objetivos, antiobjetivos
- Objetivos: troceado por estructura con cita exacta; búsqueda híbrida (semántica + palabra clave) con
  reordenación; rechazo cuando no hay nada fiable; filtros por vigencia y operador; evaluación reproducible.
- No objetivos: redactar la respuesta con un LLM, chat en la UI, guardrails, endpoint `/consulta` (fase 7);
  datos en directo; trenes de Iryo en el mapa (fase 7, ver §9).
- Antiobjetivos (fallo aunque "funcione"): devolver como vigente un texto derogado o una redacción antigua;
  dar condiciones de un operador para otro; devolver "lo menos malo" a una pregunta fuera del corpus;
  subir al repo textos de Renfe, Ouigo o Iryo; que buscar necesite red o clave de API.

## 3. Restricciones
- Portátil sin GPU dedicada (Core Ultra 7, 32 GB): todo en CPU.
- Claude no llega a Hugging Face ni a las webs de las fuentes: los modelos se descargan en el equipo de Álvaro
  la primera vez (caché de Hugging Face) y el notebook 06 lo ejecuta él.
- Licencias: BOE y UE reutilizables citando la fuente; Renfe, Ouigo e Iryo prohíben redistribuir → solo en local.
- Estilo del repo: comentarios pedagógicos, ruff, tests en `tests/`, nombres en español; análisis en notebook.

## 4. Decisiones
**R1 · Alcance [Á].** Un solo chatbot para técnicos y viajeros, sin separar perfiles. El ámbito de cada trozo es
un dato interno para afinar la búsqueda, nunca para limitar quién ve qué.

**R2 · Corpus (7 documentos) [Á].** En `data/knowledge_base/`, con origen, licencia y fecha en su README [C]:

| Clave | Documento | Archivo(s) | En git |
|---|---|---|---|
| `rcf` | Reglamento de Circulación Ferroviaria (RD 664/2015, consolidado) | `boe/BOE-A-2015-8042.xml` (+ `_rcf.pdf`) | sí |
| `lsf` | Ley 38/2015 del Sector Ferroviario (consolidada) | `boe/BOE-A-2015-10440.xml` (+ `_lsf.pdf`) | sí |
| `ue` | Reglamento (UE) 2021/782, derechos de los viajeros | `ue/DOUE-L-2021-172_reglamento-2021-782.pdf` | sí |
| `renfe_ccgt` | Condiciones generales de Renfe Viajeros (sept. 2026) | `renfe/renfe_condiciones-generales_2026-09.pdf` | no |
| `renfe_puntualidad` | Compromiso de puntualidad de Renfe (web, 2026-12-04) | `renfe/renfe_compromiso-puntualidad_2026-12-04.html` | no |
| `ouigo_cgt` | Condiciones generales de transporte de Ouigo (vigor 16/11/2026; copia de archive.org del 19/11/2026) | `ouigo/ouigo_condiciones-generales-transporte_2026-11.pdf` | no |
| `iryo_cgt` | Condiciones generales del contrato de transporte de Iryo (vigor 26/10/2026) | `iryo/iryo_condiciones-generales-transporte_2026-10.pdf` | no |

`.gitignore`: `data/knowledge_base/renfe/`, `ouigo/` e `iryo/` [C]. Quedan fuera los informes de la CIAF [Á].

**R3 · Troceado por estructura [Á].** Un trozo por artículo / apartado / desplegable; los largos se subdividen con
solapamiento; cada trozo lleva delante su ruta ("RCF › Libro 2 › … › 2.1.2.7 Parada"). Por documento [C]:
- BOE (XML de la API de datos abiertos): cada `<bloque>` es una sección; dentro, los artículos se detectan por su
  número (`2.1.2.7.`, también sin punto final y las numeraciones especiales `2ET1.4.2.4`, `5AN1.1.5.3`). Se
  limpian las notas de consolidación (`nota_pie`, "Téngase en cuenta…", "Ref. BOE-…"). **Artículo repetido** en la
  última versión (caso real: 2.1.2.7, redacción de 2023 y antigua): se queda la redacción en vigor y se registra
  la otra en el log. **Derogados** (caso real: `lsf` art. 72): se indexan con `vigente = false`.
- UE (PDF): por "Artículo N"; los del Anexo I llevan el prefijo del anexo para no confundirse con los del reglamento.
- Renfe condiciones (PDF): por Título y apartado numerado (p. ej. "Título IX · 2.4 Garantía de enlace").
- Renfe puntualidad (HTML): por cada `<rf-item label="…">` (título del desplegable), con su nivel.
- Ouigo / Iryo (PDF): por apartado numerado (p. ej. Ouigo "3.2.5 Retrasos").
El tamaño máximo de trozo y el solapamiento se fijan midiendo en el notebook 06 [C].

**R4 · Datos de cada trozo [C].** `id`, `doc`, `titulo_doc`, `ruta`, `seccion`, `pagina` (si hay PDF),
`ambito` (`circulacion` | `sector` | `viajeros`), `operador` (`Renfe` | `Ouigo` | `Iryo` | vacío para normas
generales), `vigente`, `fecha_version`, `url_origen`, `texto`.

**R5 · Embeddings [Á].** Interfaz propia con dos implementaciones: modelo local (por defecto) o API (variable de
entorno), como el LLM en el ADR 0001. Modelo de partida `BAAI/bge-m3`; en el notebook 06 se compara con
`intfloat/multilingual-e5-large` (y un Qwen3-Embedding pequeño si cabe) y se queda el mejor [C].
**Resultado (notebook 06 §3, 2026-12-08): se queda `BAAI/bge-m3`.** Con reordenación, los tres empatan en Recall@5
(0,94); bge-m3 es el más robusto sin reordenador (0,89 frente a 0,86 de e5 y 0,75 de Qwen3) · ADR 0011.

**R6 · Parte léxica de la búsqueda híbrida [Á].** Se comparan en el notebook 06: BM25 (tokenizador español con
reducción a la raíz, Snowball) frente al vector disperso de bge-m3. El ganador va por defecto; el otro queda configurable.
**Resultado (notebook 06 §3): ninguno de los dos** — con los tres modelos, añadirlos empata o empeora, también en
las preguntas de términos exactos. Por defecto la búsqueda es solo densa (`LEXICO_TIPO=ninguno`); el índice sigue
llevando BM25 por si se reactiva (`bm25` | `disperso`) · ADR 0011.

**R7 · Base vectorial: Qdrant embebido [Á].** Archivo en `data/vectorstore/` (ya ignorado por git), vectores denso
y disperso con nombre en la misma colección, filtros por campos. En la fase 9 se cambia la ruta por la URL del contenedor.

**R8 · Búsqueda [Á].** 20 candidatos por la vía densa + 20 por la léxica → fusión **RRF** en Qdrant → reordenación
con **`BAAI/bge-reranker-v2-m3`** (local) → **5** fragmentos. Rechazo si la mejor puntuación de la reordenación
queda bajo un umbral calibrado en el notebook. Filtros: ~~solo vigentes por defecto~~ → **los derogados salen por
defecto, marcados con vigente = false** (cambio del 2026-12-04 al evaluar T11: no hay texto antiguo en el índice,
los caducados no se indexan y de un derogado solo queda "(Derogado)"); `solo_vigentes` los excluye. Operador
opcional (lo usará el agente): sus condiciones + las normas generales (BOE, UE).
**Revisión 2026-12-08 (notebook 06 §4-§5):** sin vía léxica por defecto (R6), los 20 candidatos salen solo de la vía
densa. Reordenador ~~`bge-reranker-v2-m3`~~ → **`Alibaba-NLP/gte-multilingual-reranker-base`**: misma calidad
(Recall@5 0,94) y ~10 s por pregunta en CPU frente a ~27 s. **Umbral de rechazo 0,5** (criterio: máximo rechazo
correcto con falsos rechazos ≤ 5 %): 91 % de rechazo correcto, 3 % de falsos rechazos. Modelos siempre en float32 · ADR 0011.

**R9 · Evaluación [Á].** `data/evaluacion/preguntas_rag.yaml`: ~~76~~ **77** preguntas (v4, 2026-12-08: 66 con
referencias y 11 fuera del corpus; X06 y X15 pasaron a tener referencia porque el corpus sí las responde), cada una
con sus secciones de referencia. Métricas: **Recall@5** (principal), MRR, nDCG@5 y tasa de
rechazo correcto en las preguntas fuera del corpus. X04 (Iryo) y X08 (Ouigo) pasan a tener como referencia sus
documentos [Á]. Los identificadores de sección del YAML se alinean con los que genere el troceado [C].

**R10 · Código [C].** Paquete `src/ccf/rag/`:
- `modelos.py` (Fragmento, Cita, filtros) · `cargadores/` (uno por formato: boe_xml, pdf_numerado, renfe_html)
- `troceado.py` (subdivisión y ruta) · `embeddings.py` (interfaz + local + API) · `lexico.py` (BM25 / disperso)
- `indice.py` (Qdrant: crear, indexar, consultar) · `busqueda.py` (fusión, reordenación, umbral)
- API pública: `buscar(pregunta, k=5, filtros=None) -> ResultadoBusqueda` (fragmentos con cita, o rechazo).
- Comando `ccf-indexar` (lee `knowledge_base`, trocea, indexa; registra cuántos trozos por documento).
- Extra opcional `rag` en pyproject (sentence-transformers / FlagEmbedding, qdrant-client, PyStemmer), como `ui`.

**R11 · Tests [C].** Cargadores y troceado con fixtures pequeñas: un recorte real del XML del BOE (legislación,
se puede subir) y documentos sintéticos con la misma estructura para Renfe/Ouigo/Iryo (sus textos no se suben).
Casos obligatorios: artículo repetido, derogado, anexo de la UE, notas de consolidación. Búsqueda con un embedder
falso determinista (la CI no descarga modelos); los tests con modelos reales se marcan `lento` y se saltan en CI.

**R12 · Notebook 06 [C].** §1 longitudes de los trozos → tamaños a probar; §2 inventario (trozos por documento,
derogados, duplicados resueltos, referencias existentes); §3 comparación: modelos × {denso, denso+BM25, denso+disperso}
× {con, sin reordenación}, con Recall@5/MRR/nDCG@5 globales, por tipo y por estilo, tabla pregunta a pregunta y
preguntas discordantes (prueba de los signos); §4 calidad frente a latencia; §5 calibración del umbral de rechazo;
§6 tamaño de trozo; §7 conclusión con la configuración elegida.
Implementado (2026-12-08): lo pesado lo calcula `scripts/evaluar_rag.py` por bloques en segundo plano
(`src/ccf/rag/experimentos.py`: B1-B3 un modelo cada uno, B4 latencia, B5 tamaños, B6 reordenadores rápidos), con
los resultados en `data/evaluacion/resultados/`, reanudable y con caché del reordenador; el notebook solo los lee.

**R13 · Hecho cuando [C].** `ccf-indexar` indexa los 7 documentos; `buscar()` devuelve 5 fragmentos con cita (o
rechazo); el notebook 06 deja la configuración elegida y sus métricas; tests en verde y ruff limpio; ADR 0010 aceptado.

## 5. Enfoques considerados (resumen; detalle en ADR 0010)
Troceado: fijo / **estructura** / semántico. Embeddings: local / API / **ambos con interfaz, local por defecto**.
Léxico: **comparar** BM25 y disperso. Base: **Qdrant** / Chroma / pgvector / LanceDB. Fusión: **RRF** / suma
ponderada. Métricas: **contra referencias** / LLM juez.

## 6. Lo que se deja al implementador
Expresiones regulares exactas de cada cargador, nombres internos, formato del log de indexado, cómo se marca
el nivel de los desplegables, parámetros de BM25 (por defecto k1 = 1,2, b = 0,75).

## 7. Riesgos
- Las webs de los operadores cambian (Ouigo ya redirige todo a su web de venta): los documentos llevan fecha y
  `ccf-indexar` avisa si falta alguno.
- 76 preguntas son pocas para diferencias pequeñas: se decide mirando también la tabla pregunta a pregunta.
- bge-m3 + reranker ocupan ~4-5 GB en disco y la primera indexación tarda minutos en CPU.
- (Comprobado en el notebook 06) La reordenación cuesta ~10 s por pregunta en CPU con gte (~27 s con bge-reranker);
  el umbral depende del reordenador y se apoya en solo 11 preguntas de fuera.

## 8. Pendientes que nacen aquí (para ESTADO)
- Fase 7: trenes de Iryo (y Ouigo con mejor calidad) en el mapa a partir de su horario oficial (GTFS); Trenalia
  confirma que no tiene horario de Iryo (2026-12-04). Meter también el horario de Renfe para frecuencias y cadencias.

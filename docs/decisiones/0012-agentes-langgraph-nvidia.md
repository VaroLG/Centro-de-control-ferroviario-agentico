# 0012 — Agentes: proveedor gratuito, grafo acotado y conversaciones persistentes
Fecha: 2026-12-09 · Estado: aceptada · Completa los ADR 0001 (LLM) y 0002 (LangGraph) · Detalle: docs/diseno_agentes.md (A1-A15)

## Contexto
La fase 7 convierte el RAG en un agente que consulta datos en directo (API) y normativa (`buscar()`) y responde con
citas. Restricciones: coste cero (solo capas gratuitas o modelos locales), portátil sin GPU, ~10 s por búsqueda del
RAG en CPU (ADR 0011), tests y CI sin red, y que funcione igual en un clon limpio del repo. El ADR 0001 dejó pendiente
el proveedor comercial concreto.

## Opciones consideradas
- Proveedor: OpenAI/Anthropic (de pago, descartado por coste) · Gemini gratuito (topes bajos, usa los datos para
  mejorar sus productos) · xAI (sin capa gratuita) · Groq (rápido, pero 8.000 tokens/min en la capa gratuita) ·
  NVIDIA build.nvidia.com (~40 peticiones/min, sin tope diario publicado, no entrena con los datos) · enrutador que
  rota proveedores gratuitos (descartado: rompe la consistencia de la evaluación).
- Abstracción: una clase compatible con OpenAI / paquete oficial por proveedor / interfaz propia sin LangChain.
- Acceso a datos: HTTP con `ClienteAPI` / funciones `leer_*` del repositorio.
- Guardrails: solo prompt / tres capas deterministas + clasificación en el nodo `entender` / modelo de seguridad aparte.
- Grafo: tubería fija / bucle ReAct libre / bucle acotado con redacción aparte.
- Conversaciones: historial en la UI / checkpointer en base de datos / sin contexto.

## Decisión
- **NVIDIA con Nemotron 3 Ultra** como principal, **Nemotron 3 Super** como alternativa, **Groq** de respaldo manual,
  Ollama/LM Studio en local y `falso` en tests. Ultra frente a Super se fija tras una prueba medida
  (`scripts/probar_modelos_llm.py`, diseno_agentes A2). Nunca se cambia de modelo en silencio.
- **`crear_llm()` devuelve un `ChatOpenAI` con `base_url` por proveedor**: los cuatro reales hablan el formato de
  OpenAI, así que el comportamiento con herramientas es el mismo en todos. Temperatura 0; reintentos en el mismo modelo.
- **Las herramientas leen la API por HTTP**: el "solo lectura" lo garantiza la arquitectura y cada llamada queda en `/metrics`.
- **Guardrails en tres capas** (entrada con reglas + clasificación del LLM; resultados de herramientas marcados como
  datos no confiables; validador determinista de citas a la salida).
- **Grafo acotado**: filtro → entender → planificar ⇄ herramientas (máx. 2 rondas, `buscar()` ≤ 1) → redactar → validar.
- **Conversaciones en `SqliteSaver`** (`data/conversaciones.db`, separada de `ccf.db`), con los últimos 3 turnos como
  contexto y limpieza de conversaciones inactivas más de 7 días; `PostgresSaver` en la fase 9.

## Consecuencias
- Extra nuevo `agentes` (`langgraph`, `langchain-openai`, `langgraph-checkpoint-sqlite`), instalado en la CI.
- La API gana dos filtros en `GET /trenes` (`codigo`, `estacion`), `GET /trenes/{id}/eventos`, `POST /consulta` y
  `GET /conversaciones/{id}`.
- Dependencia de capas gratuitas cuyas condiciones cambian sin aviso; mitigada con la capa de abstracción y el
  registro del proveedor y modelo en cada respuesta.
- Los fragmentos de Renfe, Ouigo e Iryo viajan al proveedor como contexto (no es redistribución pública).
- Latencia esperada de 15-30 s por pregunta (razonamiento del modelo + RAG en CPU).
- Resultado de la prueba Ultra/Super: pendiente (se añadirá aquí).

# 0013 — Monitorización: Prometheus + Grafana con métricas del sistema y del dato
Fecha: 2026-12-13 · Estado: aceptada

## Contexto
La fase 8 pide un panel en vivo con dos familias de métricas (plan_fases §8):
- **Sistema**: peticiones, latencias, errores y tokens y coste del LLM. Ya estaban en `/metrics`
  (`ccf_api_*` desde el ADR 0008 y `ccf_agente_*`/`ccf_llm_*` desde diseno_agentes A14).
- **Dato**: frescura, nº de trenes, fuentes caídas y alertas. No había nada en `/metrics`. El sondeo
  (`ccf-sondeo`) ya guarda en la base cómo le fue con cada endpoint (`estado_fuentes`), y las alertas no se
  borran nunca (las cerradas quedan como histórico).
Herramienta decidida el 2026-12-03 (ADR 0008): Prometheus + Grafana.

## Opciones consideradas
1. **De dónde salen las del dato**: A) la API las calcula leyendo la base en cada lectura de `/metrics` ·
   B) el sondeo expone su propio `/metrics` en otro puerto (daría contadores reales de 429 y la duración de
   cada vuelta, pero es un segundo objetivo y vuelve a 0 al reiniciar) · C) las dos.
2. **Fuente caída**: A) la última petición a ese endpoint falló · B) sin OK en 2× su ritmo (habría que
   llevar a la API los ritmos del sondeo; con un umbral único de 120 s, `/stations`, que va cada 24 h,
   saldría siempre caída).
3. **Endpoints retirados** (`/fleet?type=ld` y `type=commuter` siguen en la tabla desde el paso a `type=all`):
   A) se filtran en la métrica · B) se borran a mano · C) una migración que los borra.
4. **Arranque**: A) `docker compose` (lo reutiliza la fase 9) · B) binarios nativos de Windows.
5. **Panel**: A) aprovisionado como código en el repo · B) montado a mano y exportado.
6. **Coste del LLM** (NVIDIA es gratuito): A) estimado en Grafana: tokens × precio de referencia en una
   variable del panel · B) métrica `ccf_llm_coste_euros_total` · C) sin coste.

## Decisión
1-A, 2-A, 3-A, 4-A, 5-A y 6-A (Álvaro, 2026-12-13).
- Métricas nuevas en `ccf/api/metricas.py`. Son Gauge que `/metrics` vacía y rellena en cada lectura
  (`actualizar_metricas_del_dato`; las consultas están en `storage/repositorio.py`):
  - `ccf_dato_antiguedad_segundos`: desde el último OK de cualquier fuente, como `/health`. Vale +Inf sin datos.
  - `ccf_fuente_antiguedad_segundos`, `ccf_fuente_caida` (0/1), `ccf_fuente_latencia_segundos` y
    `ccf_fuente_http_status`, con etiquetas {fuente, endpoint}.
  - `ccf_trenes{segmento, obsoleto}`, `ccf_alertas_activas{tipo, severidad}` y `ccf_alertas_registradas{tipo}`
    (todas las filas; solo sube, así que las alertas nuevas por hora son `delta(...[1h])`).
- Un endpoint sin actividad (ni OK ni error) en 25 h no se publica: es el ritmo más lento del sondeo
  (estaciones, 24 h) más margen.
- Si la base falla, `/metrics` sigue respondiendo con las del sistema; las del dato quedan vacías y la
  antigüedad pasa a +Inf.
- Infraestructura en `monitoring/` (decidido el 2026-12-13, paso 2):
  - Prometheus v3.16.0 y Grafana 13.3.0, con versiones fijas.
  - Prometheus lee `host.docker.internal:8000/metrics` cada 15 s y guarda 7 días en un volumen con nombre
    (sobrevive a `down`).
  - Grafana entra sin login y en solo lectura (Viewer); para editar se usa admin con `GRAFANA_ADMIN_PASSWORD`
    (obligatoria). No tiene volumen: su fuente de datos y el panel se cargan desde el repo.
  - Los puertos solo escuchan en 127.0.0.1.
  - Se arranca con un comando aparte (`docker compose --env-file .env -f monitoring/docker-compose.yml up -d`):
    `ccf-todo` no cambia y no depende de Docker.
- Panel (decidido el 2026-12-13, paso 3): un único panel, "Centro de control: monitorización", en
  `monitoring/grafana/provisioning/dashboards/` (no se puede guardar desde la interfaz), con dos filas:
  - **Dato** arriba, que es lo que mira un operador: antigüedad (umbral de 120 s), fuentes caídas, trenes,
    alertas activas y graves, estado de cada fuente en el tiempo, alertas nuevas por hora y tipo, y latencia de
    cada fuente.
  - **Sistema** debajo: peticiones/s, % de 5xx, p50/p95 de la API, errores por ruta, consultas y rechazos del
    agente, p95 por nodo (con la línea de 180 s), tokens y llamadas al LLM.
  - Coste estimado = tokens del intervalo × las variables `precio_entrada` y `precio_salida` ($ por millón;
    por defecto 2 y 10, la gama media comercial: Claude Sonnet 5.5 y GPT-6.2 Sol, precios del 2026-12-13).
  - Un test comprueba que cada métrica que cita el JSON existe en `/metrics` (una errata dejaría un gráfico vacío).

## Consecuencias
- No hay proceso ni puerto nuevos y las métricas sobreviven a los reinicios: las da la base.
- Cada lectura hace 4 consultas pequeñas con GROUP BY, una vez cada 15 s.
- `estado_fuentes` solo guarda el ÚLTIMO estado. Un 429 que empieza y termina entre dos lecturas de
  Prometheus no se ve, y tampoco hay duración de cada vuelta del sondeo. Si hiciera falta, se añadiría la opción 1-C.
- Las series del agente con valores conocidos (resultado, capa, tokens y llamadas del modelo configurado,
  latencia total) se crean a 0 al arrancar la API. Si no, Prometheus no vería subir la primera consulta de cada
  tipo, y con pocas consultas por hora se nota (revisión en vivo, 2026-12-13).
- Que el sondeo esté parado no aparece en `ccf_fuente_caida` (se congela el último estado): se ve en
  `ccf_dato_antiguedad_segundos` > 120 s.

## Verificación (2026-12-13, en vivo con `ccf-todo` y la base real; Álvaro)
- Prometheus: el objetivo `ccf-api` sale UP y `ccf_trenes` devuelve los trenes por segmento y obsoleto.
- Grafana: la fuente de datos aprovisionada responde al Test ("Successfully queried the Prometheus API") y el
  panel muestra las dos familias en vivo: la fila Dato con datos desde el arranque y la fila Sistema con las
  consultas al chat (respondidas, rechazos por capa, latencia por nodo y llamadas al LLM).
- Al revisarlo apareció que el primer rechazo de cada capa no salía (contador que nace en 1). Se corrigió
  creando las series a 0 al arrancar. Tras reiniciar, `ccf_agente_rechazos_total` sale con sus 3 capas a 0 y el
  primer rechazo ya cuenta.
- La captura enseñó el p95 de la API en 10 s en rojo: `/consulta` (el agente, 30-90 s) entraba en el histograma
  de la API, cuyos cubos llegan a 10 s. Desde entonces `/consulta` cuenta en peticiones y errores, pero no en
  `ccf_api_latencia_segundos`. Su tiempo está en `ccf_agente_latencia_segundos` (la captura es de antes del arreglo).
- Captura del panel: [docs/img/panel_grafana_2026-12-13.png](../img/panel_grafana_2026-12-13.png).
- Tests: 899 rápidos en verde y ruff limpio. Un test comprueba que el panel solo cita métricas que existen.

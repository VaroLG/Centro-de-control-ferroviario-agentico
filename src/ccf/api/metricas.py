"""Métricas de la API para Prometheus: peticiones, latencias y errores (plan §4, primer paso de la fase 8).

Cómo funciona Prometheus ("pull"): la API NO envía nada. Expone en GET /metrics un texto con los valores
actuales de cada métrica y Prometheus lo pide cada pocos segundos, guarda la serie temporal, y Grafana
la dibuja. Ejemplo de lo que devuelve /metrics:

    ccf_api_peticiones_total{codigo="200",metodo="GET",ruta="/trenes"} 42.0
    ccf_api_latencia_segundos_bucket{le="0.05",metodo="GET",ruta="/trenes"} 40.0

Tipos de métrica usados:
- Counter (contador): solo sube. Prometheus calcula el ritmo con `rate(...)` (peticiones/s, errores/s).
- Histogram: reparte cada duración en "cubos" (≤ 5 ms, ≤ 10 ms...). De ahí salen los percentiles
  (p95 de latencia) con `histogram_quantile(...)` sin guardar cada petición.
- Gauge (indicador): sube y baja. Aquí, peticiones en curso.

Decisiones:
- Etiqueta `ruta` = PLANTILLA de la ruta ("/trenes/{tren_id}"), nunca la URL real ("/trenes/ld-13946-...").
  Cada combinación de etiquetas es una serie nueva en Prometheus: con la URL real habría una serie por
  tren y la base de Prometheus crecería sin fin ("explosión de cardinalidad").
- Errores: no hay métrica aparte; son las peticiones con `codigo` 4xx/5xx del contador.
- Un registro (CollectorRegistry) POR APP, no el global de prometheus_client: los tests crean varias apps
  y con el global la segunda fallaría ("métrica duplicada") y se mezclarían los recuentos.
- /metrics no se mide a sí misma: Prometheus la pide cada pocos segundos y solo añadiría ruido.
- Las del agente (ccf_agente_*, ccf_llm_*; diseno_agentes A14) se declaran aquí y las registra la ruta /consulta.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest

RUTA_METRICAS = "/metrics"
SIN_RUTA = "sin_ruta"  # peticiones a URLs que no existen (404 sin ruta): todas en una sola serie


class MetricasAPI:
    """Las métricas de una app y su registro."""

    def __init__(self) -> None:
        self.registro = CollectorRegistry()
        # Nombres según la convención de Prometheus: prefijo del sistema, unidad en el nombre y
        # `_total` en los contadores (la librería lo añade si falta).
        self.peticiones = Counter(
            "ccf_api_peticiones",
            "Peticiones HTTP atendidas por la API",
            ["metodo", "ruta", "codigo"],
            registry=self.registro,
        )
        self.latencia = Histogram(
            "ccf_api_latencia_segundos",
            "Tiempo de respuesta de la API, en segundos",
            ["metodo", "ruta"],
            registry=self.registro,
            # Cubos por defecto de Prometheus (5 ms ... 10 s): cubren de una lectura sencilla a una lenta.
        )
        self.en_curso = Gauge(
            "ccf_api_peticiones_en_curso",
            "Peticiones que la API está atendiendo ahora mismo",
            registry=self.registro,
        )
        # --- Agente (A14) ---
        self.agente_consultas = Counter(
            "ccf_agente_consultas", "Consultas al agente por resultado (respondida, rechazada, error)",
            ["resultado"], registry=self.registro,
        )
        self.agente_rechazos = Counter(
            "ccf_agente_rechazos", "Consultas rechazadas por capa (entrada, entender, validacion)",
            ["capa"], registry=self.registro,
        )
        self.agente_latencia = Histogram(
            "ccf_agente_latencia_segundos", "Duración de una consulta al agente (nodo=total) y de cada nodo del grafo",
            ["nodo"], registry=self.registro,
            # Un LLM tarda segundos, no milisegundos: los cubos por defecto (hasta 10 s) se quedarían cortos.
            buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 90, 120),
        )
        self.llm_tokens = Counter(
            "ccf_llm_tokens", "Tokens del modelo de lenguaje (tipo: entrada o salida)",
            ["tipo", "modelo"], registry=self.registro,
        )
        self.llm_llamadas = Counter(
            "ccf_llm_llamadas", "Llamadas al modelo de lenguaje (error: falló tras sus reintentos, 429 incluido)",
            ["modelo", "resultado"], registry=self.registro,
        )


def _plantilla_de_ruta(request: Request) -> str:
    """La plantilla de la ruta que atendió la petición. FastAPI la deja en `scope["route"]` al resolverla."""
    ruta = request.scope.get("route")
    return getattr(ruta, "path", SIN_RUTA)


def instalar_metricas(app: FastAPI) -> MetricasAPI:
    """Añade a `app` el middleware que mide cada petición y la ruta GET /metrics."""
    metricas = MetricasAPI()

    # Un middleware envuelve CADA petición: código antes de `call_next` (la ruta aún no se ha ejecutado) y
    # después (ya hay respuesta). Es el único sitio que ve todas las peticiones, también las fallidas.
    @app.middleware("http")
    async def medir(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if request.url.path == RUTA_METRICAS:
            return await call_next(request)

        metricas.en_curso.inc()
        inicio = time.perf_counter()  # reloj monótono: no salta si cambia la hora del sistema
        codigo = 500  # si la ruta lanza una excepción no capturada, el cliente recibirá un 500
        try:
            respuesta = await call_next(request)
            codigo = respuesta.status_code
            return respuesta
        finally:
            # `finally`: se ejecuta tanto si todo fue bien como si hubo excepción. La plantilla se lee
            # aquí, DESPUÉS de atender la petición, porque es entonces cuando FastAPI ya ha elegido la ruta.
            ruta = _plantilla_de_ruta(request)
            metricas.latencia.labels(request.method, ruta).observe(time.perf_counter() - inicio)
            metricas.peticiones.labels(request.method, ruta, str(codigo)).inc()
            metricas.en_curso.dec()

    @app.get(
        RUTA_METRICAS,
        tags=["salud"],
        summary="Métricas para Prometheus (formato de texto de Prometheus)",
        response_class=Response,
        responses={200: {"content": {CONTENT_TYPE_LATEST: {}}, "description": "Métricas en texto plano"}},
    )
    def exponer_metricas() -> Response:
        # generate_latest: vuelca todas las métricas del registro en el formato de texto de Prometheus.
        return Response(generate_latest(metricas.registro), media_type=CONTENT_TYPE_LATEST)

    return metricas

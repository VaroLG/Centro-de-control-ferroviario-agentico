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
- /consulta (el agente, 30-90 s) cuenta en peticiones y errores, pero NO en ccf_api_latencia_segundos: con
  cubos hasta 10 s, el p95 de la API marcaba 10 s en cuanto se usaba el chat y escondía una lectura lenta de
  verdad. Su tiempo lo mide ccf_agente_latencia_segundos, con cubos de LLM (revisión del panel, 2026-12-13).
- Las del agente (ccf_agente_*, ccf_llm_*; diseno_agentes A14) se declaran aquí y las registra la ruta /consulta.

Métricas del DATO (fase 8, ADR 0013): frescura, fuentes caídas, trenes y alertas.
- No las mide nadie al pasar: las CALCULA /metrics leyendo la base cada vez que Prometheus la pide. El sondeo ya
  guarda en `estado_fuentes` cómo le fue con cada endpoint; así no hace falta otro proceso ni otro puerto, y
  sobreviven a un reinicio de la API o del sondeo.
- Son indicadores (Gauge) que se vacían (`clear()`) y se rellenan en cada lectura: si un grupo deja de existir
  (ya no hay trenes obsoletos), su serie desaparece en vez de quedarse con el último valor.
- Caída = la ÚLTIMA petición a ese endpoint falló. No se mira cuánto hace del último OK porque cada endpoint
  tiene su ritmo (la flota cada 10 s, las estaciones cada 24 h). Que el sondeo esté PARADO lo dice
  `ccf_dato_antiguedad_segundos`, la misma antigüedad que /health (umbral de 120 s).
- Si la base falla, /metrics sigue respondiendo con las del sistema: un 500 las perdería justo cuando más falta
  hacen. Las del dato quedan vacías y la antigüedad, infinita.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from sqlalchemy import Connection
from sqlalchemy.exc import SQLAlchemyError

from ccf.api.dependencias import Ahora
from ccf.storage import tablas
from ccf.storage.repositorio import contar_por, leer_estado_fuentes, ultima_actualizacion

log = logging.getLogger(__name__)

RUTA_METRICAS = "/metrics"
SIN_RUTA = "sin_ruta"  # peticiones a URLs que no existen (404 sin ruta): todas en una sola serie
RUTAS_SIN_LATENCIA = {"/consulta"}  # su tiempo va en ccf_agente_latencia_segundos (ver arriba)
# Un endpoint sin actividad (ni OK ni error) en este tiempo ya no se pide (p. ej. /fleet?type=ld, sustituido por
# type=all el 2026-12-11) y no se publica. 25 h = el ritmo más lento del sondeo (estaciones, 24 h) + margen.
VIGENCIA_ENDPOINT = timedelta(hours=25)
# Valores conocidos de las etiquetas del agente, para crear sus series a 0 al arrancar (MetricasAPI.preparar_agente).
# Repetidos aquí porque la API no importa ccf.agentes (arranca sin el extra); un test los compara con MotivoRechazo.
RESULTADOS_CONSULTA = ("respondida", "rechazada", "error")
CAPAS_RECHAZO = ("entrada", "entender", "validacion")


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
        # --- Dato (fase 8, ADR 0013): se rellenan en cada lectura de /metrics (actualizar_metricas_del_dato) ---
        por_endpoint = ["fuente", "endpoint"]
        self.dato_antiguedad = Gauge(
            "ccf_dato_antiguedad_segundos", "Segundos desde el último dato bueno de cualquier fuente (como /health)",
            registry=self.registro,
        )
        self.fuente_antiguedad = Gauge(
            "ccf_fuente_antiguedad_segundos", "Segundos desde la última respuesta correcta de cada endpoint",
            por_endpoint, registry=self.registro,
        )
        self.fuente_caida = Gauge(
            "ccf_fuente_caida", "1 si la última petición a ese endpoint falló", por_endpoint, registry=self.registro,
        )
        self.fuente_latencia = Gauge(
            "ccf_fuente_latencia_segundos", "Duración de la última petición a cada endpoint", por_endpoint,
            registry=self.registro,
        )
        self.fuente_http_status = Gauge(
            "ccf_fuente_http_status", "Código HTTP de la última respuesta de cada endpoint (429 = cuota)",
            por_endpoint, registry=self.registro,
        )
        self.trenes = Gauge(
            "ccf_trenes", "Trenes en circulación (obsoleto: sin dato fiable reciente)", ["segmento", "obsoleto"],
            registry=self.registro,
        )
        self.alertas_activas = Gauge(
            "ccf_alertas_activas", "Alertas activas ahora", ["tipo", "severidad"], registry=self.registro,
        )
        # Gauge y no Counter: el valor lo dicta la base, no se suma aquí. Como la tabla nunca se borra, solo sube;
        # "alertas nuevas en la última hora" = delta(ccf_alertas_registradas[1h]) en Grafana.
        self.alertas_registradas = Gauge(
            "ccf_alertas_registradas", "Alertas registradas en total (activas y cerradas)", ["tipo"],
            registry=self.registro,
        )
        self.del_dato = (
            self.fuente_antiguedad, self.fuente_caida, self.fuente_latencia, self.fuente_http_status,
            self.trenes, self.alertas_activas, self.alertas_registradas,
        )
        # Dos lecturas de /metrics a la vez (Prometheus y alguien en el navegador) no deben mezclar el vaciado de
        # una con el relleno de la otra: las rutas `def` corren en hilos distintos.
        self.cerrojo = threading.Lock()

    def preparar_agente(self, modelo: str) -> None:
        """Crea a 0 las series del agente cuyos valores se conocen de antemano.

        Un contador que aparece por primera vez ya en 1 no "aumenta" para Prometheus (no hay un 0 anterior con el
        que comparar): increase() y rate() dan 0 y el panel pierde la primera consulta de cada tipo. Con `.labels()`
        sin `.inc()` la serie existe desde el arranque con valor 0.
        """
        for resultado in RESULTADOS_CONSULTA:
            self.agente_consultas.labels(resultado)
        for capa in CAPAS_RECHAZO:
            self.agente_rechazos.labels(capa)
        for tipo in ("entrada", "salida"):
            self.llm_tokens.labels(tipo, modelo)
        for resultado in ("ok", "error"):
            self.llm_llamadas.labels(modelo, resultado)
        # Limitación conocida: solo nodo="total"; los nodos del grafo (ccf.agentes.grafo) pierden su primera medida en el
        # p95 por nodo. Si molesta, exponer la lista de nodos del grafo y prepararlos aquí también.
        self.agente_latencia.labels("total")


def actualizar_metricas_del_dato(metricas: MetricasAPI, con: Connection, instante: datetime) -> None:
    """Rellena las métricas del dato con lo que hay ahora en la base."""
    ultima = ultima_actualizacion(con)
    # Sin ningún dato bueno, la antigüedad es infinita: un 0 se pintaría como "recién llegado".
    metricas.dato_antiguedad.set((instante - ultima).total_seconds() if ultima else math.inf)

    for e in leer_estado_fuentes(con):
        fechas = [f for f in (e.ultimo_ok, e.ultimo_error) if f is not None]
        if not fechas or instante - max(fechas) > VIGENCIA_ENDPOINT:
            continue  # endpoint retirado: no se pinta como fuente viva ni como caída
        etiquetas = (e.fuente, e.endpoint)
        ok = e.ultimo_ok
        metricas.fuente_antiguedad.labels(*etiquetas).set((instante - ok).total_seconds() if ok else math.inf)
        fallo_despues = e.ultimo_error is not None and (ok is None or e.ultimo_error > ok)
        metricas.fuente_caida.labels(*etiquetas).set(int(fallo_despues))
        if e.latencia_ms is not None:
            metricas.fuente_latencia.labels(*etiquetas).set(e.latencia_ms / 1000)
        if e.http_status is not None:
            metricas.fuente_http_status.labels(*etiquetas).set(e.http_status)

    for (segmento, obsoleto), n in contar_por(con, tablas.trenes, "segmento", "obsoleto").items():
        # SQLite devuelve el booleano como 0/1: bool() lo normaliza antes de escribirlo como etiqueta.
        metricas.trenes.labels(segmento, str(bool(obsoleto)).lower()).set(n)
    activas = contar_por(con, tablas.alertas, "tipo", "severidad", donde=tablas.alertas.c.activa)
    for (tipo, severidad), n in activas.items():
        metricas.alertas_activas.labels(tipo, severidad).set(n)
    for (tipo,), n in contar_por(con, tablas.alertas, "tipo").items():
        metricas.alertas_registradas.labels(tipo).set(n)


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
            if ruta not in RUTAS_SIN_LATENCIA:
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
    def exponer_metricas(request: Request, instante: Ahora) -> Response:
        # La conexión se abre aquí (no con la dependencia `Conexion`): si la base falla al conectar, se captura
        # igual y se responden las métricas del sistema.
        with metricas.cerrojo:
            for metrica in metricas.del_dato:
                metrica.clear()
            try:
                with request.app.state.motor.connect() as con:
                    actualizar_metricas_del_dato(metricas, con, instante)
            except SQLAlchemyError:
                log.warning("métricas del dato no disponibles: la base no responde", exc_info=True)
                for metrica in metricas.del_dato:  # nada a medias de la lectura fallida
                    metrica.clear()
                metricas.dato_antiguedad.set(math.inf)
            # generate_latest: vuelca todas las métricas del registro en el formato de texto de Prometheus.
            return Response(generate_latest(metricas.registro), media_type=CONTENT_TYPE_LATEST)

    return metricas

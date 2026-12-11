# 0008 — Diseño de la API (FastAPI)
Fecha: 2026-12-03 · Estado: aceptada

## Contexto
La UI (fase 5) y los agentes (fase 7) solo consumen la API (ADR 0004). Hay que exponer el estado de la
red (trenes, estaciones, incidencias), las alertas de la fase 3 (activas e histórico) y los umbrales de
alerta, que el operador puede cambiar. El histórico de alertas crece rápido: 161 alertas en 36 min en la
prueba real (unas 6.000 al día).

## Opciones consideradas
1. **Qué devuelve**: A) los modelos de dominio tal cual, que es rápido pero ata la API al esquema interno,
   y la evidencia de `Alerta` sale sin sus campos calculados · B) esquemas propios de respuesta, con algo
   más de código pero un contrato estable y un `/docs` limpio.
2. **Alertas**: A) un recurso `/alertas` con filtros · B) dos rutas, `/alertas/activas` y `/alertas/historico`.
3. **Escritura (PUT umbrales)**: A) abierta, porque la API solo escucha en localhost · B) protegida con la
   clave `X-API-Key` del `.env`.
4. **Paginación**: A) una lista sin más, con el total en la cabecera `X-Total-Count` · B) un sobre
   `{total, limit, offset, items}`.
5. **Código**: un router por recurso en `ccf/api/rutas/`, o todas las rutas en un solo archivo.

## Decisión
1-B, 2-A, 3-B, 4-B y un router por recurso.
- `ccf/api/esquemas.py`: esquemas `...Salida` (`from_attributes`, se construyen desde el dominio) y
  `...Entrada` (`extra="forbid"`). Se reutiliza la unión `Evidencia` del dominio, que ya es el "por qué"
  estructurado de cada alerta. No sale `Tren.retraso_registrado_min`, que es interno de la histéresis.
- Endpoints: `GET /trenes?segmento=&nucleo=&retraso_min=&codigo=&estacion=` (los dos últimos, fase 7),
  `GET /trenes/{id}` (con lo que dice cada fuente), `GET /trenes/{id}/eventos?desde=` (historial; fase 7; 404
  solo si ni eventos ni tren), `GET /estaciones?cercanias=&q=`, `GET /incidencias?estado=&segmento=&nucleo=`,
  `GET /cancelaciones?codigo=&vigentes=` (2026-12-11: las de Renfe Data, que el agente no podía leer),
  `GET /alertas?estado=&segmento=&nucleo=&tipo=&severidad_min=&desde=&hasta=&limit=&offset=`,
  `GET /alertas/{id}`, `GET /umbrales`, `PUT /umbrales/{segmento}` y `GET /health`.
- `estado` = `activas` (por defecto) | `cerradas` | `todas`, igual en alertas e incidencias.
- `desde`/`hasta`: alertas que se solapan con el intervalo; las horas sin zona dan 422.
  `severidad_min` mira la severidad actual. Orden: `primera_vez` desc + id; `limit` de 1 a 500.
- Clave: `CCF_API_KEY`. Sin clave configurada, la escritura da 503 (se falla "cerrado"). Una clave
  incorrecta da 401. La comparación se hace en tiempo constante.
- `/health` responde 200 mientras la base responda, y el `estado` puede ser ok, sin_datos o
  datos_antiguos (más de 120 s sin datos). Da 503 solo si la base falla.
- Endpoints `def` síncronos (SQLAlchemy Core es síncrono) y una conexión por petición vía `Depends`, que
  lee en una sola transacción. El motor se crea en el `lifespan` y la app con la fábrica `crear_app(motor)`.
- Rutas sin prefijo de versión. Se arranca con `uv run ccf-api`, que carga `.env` y comprueba la migración.

## Consecuencias
- Cambiar un campo del dominio no rompe la API: hay que tocar `esquemas.py` a propósito.
- Las lecturas nuevas viven en `storage/repositorio.py`, que sigue siendo la única puerta a la base.
- El PUT de umbrales se aplica en la siguiente vuelta del sondeo (≤ 10 s), sin reiniciar nada.
- Métricas (decidido 2026-12-03: Prometheus + Grafana, sin log por petición): `ccf/api/metricas.py`, un
  middleware que mide cada petición y `GET /metrics`, que lee Prometheus (fase 8). Métricas: `ccf_api_peticiones_total`
  {metodo, ruta, codigo} (los errores son los códigos 4xx/5xx), `ccf_api_latencia_segundos` (histograma) y
  `ccf_api_peticiones_en_curso`. La etiqueta `ruta` es la plantilla (`/trenes/{tren_id}`) para no crear
  una serie por tren. Hay un registro por app (los tests crean varias) y `/metrics` no se mide a sí misma.

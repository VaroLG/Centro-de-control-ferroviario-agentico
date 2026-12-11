"""Esquemas de la API: lo que ENTRA y lo que SALE por HTTP (ADR 0008, decisión 1-B).

¿Por qué no devolver los modelos de dominio (`Tren`, `Alerta`...) tal cual?
- Contrato estable: el dominio puede cambiar (un campo interno nuevo, un renombrado) sin romper a la UI
  ni a los agentes. Si algo cambia aquí, es un cambio de la API y se ve en el diff de este archivo.
- Se elige qué se publica: `Tren.retraso_registrado_min` es contabilidad interna de la histéresis y no sale.
- La evidencia de una `Alerta` sale COMPLETA (con `distancia_km`, `velocidad_aparente_kmh`...): el modelo
  de dominio la guarda sin esos campos calculados para poder volver a leer la fila de la base.
- La documentación OpenAPI (/docs) describe exactamente lo que devuelve la API, no la tabla.

Cómo se construyen: `TrenSalida.model_validate(tren)` lee los ATRIBUTOS del objeto de dominio
(`from_attributes=True`) e ignora los que el esquema no declara. Así no hay que copiar campo a campo.

Convenciones:
- Salida (`...Salida`): `extra="ignore"` (lo de por defecto) y `from_attributes=True`.
- Entrada (`...Entrada`): `extra="forbid"`: un campo desconocido en el JSON (p. ej. una errata
  "avisomin") es un error 422, no algo que se ignora en silencio.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

# La evidencia se REUTILIZA del dominio: es justo el "por qué" estructurado de cada alerta, pensado
# para la UI y para el agente (fase 7). Duplicar sus seis modelos aquí no aportaría nada.
from ccf.detection.modelos import Evidencia, Severidad
from ccf.processing.modelos import Fuente, Segmento

# Mismos valores que el campo `tipo` de las evidencias (test: test_api_esquemas.py lo comprueba).
# Se declaran aquí como Literal para que /docs muestre un desplegable con los tipos válidos.
TipoAlerta = Literal["retraso", "corredor", "incidencia", "perdida_seguimiento", "fallo_fuente", "salto_posicion"]


class EsquemaSalida(BaseModel):
    """Base de todo lo que devuelve la API."""

    model_config = ConfigDict(from_attributes=True)


# =====================================================================================
# Trenes
# =====================================================================================


class TrenSalida(EsquemaSalida):
    """Estado actual de un tren en circulación (una fila de `trenes`, sin campos internos)."""

    id: str = Field(description="'{segmento}-{codigo_tren}-{fecha_salida}', p. ej. 'ld-13946-2026-12-02'")
    codigo_tren: str
    segmento: Segmento
    fecha_salida: date = Field(description="Día (hora de Madrid) de salida desde el origen")
    trip_id: str | None = None
    operador: str | None = None
    producto: str
    categoria: str | None = None
    linea: str | None = None
    nucleo: str | None = None
    origen_codigo: str
    origen_nombre: str | None = None
    destino_codigo: str | None = None
    destino_nombre: str | None = None
    ultima_estacion_codigo: str | None = None
    proxima_estacion_codigo: str | None = None
    proxima_estacion_nombre: str | None = None
    proxima_llegada: datetime | None = None
    anden_proximo: str | None = None
    lat: float
    lon: float
    velocidad_kmh: int | None = None
    rumbo: int | None = None
    posicion_estimada: bool
    posicion_horario: bool = Field(description="True = posición sacada del horario, no de tiempo real")
    precision_m: int | None = None
    retraso_min: int | None = Field(None, description="Minutos de retraso; negativo = adelanto")
    retraso_proyectado_min: int | None = None
    accesible: bool | None = None
    material: list[str]
    obsoleto: bool
    dato_incompleto: bool
    visto_por_ultima_vez: datetime | None = None
    en_marcha: bool | None = None
    ts_posicion: datetime
    ts_fuente: datetime
    ts_ingesta: datetime
    fuente: Fuente = Field(description="Fuente elegida en la consolidación")


class ObservacionSalida(EsquemaSalida):
    """Lo último que dijo UNA fuente sobre el tren (para comparar fuentes)."""

    fuente: Fuente
    retraso_min: int | None = None
    lat: float | None = None
    lon: float | None = None
    posicion_estimada: bool | None = None
    ts_fuente: datetime
    ts_ingesta: datetime


class TrenDetalle(TrenSalida):
    """Un tren con lo que dice cada fuente por separado."""

    observaciones: list[ObservacionSalida]


class ParadaRecorridoSalida(EsquemaSalida):
    """Una parada del recorrido de un tren LD, marcada con lo que se deduce de su estado actual (processing/recorrido)."""

    orden: int = Field(description="1 = origen")
    estacion_codigo: str
    estacion_nombre: str
    tipo_parada: str | None = None
    llegada_prevista: datetime | None = Field(None, description="Vacía en el origen")
    salida_prevista: datetime | None = Field(None, description="Vacía en el destino")
    pasada: bool = Field(description="Va antes de la próxima estación del tren (sin próxima: terminó, todas pasadas)")
    hora_aprox: datetime | None = Field(
        None, description="Salida prevista (llegada en el destino) + retraso ACTUAL: de paso si `pasada`; si no, estimada"
    )


class PasoSalida(EsquemaSalida):
    """Un tren que ya pasó por una estación (GET /estaciones/{codigo}/pasados)."""

    tren: TrenSalida
    hora_paso: datetime | None = Field(
        None, description="Aproximada (prevista + retraso actual); vacía si el tren no tiene recorrido (Cercanías)"
    )


class EventoRetrasoSalida(EsquemaSalida):
    """Un hito del historial de un tren (lo usa la herramienta `historial_tren` del agente, A5).

    Sin `id`: es el autoincremental de la base, no dice nada a quien consulta.
    """

    tren_id: str
    codigo_tren: str
    segmento: Segmento
    producto: str | None = None
    linea: str | None = None
    tipo: Literal["aparece", "cambio_retraso", "desaparece"]
    ts: datetime
    retraso_anterior_min: int | None = None
    retraso_min: int | None = None
    ultima_estacion_codigo: str | None = None
    proxima_estacion_codigo: str | None = None
    lat: float | None = None
    lon: float | None = None
    # Solo en "desaparece": contexto para distinguir "llegó a destino" de "se perdió la señal".
    motivo: Literal["llego_a_destino", "sin_senal"] | None = None
    en_marcha: bool | None = None
    velocidad_kmh: int | None = None
    visto_por_ultima_vez: datetime | None = None
    simultaneos: int | None = None


# =====================================================================================
# Estaciones e incidencias
# =====================================================================================


class EstacionSalida(EsquemaSalida):
    codigo: str = Field(description="Código de 5 dígitos, p. ej. '04040'")
    nombre: str
    lat: float
    lon: float
    ciudad: str | None = None
    provincia: str | None = None
    es_cercanias: bool
    tipo: str | None = None
    nivel_servicio: int | None = Field(None, description="Importancia según Radar: 1 = principal; vacío = solo Cercanías")
    accesibilidad: int | None = Field(None, description="Escala de la fuente: 0-2")
    complejo: str | None = Field(None, description="Complejo al que pertenece (p. ej. 'Atocha': Cercanías + Alta Velocidad)")


class EstacionAfectadaSalida(EsquemaSalida):
    nombre: str
    lat: float | None = None
    lon: float | None = None
    codigo: str | None = Field(None, description="None si no se encontró en el catálogo")


class CancelacionSalida(EsquemaSalida):
    """Un tren que Renfe Data publica como cancelado. En LD la fecha del trip_id no es la del tren: si el tren
    circula, la cancelación puede ser de otro día o parcial."""

    trip_id: str
    segmento: Segmento
    fecha_salida: date = Field(description="Día (Madrid) en que se vio en el feed, no necesariamente el del tren")
    codigo_tren: str | None = Field(None, description="Vacío en Cercanías si no se cruzó con un tren de Radar")
    tren_id: str | None = None
    primera_vez_vista: datetime
    ts_fuente: datetime
    vigente: bool = Field(description="Sigue apareciendo en el feed de Renfe")


class IncidenciaSalida(EsquemaSalida):
    id: str
    fuente_original: str = Field(description="Atribución: 'ADIF', 'Renfe Cercanías'...")
    titulo: str
    texto: str
    nivel: Literal["info", "aviso", "afecta"]
    severidad: int | None = None
    es_obra: bool | None = None
    segmento: Segmento
    nucleo: str | None = None
    lineas: list[str]
    estaciones: list[EstacionAfectadaSalida]
    trenes: list[str] = Field(description="Códigos de tren afectados")
    inicio: datetime | None = None
    fin: datetime | None = None
    primera_vez_vista: datetime
    activa: bool
    causa: str | None = None
    efecto: str | None = None
    url: str | None = None
    ts_fuente: datetime
    ts_ingesta: datetime


# =====================================================================================
# Alertas
# =====================================================================================


class AlertaSalida(EsquemaSalida):
    """Una anomalía detectada (fase 3) con su evidencia completa."""

    id: str
    tipo: TipoAlerta
    clave: str = Field(description="Qué afecta: un tren, un corredor, una incidencia...")
    activa: bool
    severidad: Severidad = Field(description="La de ahora (o la que tenía al cerrarse)")
    severidad_max: Severidad = Field(description="La peor que llegó a tener")
    titulo: str
    segmento: Segmento | None = Field(None, description="None si afecta a los dos segmentos")
    nucleo: str | None = None
    trenes: list[str] = Field(description="Ids de tren afectados")
    estaciones: list[str]
    # Unión discriminada por `tipo`: en /docs aparece cada variante con sus campos.
    evidencia: Evidencia
    primera_vez: datetime
    ultima_vez: datetime
    cerrada_en: datetime | None = None


# TypeVar: "un tipo cualquiera, que se fija al usarlo". Pagina[AlertaSalida] es una página de alertas.
T = TypeVar("T")


class Pagina(BaseModel, Generic[T]):
    """Sobre de paginación (ADR 0008, decisión 4-B): la página pedida + cuántas hay en total."""

    total: int = Field(description="Cuántos elementos cumplen los filtros (todas las páginas)")
    limit: int
    offset: int
    items: list[T]


# =====================================================================================
# Umbrales de alerta
# =====================================================================================

LIMITE_UMBRAL_MIN = 1440  # 24 h: un umbral mayor no tiene sentido y casi seguro es una errata


class UmbralesSalida(EsquemaSalida):
    segmento: Segmento
    aviso_min: int
    grave_min: int
    actualizado: datetime | None = Field(None, description="Cuándo se cambió; None = valores por defecto")

    # @computed_field: sale en el JSON y en /docs, pero se deduce de `actualizado` (no puede contradecirlo).
    @computed_field
    @property
    def por_defecto(self) -> bool:
        return self.actualizado is None


class UmbralesEntrada(BaseModel):
    """Cuerpo de PUT /umbrales/{segmento}. `actualizado` no se pide: lo pone el servidor."""

    model_config = ConfigDict(
        extra="forbid",
        # Ejemplo que /docs rellena al pulsar "Try it out".
        json_schema_extra={"examples": [{"aviso_min": 30, "grave_min": 60}]},
    )

    aviso_min: int = Field(ge=1, le=LIMITE_UMBRAL_MIN, description="Minutos a partir de los que se avisa")
    grave_min: int = Field(ge=1, le=LIMITE_UMBRAL_MIN, description="Minutos a partir de los que es grave")

    @model_validator(mode="after")
    def _grave_por_encima_de_aviso(self) -> UmbralesEntrada:
        # La misma regla que UmbralesAlerta y que el CHECK de la tabla, comprobada ANTES de tocar la base:
        # así el cliente recibe un 422 claro en vez de un 500 por la restricción de la base.
        if self.grave_min <= self.aviso_min:
            raise ValueError("grave_min debe ser mayor que aviso_min")
        return self


# =====================================================================================
# Agente (fase 7, diseno_agentes A11): POST /consulta y GET /conversaciones/{id}
# =====================================================================================
# Reflejan los modelos de ccf.agentes.modelos sin importarlos: la API arranca aunque no esté el extra `agentes`
# (langchain), y entonces /consulta responde 503.


class ConsultaEntrada(BaseModel):
    """Cuerpo de POST /consulta."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,  # "   " → "" → falla min_length: una pregunta solo de espacios es un 422
        json_schema_extra={"examples": [{"pregunta": "¿Cómo va el tren 622?"}]},
    )

    # 4.000 es el tope del contrato HTTP; el agente responde con un mensaje amable por encima de 1.000 (filtro, A6).
    pregunta: str = Field(min_length=1, max_length=4000, description="Pregunta en lenguaje natural")
    conversacion_id: str | None = Field(
        None, max_length=64, description="Conversación a continuar; sin él se empieza una nueva"
    )


class CitaSalida(EsquemaSalida):
    """Fragmento de la normativa citado como [F…]. La URL la pone el código, nunca el LLM (A7)."""

    marca: str
    doc: str
    titulo_doc: str
    seccion: str
    url_origen: str
    vigente: bool = Field(description="False si el fragmento está derogado")


class FuenteSalida(EsquemaSalida):
    """Dato de la red citado como [D…]: qué herramienta lo trajo, de qué fuente y de cuándo es."""

    marca: str
    herramienta: str
    fuente: str | None = None
    hora: datetime | None = None


class ConsultaSalida(EsquemaSalida):
    """Respuesta de POST /consulta."""

    conversacion_id: str
    respuesta: str
    citas: list[CitaSalida]
    fuentes: list[FuenteSalida]
    herramientas_usadas: list[str]
    rechazada: bool
    motivo: Literal["entrada", "entender", "validacion", "error"] | None = Field(
        description="Paso que la rechazó: filtro de entrada, clasificación, validador de citas o fallo técnico"
    )
    proveedor: str
    modelo: str
    latencia_ms: int
    tokens_entrada: int
    tokens_salida: int


class TurnoSalida(EsquemaSalida):
    pregunta: str
    respuesta: ConsultaSalida


class ConversacionSalida(BaseModel):
    """Respuesta de GET /conversaciones/{id}: los turnos guardados, para repintar el chat."""

    conversacion_id: str
    turnos: list[TurnoSalida]


# =====================================================================================
# Salud
# =====================================================================================


class Salud(BaseModel):
    """Respuesta de /health."""

    estado: Literal["ok", "sin_datos", "datos_antiguos", "error"] = Field(
        description=(
            "ok: base accesible y datos recientes · sin_datos: el sondeo nunca ha escrito · "
            "datos_antiguos: hace demasiado que no llega nada · error: la base no responde (HTTP 503)"
        )
    )
    ultima_actualizacion: datetime | None = Field(None, description="Último dato bueno de alguna fuente")
    antiguedad_s: float | None = Field(None, description="Segundos desde la última actualización")

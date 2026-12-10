"""Modelos de DOMINIO: el esquema común del proyecto, en español (capa 2 de 2).

Referencia campo a campo: docs/esquema_datos.md.

Diferencia con los modelos de fuente (`ingestion/modelos_fuente.py`):
- Aquellos reflejan cada API tal cual; estos son NUESTRO formato, igual venga de donde venga el dato.
- Estos modelos SÍ aplican las convenciones del proyecto mediante validadores, para que se cumplan
  siempre, se construyan desde la fuente que sea (o desde un test):
    * horas siempre en UTC y con zona  -> tipo `HoraUTC`
    * códigos de estación de 5 dígitos -> tipo `CodigoEstacion` (4040 -> "04040")
    * operador con un nombre canónico  -> tipo `Operador` ("RENFE" -> "Renfe")
- Lo que NO hacen: mapear campos de una API ni combinar fuentes. Eso son las funciones de
  normalización de `processing/` (siguiente paso).

Las tablas de `storage/` (SQLAlchemy) se construirán a partir de estos modelos.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal, TypeVar

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    computed_field,
    model_validator,
)

# =====================================================================================
# Tipos reutilizables con validación incluida
# =====================================================================================
# `Annotated[tipo, validador]` crea un tipo nuevo que lleva su validación pegada. Se define una vez
# y se usa en todos los campos que lo necesiten: la regla vive en un único sitio.
#   - BeforeValidator: se ejecuta ANTES de que Pydantic compruebe el tipo (puede recibir un int).
#   - AfterValidator:  se ejecuta DESPUÉS (recibe ya un valor del tipo correcto).


def _a_utc(valor: datetime) -> datetime:
    """Convierte una hora con zona a UTC. 10:07+01:00 -> 09:07+00:00 (es el mismo instante)."""
    return valor.astimezone(UTC)


# AwareDatetime rechaza horas sin zona ("2026-12-02T10:00:00"): ¿Madrid o UTC? No adivinamos.
HoraUTC = Annotated[AwareDatetime, AfterValidator(_a_utc)]


def _normalizar_codigo_estacion(valor: object) -> object:
    """Unifica los códigos de estación a texto de 5 dígitos.

    El catálogo de Radar los da como número (4040) y la flota como texto ("05000").
    Si se guardaran tal cual, "4040" y "04040" serían estaciones distintas al cruzar tablas.
    """
    if isinstance(valor, bool):  # bool es subclase de int en Python: True no es un código
        # ValueError (no TypeError) a propósito: Pydantic solo convierte ValueError en un
        # ValidationError con mensaje claro; un TypeError se escaparía como fallo del programa.
        raise ValueError("un código de estación no puede ser booleano")  # noqa: TRY004
    if isinstance(valor, int):
        valor = str(valor)
    if isinstance(valor, str):
        valor = valor.strip()
        if not valor.isdigit() or len(valor) > 5:
            raise ValueError(f"código de estación no válido: {valor!r} (se esperan hasta 5 dígitos)")
        return valor.zfill(5)  # rellena con ceros a la izquierda: "4040" -> "04040"
    return valor  # otro tipo: que lo rechace la validación de str


CodigoEstacion = Annotated[str, BeforeValidator(_normalizar_codigo_estacion)]

# Nombres canónicos de operador. Las claves van en minúsculas para comparar sin importar mayúsculas.
_OPERADORES = {"renfe": "Renfe", "iryo": "Iryo", "ouigo": "Ouigo"}


def _normalizar_operador(valor: str) -> str:
    """'RENFE' y 'Renfe' -> 'Renfe'. Un operador desconocido se deja tal cual (sin espacios extra)."""
    limpio = valor.strip()
    return _OPERADORES.get(limpio.lower(), limpio)


Operador = Annotated[str, AfterValidator(_normalizar_operador)]

# Literal = solo admite esos valores exactos. Un error de escritura ("cercania") falla al validar.
Segmento = Literal["ld", "cercanias"]
Fuente = Literal["radar", "trenalia"]  # ampliable: añadir aquí una fuente nueva
Latitud = Annotated[float, Field(ge=-90, le=90)]
Longitud = Annotated[float, Field(ge=-180, le=180)]


class ModeloDominio(BaseModel):
    """Base común de los modelos de dominio."""

    model_config = ConfigDict(
        # Al revés que en los modelos de fuente: aquí los construimos nosotros, así que un campo
        # desconocido es un error NUESTRO (p. ej. una errata "retraso_mins") y debe avisar.
        extra="forbid",
        # Valida también al modificar un campo (tren.lat = 200 -> error), no solo al crear el objeto.
        validate_assignment=True,
    )


M = TypeVar("M", bound=BaseModel)


def copiar_validado(base: M, cambios: dict[str, Any]) -> M:
    """Copia de `base` con `cambios`, VALIDADA de nuevo (la única del proyecto: auditoría 2026-12-09, punto 6).

    `model_copy(update=...)` no valida: un valor erróneo pasaría sin aviso. Se excluyen TODOS los campos
    calculados (se recalculan solos): con extra="forbid", uno que se colara haría fallar la copia.
    """
    return type(base).model_validate({**base.model_dump(exclude=set(type(base).model_computed_fields)), **cambios})


# =====================================================================================
# 1 · Tren — estado actual (tabla `trenes`)
# =====================================================================================


class Tren(ModeloDominio):
    """Estado actual de un tren en circulación. Una fila por tren; se sobrescribe en cada sondeo."""

    codigo_tren: str = Field(min_length=1)  # clave de unión entre fuentes
    segmento: Segmento
    fecha_salida: date  # día (hora de Madrid) de salida desde el origen
    trip_id: str | None = None  # solo Cercanías
    operador: Operador | None = None
    producto: str
    categoria: str | None = None
    linea: str | None = None
    nucleo: str | None = None
    origen_codigo: CodigoEstacion
    origen_nombre: str | None = None  # a veces falta: se rellena con el catálogo de estaciones
    # Opcional: en Cercanías llega a veces vacío ("") y sin nombre (~1 de cada 300 trenes).
    destino_codigo: CodigoEstacion | None = None
    destino_nombre: str | None = None
    ultima_estacion_codigo: CodigoEstacion | None = None
    proxima_estacion_codigo: CodigoEstacion | None = None
    proxima_estacion_nombre: str | None = None
    proxima_llegada: HoraUTC | None = None
    anden_proximo: str | None = None
    lat: Latitud
    lon: Longitud
    velocidad_kmh: int | None = Field(default=None, ge=0)
    rumbo: int | None = Field(default=None, ge=0, le=360)
    posicion_estimada: bool
    # True = no hay tiempo real: la posición sale del horario (Trenalia `live: false`).
    # Medido 2026-12-02: a una mediana de 49 km de la real. La UI la dibuja con un icono propio.
    posicion_horario: bool = False
    precision_m: int | None = Field(default=None, ge=0)
    retraso_min: int | None = None  # puede ser negativo (adelanto)
    # Último retraso escrito en el histórico (eventos_retraso): referencia de la histéresis de 2 min
    # (processing/eventos.py, notebook 02 §13). Puede diferir de retraso_min en ±1 min.
    retraso_registrado_min: int | None = None
    retraso_proyectado_min: int | None = None
    accesible: bool | None = None
    material: list[str] = Field(default_factory=list)
    obsoleto: bool
    # True si en la última instantánea este tren llegó mal formado y se descartó: la fila conserva
    # el último dato bueno y la UI lo marca. Vuelve a False en cuanto llega bien otra vez.
    dato_incompleto: bool = False
    # Último momento en que ALGUNA fuente daba el tren por vivo: Radar, Trenalia en tiempo real o su
    # viaje en servicio en Renfe Data. Lo usa la regla para darlo por desaparecido (desaparicion.py).
    visto_por_ultima_vez: HoraUTC | None = None
    # ¿Se movía en la última actualización? None = no se puede saber. Si desaparece estando en
    # marcha a mitad de trayecto es una pérdida de seguimiento sospechosa (alertas, fase 3).
    en_marcha: bool | None = None
    ts_posicion: HoraUTC
    ts_fuente: HoraUTC
    ts_ingesta: HoraUTC
    fuente: Fuente  # fuente elegida en la consolidación

    # @computed_field: se calcula a partir de otros campos, no se pasa al construir.
    # Así el id NUNCA puede contradecir al código, al segmento o a la fecha.
    # Aparece en model_dump() como un campo más (y así se guardará en la tabla).
    @computed_field
    @property
    def id(self) -> str:
        """'{segmento}-{codigo_tren}-{fecha_salida}', p. ej. 'ld-13946-2026-12-02'."""
        return f"{self.segmento}-{self.codigo_tren}-{self.fecha_salida.isoformat()}"


# =====================================================================================
# 1b · ObservacionFuente — último dato de cada fuente para cada tren (tabla `observaciones_fuente`)
# =====================================================================================


class ObservacionFuente(ModeloDominio):
    """Lo último que dijo una fuente sobre un tren. Clave: (tren_id, fuente)."""

    tren_id: str
    fuente: Fuente
    retraso_min: int | None = None
    lat: Latitud | None = None
    lon: Longitud | None = None
    posicion_estimada: bool | None = None
    ts_fuente: HoraUTC  # hora del dato SEGÚN ESA FUENTE: permite comparar fuentes con honestidad
    ts_ingesta: HoraUTC


# =====================================================================================
# 1c · ParadaRecorrido — recorrido de un tren LD (tabla `paradas_recorrido`)
# =====================================================================================


class ParadaRecorrido(ModeloDominio):
    """Una parada del recorrido de un tren LD, de Radar `/trains/{id}/stops`. Clave: (tren_id, orden).

    Solo horas PREVISTAS (/stops se pide una vez por tren). Desde 2026-12-10 /stops trae también la hora real
    observada de las paradas ya pasadas (actualDeparture…); guardarla o pedirla al consultar se decide al usar el
    recorrido. Hora de paso aproximada = salida prevista + `Tren.retraso_min` (vivo).
    """

    tren_id: str
    orden: int = Field(ge=1)  # 1 = origen; "ya ha pasado por X" = X va antes de la próxima estación
    estacion_codigo: CodigoEstacion
    estacion_nombre: str
    tipo_parada: str | None = None  # tal cual lo da Radar (p. ej. "COMMERCIAL_STOP")
    llegada_prevista: HoraUTC | None = None  # el origen no tiene llegada (y algunos trenes no traen ninguna hora)
    salida_prevista: HoraUTC | None = None  # el destino no tiene salida


# =====================================================================================
# 2 · Estacion — catálogo (tabla `estaciones`)
# =====================================================================================


class Estacion(ModeloDominio):
    """Estación del catálogo (cambia poco; refresco diario)."""

    codigo: CodigoEstacion
    nombre: str
    lat: Latitud
    lon: Longitud
    ciudad: str | None = None
    provincia: str | None = None
    es_cercanias: bool
    tipo: str | None = None
    nivel_servicio: int | None = None
    accesibilidad: int | None = Field(default=None, ge=0, le=2)  # escala de la fuente (0-2)


# =====================================================================================
# 3 · Incidencia — avisos e incidencias (tabla `incidencias`)
# =====================================================================================


class EstacionAfectada(ModeloDominio):
    """Estación mencionada en una incidencia.

    Trenalia da nombre y coordenadas, no el código. El código se busca después en el catálogo
    por cercanía de coordenadas; si no se encuentra, queda en None (no se inventa).
    """

    nombre: str
    lat: Latitud | None = None
    lon: Longitud | None = None
    codigo: CodigoEstacion | None = None


class Incidencia(ModeloDominio):
    """Incidencia o aviso, unión de Trenalia /incidents y /service-alerts (mismo id)."""

    id: str
    fuente_original: str  # "Renfe Cercanías", "ADIF"... (atribución)
    titulo: str
    texto: str
    nivel: Literal["info", "aviso", "afecta"]
    severidad: int | None = Field(default=None, ge=0, le=3)
    es_obra: bool | None = None
    segmento: Segmento
    nucleo: str | None = None
    lineas: list[str] = Field(default_factory=list)
    estaciones: list[EstacionAfectada] = Field(default_factory=list)
    trenes: list[str] = Field(default_factory=list)  # codigo_tren afectados
    inicio: HoraUTC | None = None
    fin: HoraUTC | None = None
    primera_vez_vista: HoraUTC
    activa: bool
    causa: str | None = None
    efecto: str | None = None
    url: str | None = None
    ts_fuente: HoraUTC
    ts_ingesta: HoraUTC


# =====================================================================================
# 4 · EventoRetraso — histórico, solo se añaden filas (tabla `eventos_retraso`)
# =====================================================================================


class EventoRetraso(ModeloDominio):
    """Un tren aparece, cambia de retraso o desaparece. `desaparece` NO implica cancelación."""

    id: int | None = None  # lo asigna la base de datos (autoincremental) al insertar
    tren_id: str
    codigo_tren: str
    segmento: Segmento
    producto: str | None = None
    linea: str | None = None
    tipo: Literal["aparece", "cambio_retraso", "desaparece"]
    ts: HoraUTC
    retraso_anterior_min: int | None = None
    retraso_min: int | None = None
    ultima_estacion_codigo: CodigoEstacion | None = None
    proxima_estacion_codigo: CodigoEstacion | None = None
    lat: Latitud | None = None
    lon: Longitud | None = None

    # --- Contexto de una desaparición (solo tipo "desaparece"). Base de las alertas de pérdida de
    # seguimiento de la fase 3: con datos públicos casi siempre falla el DATO, no el tren (medido:
    # ~1/3 de las desapariciones vuelven), así que la alerta necesita contexto para no saltar en falso.
    motivo: Literal["llego_a_destino", "sin_senal"] | None = None
    en_marcha: bool | None = None  # ¿se movía en su última actualización?
    velocidad_kmh: int | None = Field(default=None, ge=0)  # última conocida
    visto_por_ultima_vez: HoraUTC | None = None
    # Trenes del mismo segmento y núcleo que dejaron de salir en la misma instantánea (incluido este).
    # Muchos a la vez -> fallo de la fuente; uno solo -> más sospechoso.
    simultaneos: int | None = Field(default=None, ge=1)

    # @model_validator(mode="after") revisa el objeto ya construido: sirve para reglas que
    # relacionan VARIOS campos (un validador de campo solo ve su propio campo).
    @model_validator(mode="after")
    def _cambio_requiere_dos_retrasos_distintos(self) -> EventoRetraso:
        if self.tipo == "cambio_retraso":
            if self.retraso_min is None or self.retraso_anterior_min is None:
                raise ValueError("un 'cambio_retraso' necesita retraso_anterior_min y retraso_min")
            if self.retraso_min == self.retraso_anterior_min:
                raise ValueError("un 'cambio_retraso' con el mismo retraso no es un cambio")
        return self

    @model_validator(mode="after")
    def _motivo_solo_en_desaparece(self) -> EventoRetraso:
        if self.tipo == "desaparece" and self.motivo is None:
            raise ValueError("un 'desaparece' necesita motivo (llego_a_destino o sin_senal)")
        if self.tipo != "desaparece" and self.motivo is not None:
            raise ValueError("motivo solo tiene sentido en un 'desaparece'")
        return self


# =====================================================================================
# 4b · Cancelacion — dato explícito de Renfe Data, nunca deducido (tabla `cancelaciones`)
# =====================================================================================


class Cancelacion(ModeloDominio):
    """Tren cancelado según Renfe Data (scheduleRelationship = CANCELED).

    - LD/MD: el trip_id lleva el código ("00194" + "1" + fecha interna) -> codigo_tren obligatorio.
      La fecha del trip_id NO es la del tren (notebooks/02 §6b): no se usa.
    - Cercanías: el trip_id no lleva fecha ("1035X20448C4b"). Se une con el Tren de Radar por
      trip_id; codigo_tren se rellena si ese cruce encuentra el tren.
    """

    trip_id: str  # tal cual llega de Renfe
    segmento: Segmento
    fecha_salida: date  # día (Madrid) del timestamp del feed, en LD y en Cercanías
    codigo_tren: str | None = None
    tren_id: str | None = None  # -> Tren.id si el tren está en nuestra base
    primera_vez_vista: HoraUTC
    ts_fuente: HoraUTC
    vigente: bool  # sigue apareciendo en el feed

    @computed_field
    @property
    def id(self) -> str:
        """Clave única por viaje y día: trip_id + fecha_salida, en los dos segmentos.

        Ni en Cercanías (sin fecha) ni en LD (fecha interna de Renfe, que se repite) basta el
        trip_id: el mismo trip_id puede volver otro día y no debe chocar.
        """
        return f"{self.trip_id}-{self.fecha_salida.isoformat()}"

    @model_validator(mode="after")
    def _ld_requiere_codigo(self) -> Cancelacion:
        if self.segmento == "ld" and not self.codigo_tren:
            raise ValueError("en LD/MD el codigo_tren sale del trip_id y es obligatorio")
        return self


# =====================================================================================
# 5 · EstadoFuente — salud de cada fuente (tabla `estado_fuentes`)
# =====================================================================================


class EstadoFuente(ModeloDominio):
    """Salud de un endpoint, actualizada en cada sondeo. Clave: (fuente, endpoint)."""

    fuente: str  # str y no `Fuente`: aquí también entra "renfe"
    endpoint: str  # p. ej. "/fleet?type=ld"
    ultimo_ok: HoraUTC | None = None
    ultimo_error: HoraUTC | None = None
    error: str | None = None
    http_status: int | None = Field(default=None, ge=100, le=599)  # incluye 304 y 429
    latencia_ms: int | None = Field(default=None, ge=0)
    desfase_s: float | None = None  # ahora - ts_fuente
    n_registros: int | None = Field(default=None, ge=0)
    n_descartados: int | None = Field(default=None, ge=0)  # elementos mal formados en el último sondeo
    etag: str | None = None
    version_api: str | None = None
    aviso_deprecacion: bool = False

"""Modelo de SALIDA de la detección de anomalías: la `Alerta` (fase 3).

Decisiones (2026-12-02, plan_fases.md §3):
- Una Alerta es un ESTADO con clave, no un evento: mientras el problema sigue, se actualiza la misma
  fila (ultima_vez, severidad...). Así no hay duplicados por diseño (mismo patrón que Incidencia).
- Si se cierra y el problema vuelve, es una alerta NUEVA: el id lleva la hora de inicio. El vaivén
  (abrir/cerrar/abrir) se frenará con un tiempo de gracia antes de cerrar, que se fijará con datos.
- La evidencia va TIPADA: un modelo por tipo de alerta, unidos en una "unión discriminada".
  Se valida como el resto del dominio y el agente (fase 7) la recibe estructurada.
- La clave ("qué afecta") la calcula la propia evidencia: el id no puede contradecir a los datos
  (el mismo truco que `Tren.id`).
- Severidad en 3 niveles con nombre. Los umbrales de cada nivel se deciden con datos (notebook 03).

Tipos de alerta: retraso, corredor, incidencia, pérdida de seguimiento, fallo de fuente y salto de posición.

Aquí viven también los datos de CONFIGURACIÓN de la detección (notebook 03 §2-3):
- `UmbralesAlerta`: minutos de aviso y grave por segmento, en el código y editables en caliente por la API (tabla `umbrales_alerta`).
- `ReferenciaRetraso`: "lo normal" de un tren en una estación, para saber si un retraso es inusual
  (tabla `referencia_retraso`, la rellena `uv run ccf-referencia`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import Field, computed_field, field_serializer, model_validator

from ccf.processing.modelos import (
    CodigoEstacion,
    Fuente,
    HoraUTC,
    Latitud,
    Longitud,
    ModeloDominio,
    Segmento,
)
from ccf.processing.normalizacion import distancia_m

Severidad = Literal["info", "aviso", "grave"]
# Orden de las severidades, para comparar ("¿es peor?") y quedarse con la máxima.
ORDEN_SEVERIDAD: dict[str, int] = {"info": 1, "aviso": 2, "grave": 3}
NivelReferencia = Literal["tren", "producto"]


# =====================================================================================
# Configuración de la detección: umbrales y referencia
# =====================================================================================


class UmbralesAlerta(ModeloDominio):
    """Minutos a partir de los cuales un retraso abre alerta, por segmento (tabla `umbrales_alerta`).

    Decisión (notebook 03 §3): los minutos MANDAN (son objetivos); el percentil solo matiza.
    Valen los de UMBRALES_POR_DEFECTO salvo que alguien los cambie con `PUT /umbrales` (con clave): esos se
    guardan en la tabla y mandan sobre los del código. El detector usa los vigentes en cada vuelta.
    """

    segmento: Segmento
    aviso_min: int = Field(ge=1)
    grave_min: int = Field(ge=1)
    actualizado: HoraUTC | None = None  # None = valor por defecto, nadie lo ha cambiado

    @model_validator(mode="after")
    def _grave_por_encima_de_aviso(self) -> UmbralesAlerta:
        if self.grave_min <= self.aviso_min:
            raise ValueError("grave_min debe ser mayor que aviso_min")
        return self


# Valores por defecto (notebook 03 §3, foto en hora punta): LD ~10 alertas activas a la vez (6 % de los
# trenes); Cercanías ~41 (14 %). Se usan mientras la tabla no tenga fila para ese segmento.
# PARA CAMBIARLOS DE FORMA PERMANENTE, aquí (y reconstruir/reiniciar el sondeo y la API). La UI solo los enseña.
UMBRALES_POR_DEFECTO: dict[str, UmbralesAlerta] = {
    "ld": UmbralesAlerta(segmento="ld", aviso_min=30, grave_min=60),
    "cercanias": UmbralesAlerta(segmento="cercanias", aviso_min=15, grave_min=30),
}


class ReferenciaRetraso(ModeloDominio):
    """Lo normal de un tren (o de un producto) en una estación: el p95 de su retraso en un mes.

    Clave: (nivel, clave, estacion_codigo). Dos niveles en la misma tabla:
    - nivel "tren":     clave = código del tren ("04086"). El código ya implica la hora de paso.
    - nivel "producto": clave = producto con el nombre de Trenalia ("AVE"). Respaldo si el tren no
      tiene datos suficientes en esa estación.
    Solo LD: el CSV de Trenalia no trae Cercanías (notebook 03 §1b).
    """

    nivel: NivelReferencia
    clave: str = Field(min_length=1)
    estacion_codigo: CodigoEstacion
    p95_min: float
    n: int = Field(ge=1)  # observaciones (días) con que se calculó
    mes: str = Field(pattern=r"^\d{4}-\d{2}$")  # CSV del que sale, p. ej. "2026-11"


# =====================================================================================
# Evidencias: los datos que justifican cada alerta (un modelo por tipo)
# =====================================================================================


class EvidenciaBase(ModeloDominio):
    """Lo común a todas las evidencias: saben decir QUÉ afecta (`clave`).

    `clave` es una propiedad normal (no un campo): no se guarda dos veces, se deduce de los datos.
    Cada subclase la redefine; si una se olvida, el NotImplementedError lo destapa en los tests.
    """

    @property
    def clave(self) -> str:
        raise NotImplementedError("cada evidencia debe definir su clave")


class EvidenciaPerdidaSeguimiento(EvidenciaBase):
    """Un tren deja de dar señal a mitad de trayecto. Sale de un `desaparece` con motivo `sin_senal`.

    Copia el contexto del evento (esquema_datos.md §4) para que la alerta se explique sola, sin
    tener que ir a buscar el evento. `evento_id` permite ir a buscarlo si hace falta.
    """

    # El campo `tipo` es el DISCRIMINADOR: al leer un JSON, Pydantic mira este valor para saber
    # qué clase construir. Con valor por defecto, quien crea la evidencia no tiene que escribirlo.
    tipo: Literal["perdida_seguimiento"] = "perdida_seguimiento"
    tren_id: str
    evento_id: int | None = None  # fila de eventos_retraso que la originó
    visto_por_ultima_vez: HoraUTC
    en_marcha: bool | None = None
    velocidad_kmh: int | None = Field(default=None, ge=0)
    # Trenes del mismo segmento y núcleo que cayeron a la vez (incluido este). 1 = cayó solo.
    simultaneos: int | None = Field(default=None, ge=1)
    ultima_estacion_codigo: CodigoEstacion | None = None
    proxima_estacion_codigo: CodigoEstacion | None = None
    lat: Latitud | None = None
    lon: Longitud | None = None

    @property
    def clave(self) -> str:
        return self.tren_id  # el tren_id ya lleva el día: 'cercanias-71891-2026-12-02'


class EvidenciaSaltoPosicion(EvidenciaBase):
    """Dos posiciones consecutivas de un tren imposibles de recorrer (notebook 02 §7d: > 420 km/h).

    Solo se guardan los HECHOS (dos posiciones y sus horas). Distancia y velocidad se calculan:
    así nunca pueden contradecir a las coordenadas.
    """

    tipo: Literal["salto_posicion"] = "salto_posicion"
    tren_id: str
    fuente: Fuente  # qué fuente dio las posiciones (el error es suyo, no del tren)
    ts_desde: HoraUTC
    lat_desde: Latitud
    lon_desde: Longitud
    ts_hasta: HoraUTC
    lat_hasta: Latitud
    lon_hasta: Longitud

    @computed_field
    @property
    def distancia_km(self) -> float:
        metros = distancia_m(self.lat_desde, self.lon_desde, self.lat_hasta, self.lon_hasta)
        return round(metros / 1000, 1)

    @computed_field
    @property
    def velocidad_aparente_kmh(self) -> int:
        horas = (self.ts_hasta - self.ts_desde).total_seconds() / 3600
        return round(self.distancia_km / horas)  # horas > 0: lo garantiza el validador de abajo

    @model_validator(mode="after")
    def _hasta_despues_de_desde(self) -> EvidenciaSaltoPosicion:
        if self.ts_hasta <= self.ts_desde:
            raise ValueError("ts_hasta debe ser posterior a ts_desde")
        return self

    @property
    def clave(self) -> str:
        # Un tren que salta una y otra vez (el 04086 del notebook) es UNA alerta que se actualiza.
        return self.tren_id


class EvidenciaRetraso(EvidenciaBase):
    """Un tren supera el umbral de aviso o grave, o va con un retraso inusual para él.

    Guarda los UMBRALES con que se evaluó: si el operador los cambia después, la alerta sigue
    explicando por qué saltó (decisión de la fase 3: umbrales configurables).
    """

    tipo: Literal["retraso"] = "retraso"
    tren_id: str
    retraso_min: int
    proxima_estacion_codigo: CodigoEstacion | None = None
    ts: HoraUTC  # hora del dato (ts_fuente del tren)
    aviso_min: int = Field(ge=1)
    grave_min: int = Field(ge=1)
    # "Inusual": retraso > max(p95 + 5, 10) min según la referencia (notebook 03 §2). Sube un nivel.
    inusual: bool = False
    referencia_nivel: NivelReferencia | None = None  # None = no había referencia
    referencia_p95_min: float | None = None
    referencia_mes: str | None = None

    @model_validator(mode="after")
    def _inusual_necesita_referencia(self) -> EvidenciaRetraso:
        con_referencia = self.referencia_nivel is not None
        if con_referencia != (self.referencia_p95_min is not None):
            raise ValueError("referencia_nivel y referencia_p95_min van juntos")
        if self.inusual and not con_referencia:
            raise ValueError("un retraso inusual necesita la referencia con que se comparó")
        return self

    @property
    def clave(self) -> str:
        return self.tren_id  # una alerta de retraso por tren: la severidad sube o baja en la misma


class EvidenciaFalloFuente(EvidenciaBase):
    """Muchos trenes dejan de verse a la vez: falla el DATO, no los trenes (notebook 03 §5).

    Dos motivos:
    - "caida_nucleo": varios trenes sin señal del mismo segmento y núcleo en la misma instantánea.
    - "hueco_sondeo": NOSOTROS no mirábamos (ccf-sondeo parado): los trenes que terminaron mientras
      tanto aparecen como desaparecidos de golpe al volver. Severidad info.
    En los dos casos sustituye a las N alertas de pérdida de seguimiento, que serían falsas.
    """

    tipo: Literal["fallo_fuente"] = "fallo_fuente"
    motivo: Literal["caida_nucleo", "hueco_sondeo"]
    segmento: Segmento
    nucleo: str | None = None
    ts: HoraUTC  # vuelta en la que se detectó
    trenes_caidos: list[str] = Field(min_length=1)  # Tren.id
    minutos_sin_mirar: float | None = Field(default=None, ge=0)  # solo hueco_sondeo

    @property
    def clave(self) -> str:
        # Una por motivo, segmento y núcleo: 'caida_nucleo-cercanias-Madrid'.
        return f"{self.motivo}-{self.segmento}-{self.nucleo or 'todos'}"


class TrenRetrasado(ModeloDominio):
    """Un tren y su retraso en el momento de la detección (parte de una evidencia)."""

    tren_id: str
    retraso_min: int


class EvidenciaIncidencia(EvidenciaBase):
    """Una incidencia oficial activa EXPLICA el retraso de uno o más trenes (une causa y efecto).

    No avisa de cada tren (eso ya lo hace la alerta de retraso), sino de la causa: "esta incidencia
    de Rodalies está afectando a estos trenes". Su severidad es la del peor de sus trenes.
    """

    tipo: Literal["incidencia"] = "incidencia"
    incidencia_id: str
    fuente_original: str  # atribución: "Rodalies (Generalitat)", "ADIF"...
    titulo_incidencia: str
    lineas: list[str] = Field(default_factory=list)
    ts: HoraUTC  # vuelta en la que se detectó
    trenes_retrasados: list[TrenRetrasado] = Field(min_length=1)
    aviso_min: int = Field(ge=1)  # umbrales con que se decidió "retrasado" y la severidad
    grave_min: int = Field(ge=1)

    @property
    def clave(self) -> str:
        return self.incidencia_id  # una alerta por incidencia; la lista de trenes se actualiza


class EvidenciaCorredor(EvidenciaBase):
    """Varios trenes retrasados a la vez en el mismo corredor (notebook 03 §6).

    Corredor: en Cercanías, la línea dentro de su núcleo; en LD, el trayecto entre dos estaciones
    consecutivas (en los dos sentidos). La línea oficial del Catálogo RFIG no se pudo usar: el WFS de
    ADIF respondió 403 (queda como mejora posible).
    """

    tipo: Literal["corredor"] = "corredor"
    segmento: Segmento
    nucleo: str | None = None  # Cercanías
    linea: str | None = None  # Cercanías
    estacion_a: CodigoEstacion | None = None  # LD: extremos del trayecto, ordenados
    estacion_b: CodigoEstacion | None = None
    ts: HoraUTC
    trenes_retrasados: list[TrenRetrasado] = Field(min_length=1)
    minimo_trenes: int = Field(ge=1)  # regla con que saltó
    aviso_min: int = Field(ge=1)

    @model_validator(mode="after")
    def _corredor_completo(self) -> EvidenciaCorredor:
        if self.segmento == "cercanias" and not (self.nucleo and self.linea):
            raise ValueError("un corredor de Cercanías necesita núcleo y línea")
        if self.segmento == "ld" and not (self.estacion_a and self.estacion_b):
            raise ValueError("un corredor de LD necesita las dos estaciones del trayecto")
        return self

    @property
    def clave(self) -> str:
        if self.segmento == "cercanias":
            return f"cercanias-{self.nucleo}-{self.linea}"  # 'cercanias-Barcelona-R4'
        return f"ld-{self.estacion_a}-{self.estacion_b}"  # 'ld-04040-60000'


# Unión discriminada: "una de estas clases, y cuál lo dice el campo `tipo`".
# Sin el discriminador, Pydantic probaría las clases una a una y los errores serían confusos.
# Para añadir un tipo de alerta: crear su Evidencia y sumarla aquí.
Evidencia = Annotated[
    EvidenciaRetraso
    | EvidenciaCorredor
    | EvidenciaIncidencia
    | EvidenciaPerdidaSeguimiento
    | EvidenciaFalloFuente
    | EvidenciaSaltoPosicion,
    Field(discriminator="tipo"),
]


# =====================================================================================
# Alerta (tabla `alertas`, pendiente)
# =====================================================================================


class Alerta(ModeloDominio):
    """Una anomalía detectada, con su evidencia. Mientras sigue activa se actualiza la misma fila."""

    evidencia: Evidencia
    severidad: Severidad  # la de AHORA: puede subir o bajar mientras está activa
    # La peor que llegó a tener (para el histórico y el agente). Si no se pasa, = severidad.
    severidad_max: Severidad
    titulo: str = Field(min_length=1)  # frase corta para la UI, generada por la regla (sin LLM)
    segmento: Segmento | None = None  # None si afecta a los dos (p. ej. una fuente caída)
    nucleo: str | None = None
    trenes: list[str] = Field(default_factory=list)  # Tren.id afectados
    estaciones: list[CodigoEstacion] = Field(default_factory=list)
    primera_vez: HoraUTC  # primera detección: forma parte del id
    ultima_vez: HoraUTC  # última detección que la confirmaba
    cerrada_en: HoraUTC | None = None  # None = sigue activa

    @model_validator(mode="before")
    @classmethod
    def _severidad_max_por_defecto(cls, datos: Any) -> Any:
        # mode="before": recibe los datos CRUDOS (un dict) antes de validar los tipos. Sirve para
        # rellenar un campo a partir de otro: una alerta nueva empieza con su severidad como máxima.
        if isinstance(datos, dict) and datos.get("severidad_max") is None:
            datos = {**datos, "severidad_max": datos.get("severidad")}
        return datos

    @field_serializer("evidencia")
    def _evidencia_como_json(self, evidencia: EvidenciaBase) -> dict[str, Any]:
        # Al volcar la alerta (model_dump), la evidencia sale lista para una columna JSON: horas como
        # texto ISO y SIN sus campos calculados (distancia_km...). Así la fila se puede volver a leer
        # (extra="forbid" rechazaría esos campos) y se recalculan al leer.
        return evidencia.model_dump(mode="json", exclude_computed_fields=True)

    # Campos calculados: se derivan de la evidencia y de primera_vez, no se pasan al construir.
    @computed_field
    @property
    def tipo(self) -> str:
        return self.evidencia.tipo

    @computed_field
    @property
    def clave(self) -> str:
        """Qué afecta. La detección busca una alerta ACTIVA con el mismo (tipo, clave) para actualizarla."""
        return self.evidencia.clave

    @computed_field
    @property
    def activa(self) -> bool:
        # Calculado y no guardado aparte: así `activa` y `cerrada_en` nunca se contradicen.
        return self.cerrada_en is None

    @computed_field
    @property
    def id(self) -> str:
        """'{tipo}-{clave}-{inicio}', p. ej. 'salto_posicion-ld-04086-2026-12-02-20261202T114400Z'.

        La hora de inicio distingue dos alertas del mismo problema en momentos distintos
        (se cerró y volvió a pasar): cada una conserva su propia historia.
        """
        return f"{self.tipo}-{self.clave}-{_marca(self.primera_vez)}"

    @model_validator(mode="after")
    def _maxima_no_menor_que_actual(self) -> Alerta:
        if ORDEN_SEVERIDAD[self.severidad_max] < ORDEN_SEVERIDAD[self.severidad]:
            raise ValueError("severidad_max no puede ser menor que severidad")
        return self

    @model_validator(mode="after")
    def _horas_en_orden(self) -> Alerta:
        if self.ultima_vez < self.primera_vez:
            raise ValueError("ultima_vez no puede ser anterior a primera_vez")
        if self.cerrada_en is not None and self.cerrada_en < self.ultima_vez:
            raise ValueError("cerrada_en no puede ser anterior a ultima_vez")
        return self


def _marca(hora: datetime) -> str:
    """Hora UTC compacta para ids: 2026-12-02 11:44:00+00:00 -> '20261202T114400Z'."""
    return hora.strftime("%Y%m%dT%H%M%SZ")

"""Herramientas de solo lectura del agente (docs/diseno_agentes.md A4, A5; plan_agentes.md Tarea 4).

Cómo encaja:
- El LLM ve las herramientas con `definiciones()` (nombre, descripción y esquema de argumentos, para
  `bind_tools`) y pide una por su nombre con unos argumentos. El grafo (Tarea 6) la ejecuta con `ejecutar()`.
- Los datos se leen de la API por HTTP con `ClienteAPI`, nunca de la base (A4): así el "solo lectura" lo
  garantiza la arquitectura (solo hay métodos GET) y cada llamada queda medida en /metrics.
- Resultados COMPACTOS (A5): solo los campos útiles y como mucho `MAX_ELEMENTOS`; `total` dice cuántos había,
  para que el prompt añada "y N más". Menos tokens y menos ruido para el LLM.
- `ejecutar()` NUNCA lanza (foco de revisión 2): herramienta inexistente, argumentos inválidos, API caída o RAG
  roto → `ResultadoHerramienta(error=...)`. El grafo sigue y el LLM puede explicarlo o corregir los argumentos.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import AfterValidator, Field, ValidationError, model_validator
from pydantic_core import to_jsonable_python

from ccf.agentes.glosario import cargar_glosario, expandir_siglas
from ccf.agentes.guardrails import normalizar, sin_ordenes
from ccf.agentes.modelos import ResultadoHerramienta
from ccf.api.esquemas import TipoAlerta, TrenSalida
from ccf.cliente_api import APINoDisponible, ClienteAPI, ErrorAPI
from ccf.detection.modelos import Severidad
from ccf.processing.modelos import CodigoEstacion, ModeloDominio, Segmento
from ccf.processing.normalizacion import MADRID, NUCLEOS
from ccf.rag.busqueda import K
from ccf.rag.modelos import Filtros, OperadorRag, ResultadoBusqueda

log = logging.getLogger(__name__)

MAX_ELEMENTOS = 10  # por herramienta (A5); el resto se resume con `total` → "y N más"
# estado_estacion lleva DOS listas de trenes: con 10 en cada una, Chamartín o Sants daban ~6.000 caracteres (~2.000
# tokens, más latencia). Con 5 y sin campos repetidos, 2.000-2.800 (T7, 2026-12-11, decidido por Álvaro).
MAX_TRENES_ESTACION = 5
MAX_TEXTO_INCIDENCIA = 300  # caracteres: el texto de un aviso puede ser una página entera
Buscar = Callable[[str, int, Filtros | None], ResultadoBusqueda]  # la firma de ccf.rag.busqueda.buscar


def _con_zona(hora: datetime) -> datetime:
    # El LLM suele escribir "2026-12-09T13:05:00" sin zona y piensa en hora de España. La API exige zona (una
    # hora sin ella es ambigua), así que aquí se interpreta como hora de Madrid.
    return hora if hora.tzinfo else hora.replace(tzinfo=MADRID)


# Annotated + AfterValidator: un datetime normal al que pydantic aplica `_con_zona` tras validarlo.
HoraMadrid = Annotated[datetime, AfterValidator(_con_zona)]

# Núcleos de Cercanías por su NOMBRE, como los guardan trenes y alertas (normalizacion.NUCLEOS). Hasta la tanda amplia
# del 2026-12-11 la descripción pedía el número ('10' = Madrid): para Bilbao el modelo mandó "20" (Asturias) y
# contestó "no hay retrasos" con 22 trenes circulando. Un número ya no vale: devuelve la lista de nombres.
NUCLEOS_CERCANIAS: tuple[str, ...] = tuple(sorted(set(NUCLEOS.values())))


def _nucleo_canonico(texto: str) -> str:
    """'bilbao', 'Murcia' o 'San Sebastian' → el nombre guardado ('Bilbao', 'Murcia/Alicante', 'San Sebastián')."""
    buscado = normalizar(texto).strip()
    for nombre in NUCLEOS_CERCANIAS:
        if buscado == normalizar(nombre) or buscado in (normalizar(parte) for parte in nombre.split("/")):
            return nombre
    raise ValueError(f"no hay núcleo {texto!r}; núcleos de Cercanías: {', '.join(NUCLEOS_CERCANIAS)}")


def _nucleo_incidencias(nombre: str) -> str:
    """Las incidencias de Renfe usan otra forma del nombre: 'San Sebastián' → 'sansebastian', 'Murcia/Alicante' →
    'murcia' (medido en la base el 2026-12-11)."""
    return normalizar(nombre.split("/")[0]).replace(" ", "")


Nucleo = Annotated[str, AfterValidator(_nucleo_canonico)]


def hora_madrid(hora: datetime) -> str:
    """Una hora para el LLM, ya en hora de Madrid y sin segundos ("2026-12-11 00:31").

    Con UTC en ISO el modelo respondía "2026-12-10T23:31:14Z" o "23:31 UTC", o convertía mal (2026-12-11).
    """
    return f"{hora.astimezone(MADRID):%Y-%m-%d %H:%M}"


def _horas_a_madrid(valor: Any) -> Any:
    """Recorre los datos y pasa cada datetime a `hora_madrid` (las fechas sin hora, como fecha_salida, no cambian)."""
    if isinstance(valor, datetime):
        return hora_madrid(valor)
    if isinstance(valor, dict):
        return {k: _horas_a_madrid(v) for k, v in valor.items()}
    if isinstance(valor, list):
        return [_horas_a_madrid(v) for v in valor]
    return valor


# =====================================================================================
# Argumentos de cada herramienta (A5)
# =====================================================================================
# Un modelo por herramienta, que sirve para dos cosas: su esquema JSON es lo que ve el LLM (con las
# descripciones de los campos) y valida lo que el LLM pide. ModeloDominio trae extra="forbid": un argumento
# inventado ("extra": 1) es un error que se le devuelve al LLM, no algo que se ignore en silencio.

_SEGMENTO = "ld (larga distancia y media distancia) o cercanias"
_NUCLEO = f"Núcleo de Cercanías por su nombre: {', '.join(NUCLEOS_CERCANIAS)}"


class ArgsEstadoTren(ModeloDominio):
    codigo: str = Field(description="Código comercial del tren, p. ej. '622' o '00622'")
    estacion: str | None = Field(
        None, description="Una parada por la que se pregunta (\"¿a qué hora llega a Pamplona?\"), si la pregunta la nombra"
    )


class ArgsTrenesConRetraso(ModeloDominio):
    segmento: Segmento | None = Field(None, description=_SEGMENTO)
    nucleo: Nucleo | None = Field(None, description=_NUCLEO)
    minimo: int = Field(5, ge=0, description="Solo trenes con al menos estos minutos de retraso")


class ArgsEstadoEstacion(ModeloDominio):
    nombre: str | None = Field(None, min_length=2, description="Nombre de la estación o de la ciudad, p. ej. 'Ávila' o 'Atocha'")
    codigo: CodigoEstacion | None = Field(
        None, description="Código de 5 dígitos de una de las candidatas, cuando el nombre se repite (p. ej. 'Cartagena')"
    )

    @model_validator(mode="after")
    def _nombre_o_codigo(self) -> ArgsEstadoEstacion:
        if self.nombre is None and self.codigo is None:
            raise ValueError("hace falta `nombre` o `codigo`")
        return self


class ArgsAlertas(ModeloDominio):
    activas: bool = Field(True, description="true = solo las activas ahora; false = también las ya cerradas")
    segmento: Segmento | None = Field(None, description=_SEGMENTO)
    nucleo: Nucleo | None = Field(None, description=_NUCLEO)
    tipo: TipoAlerta | None = Field(None, description="Tipo de anomalía")
    severidad_min: Severidad | None = Field(None, description="Severidad mínima")
    desde: HoraMadrid | None = Field(None, description="Activas en algún momento desde esta hora (ISO 8601)")
    hasta: HoraMadrid | None = Field(None, description="… y hasta esta hora (ISO 8601)")


class ArgsIncidencias(ModeloDominio):
    segmento: Segmento | None = Field(None, description=_SEGMENTO)
    nucleo: Nucleo | None = Field(None, description=_NUCLEO)


class ArgsHistorialTren(ModeloDominio):
    codigo: str = Field(description="Código comercial del tren, p. ej. '622'")
    desde: HoraMadrid | None = Field(None, description="Solo eventos desde esta hora (ISO 8601)")


class ArgsTrenesEntre(ModeloDominio):
    origen: str = Field(description="Ciudad o estación de salida del tren, p. ej. 'Madrid' o 'Chamartín'")
    destino: str = Field(description="Ciudad o estación de destino final del tren, p. ej. 'Barcelona'")


class ArgsBuscarProcedimientos(ModeloDominio):
    pregunta: str = Field(min_length=1, description="Pregunta autocontenida sobre normativa o condiciones de viaje")
    operador: OperadorRag | None = Field(None, description="Operador con el que viaja el usuario, si lo ha dicho")
    solo_vigentes: bool = Field(False, description="true = excluir artículos derogados")


# Nombre → (argumentos, descripción). Las descripciones son para el LLM: qué devuelve y cuándo usarla.
_CATALOGO: dict[str, tuple[type[ModeloDominio], str]] = {
    "estado_tren": (
        ArgsEstadoTren,
        "Estado actual de un tren por su código: posición, retraso, próxima estación, hora y fuente del dato, "
        "qué dice cada fuente y por qué estaciones ha pasado ya (`ya_paso_por`: las últimas, en orden, con su hora "
        "de paso aproximada = prevista + retraso actual; vacío en Cercanías, que no tiene recorrido) y sus próximas "
        "paradas (`proximas_paradas`: las 3 siguientes y el destino, con la llegada estimada). Con `estacion`, "
        "`parada_pedida`: si ya pasó por ella y a qué hora (o a qué hora llegará). Si el código circula en varias "
        "fechas (salió ayer y sale hoy), devuelve todas.",
    ),
    "trenes_con_retraso": (
        ArgsTrenesConRetraso,
        "Los trenes más retrasados ahora mismo, de mayor a menor retraso. Úsala para '¿qué trenes van con retraso?'.",
    ),
    "estado_estacion": (
        ArgsEstadoEstacion,
        "Situación de una estación: trenes que tienen esa estación como próxima parada (`trenes`), trenes que ya "
        "pasaron por ella (`ya_pasaron`, del más reciente al más antiguo, con `hora_paso` aproximada = prevista + "
        "retraso actual; `hora_paso` vacía = tren sin recorrido, del que solo se sabe que es su última estación), "
        "e incidencias y alertas que la afectan. Para '¿cuál acaba de salir?' usa el primero de `ya_pasaron`; "
        "`hora_del_dato` es cuándo llegó el último dato del tren, no la hora de paso. Un complejo (p. ej. 'Atocha': "
        "Cercanías + Alta Velocidad) se devuelve junto. Si el nombre es ambiguo devuelve las estaciones candidatas con "
        "su código: pregunta al usuario cuál quiere y vuelve a llamar con su `codigo`.",
    ),
    "alertas": (
        ArgsAlertas,
        "Anomalías detectadas por el centro de control (retrasos graves, corredores con varios trenes retrasados, "
        "fuentes caídas…), activas o históricas.",
    ),
    "incidencias": (
        ArgsIncidencias,
        "Avisos e incidencias publicados por Adif y Renfe (obras, averías…), con su fuente original.",
    ),
    "historial_tren": (
        ArgsHistorialTren,
        "Evolución del retraso de un tren a lo largo del día (también si ya llegó a destino).",
    ),
    "buscar_procedimientos": (
        ArgsBuscarProcedimientos,
        "Busca en la normativa ferroviaria y en las condiciones de viaje de los operadores. Devuelve fragmentos "
        "con su cita, o un rechazo si no hay información fiable. Úsala como mucho una vez por pregunta.",
    ),
    "trenes_entre": (
        ArgsTrenesEntre,
        "Trenes que circulan AHORA de `origen` a `destino` (destino final; ciudad = todas sus estaciones; estación = "
        "solo esa): los que salieron de `origen` y los que ya pasaron por `origen` camino de `destino`, del que salió "
        "más tarde al que antes, con `salida_estimada` de `origen`. Úsala también para '¿a qué hora salió el último "
        "tren de A a B?' (el primero). No es el horario: los que aún no han pasado por `origen` o ya llegaron no "
        "aparecen, ni los que solo paran en `destino` y siguen más allá.",
    ),
}
NOMBRES: tuple[str, ...] = tuple(_CATALOGO)


# =====================================================================================
# Formas compactas (D5)
# =====================================================================================


def _tren(t: TrenSalida) -> dict[str, Any]:
    """Lo mínimo de un tren para contestar; nombre si lo hay y, si no, el código de la estación."""
    return {
        "codigo_tren": t.codigo_tren,
        "producto": t.producto,
        "operador": t.operador,  # el grafo lo pasa a buscar_procedimientos si el usuario no lo dice (A9)
        "origen": t.origen_nombre or t.origen_codigo,
        "destino": t.destino_nombre or t.destino_codigo,
        "retraso_min": t.retraso_min,
        "proxima_estacion": t.proxima_estacion_nombre or t.proxima_estacion_codigo,
        "hora_del_dato": t.ts_ingesta,  # cuándo llegó el dato, NO cuándo pasó por una estación (eso es hora_paso)
        "fuente": t.fuente,
    }


def contiene_palabra(nombre: str, buscado: str) -> bool:
    """¿`nombre` contiene `buscado` como palabra(s) entera(s), sin tildes ni mayúsculas? "Zaragoza - Delicias" contiene
    "Delicias"; "Tolosa" no contiene "Tol". Lo usa estado_estacion para E6 (y preguntar_agente, para no elegir
    estaciones por las que el agente preguntaría)."""
    patron = rf"(?<![a-z0-9]){re.escape(normalizar(buscado).strip())}(?![a-z0-9])"
    return re.search(patron, normalizar(nombre)) is not None


def _tren_compacto(t: TrenSalida, *quitar: str) -> dict[str, Any]:
    """`_tren` sin lo que en una lista larga se repite en cada tren (hora y fuente del dato, que ya van en el
    resultado), sin los campos vacíos y sin `quitar` (T7, 2026-12-11)."""
    fuera = {"hora_del_dato", "fuente", *quitar}
    return {k: v for k, v in _tren(t).items() if v is not None and k not in fuera}


def _horas(parada: Any, retraso_min: int | None, pasada: bool) -> tuple[datetime | None, datetime | None]:
    """(hora del horario, hora estimada = horario + retraso actual) de una parada del recorrido.

    Por delante se pregunta la LLEGADA ("¿a qué hora llega a Pamplona?"); ya pasada, la de paso (salida), como
    recorrido._hora_aprox. Las dos por separado (tanda amplia 2026-12-11): con una sola, el modelo la tomaba por la
    del horario y le sumaba el retraso otra vez.
    """
    prevista = (parada.salida_prevista or parada.llegada_prevista) if pasada else (
        parada.llegada_prevista or parada.salida_prevista
    )
    return prevista, prevista + timedelta(minutes=retraso_min or 0) if prevista else None


# Va en la nota cuando el resultado lleva horas de paradas: el redactor no ve esta explicación en otro sitio.
NOTA_HORAS = (
    "En las paradas, *_prevista es la hora del horario y *_estimada ya incluye el retraso actual: no lo sumes otra vez"
)


def _recortar(texto: str) -> str:
    return texto if len(texto) <= MAX_TEXTO_INCIDENCIA else texto[: MAX_TEXTO_INCIDENCIA - 1] + "…"


# Clave de orden para "sin hora conocida": antes que cualquier hora real (con zona, como las de la API).
_SIN_HORA = datetime.min.replace(tzinfo=UTC)


def _resultado(herramienta: str, datos: list[dict[str, Any]], total: int, **extra: Any) -> ResultadoHerramienta:
    # to_jsonable_python: fechas y horas → texto ISO. Así el grafo puede meter `datos` en el prompt con un
    # json.dumps sin más, y los tests comparan con cadenas.
    return ResultadoHerramienta(
        herramienta=herramienta, datos=to_jsonable_python(_horas_a_madrid(datos)), total=total, **extra
    )


def _error(herramienta: str, mensaje: str) -> ResultadoHerramienta:
    return ResultadoHerramienta(herramienta=herramienta, error=mensaje)


# =====================================================================================
# Herramientas
# =====================================================================================


class Herramientas:
    """Las 8 herramientas, con sus dependencias inyectadas (en los tests: TestClient, buscador falso, reloj fijo).

    `buscar` tiene la firma de `ccf.rag.busqueda.buscar`; `ahora` da la hora actual (para el "hoy" de
    `historial_tren`); `glosario` = None carga data/knowledge_base/siglas.yaml.
    """

    def __init__(
        self,
        cliente: ClienteAPI,
        buscar: Buscar,
        ahora: Callable[[], datetime],
        glosario: dict[str, str] | None = None,
    ) -> None:
        self.cliente = cliente
        self.buscar = buscar
        self.ahora = ahora
        self.glosario = cargar_glosario() if glosario is None else glosario
        self._estaciones: dict[str, str] | None = None  # código → nombre, se lee al primer uso

    def _nombre_estacion(self, codigo: str | None) -> str | None:
        """Nombre de una estación por su código (o el código, si no está en el catálogo)."""
        if codigo is None:
            return None
        if self._estaciones is None:
            # shortcut: catálogo leído una vez por proceso (cambia una vez al día); reiniciar la API lo refresca.
            self._estaciones = {e.codigo: e.nombre for e in self.cliente.estaciones()}
        return self._estaciones.get(codigo, codigo)

    def definiciones(self) -> list[BaseTool]:
        """Una `StructuredTool` por herramienta, para `llm.bind_tools(...)`. Su `func` llama a `ejecutar`."""
        return [
            StructuredTool(
                name=nombre,
                description=descripcion,
                args_schema=modelo,
                # n=nombre: fija el valor en cada vuelta del bucle (si no, todas las lambdas verían el último).
                func=lambda n=nombre, **args: self.ejecutar(n, args),
            )
            for nombre, (modelo, descripcion) in _CATALOGO.items()
        ]

    def ejecutar(self, nombre: str, args: dict[str, Any]) -> ResultadoHerramienta:
        """Valida los argumentos y ejecuta la herramienta. Nunca lanza: cualquier fallo esperado es `error`."""
        if nombre not in _CATALOGO:
            return _error(nombre, f"No existe la herramienta {nombre!r}. Disponibles: {', '.join(NOMBRES)}")
        modelo, _ = _CATALOGO[nombre]
        try:
            validados = modelo.model_validate(args)
        except ValidationError as error:
            # Mensaje corto y legible ("codigo: Input should be a valid string") para que el LLM corrija.
            detalle = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'args'}: {e['msg']}" for e in error.errors())
            return _error(nombre, f"Argumentos inválidos: {detalle}")
        try:
            # Cada herramienta es el método del mismo nombre (estado_tren → self.estado_tren).
            return getattr(self, nombre)(validados)
        except APINoDisponible:
            return _error(nombre, "La API de datos del centro de control no responde ahora mismo.")
        except ErrorAPI as error:  # incluye RespuestaInesperada (cuerpo que no cumple el contrato)
            return _error(nombre, f"La API de datos respondió con un error ({error.codigo}).")

    # ---------------------------------------------------------------------------------
    # Una por herramienta. Reciben los argumentos ya validados.
    # ---------------------------------------------------------------------------------

    def estado_tren(self, args: ArgsEstadoTren) -> ResultadoHerramienta:
        trenes = self.cliente.trenes(codigo=args.codigo)  # la API rellena los ceros ("622" → "00622")
        # Tanda amplia 2026-12-11: "no está cancelado" solo porque circulaba, con las cancelaciones de Renfe sin usar.
        cancelacion = next(iter(self.cliente.cancelaciones(codigo=args.codigo)), None)  # vigentes, la más reciente
        datos, notas = [], []
        for t in trenes[:MAX_ELEMENTOS]:
            detalle = self.cliente.tren(t.id)
            recorrido = self.cliente.recorrido(t.id)
            if detalle is None or recorrido is None:  # dejó de circular entre las llamadas
                continue
            pasadas = [p for p in recorrido if p.pasada]
            proximas = [p for p in recorrido if not p.pasada]
            retraso = detalle.retraso_min
            datos.append({
                **_tren(detalle),
                "segmento": detalle.segmento,
                "fecha_salida": detalle.fecha_salida,
                # "¿Dónde está?" = entre la última y la próxima (con lat/lon el modelo daba coordenadas, 2026-12-11).
                "ultima_estacion": self._nombre_estacion(detalle.ultima_estacion_codigo),
                "posicion_horario": detalle.posicion_horario,  # True = sacada del horario, no de tiempo real
                "obsoleto": detalle.obsoleto,
                "proxima_llegada": detalle.proxima_llegada,
                "observaciones": [
                    {"fuente": o.fuente, "retraso_min": o.retraso_min, "hora_del_dato": o.ts_ingesta}
                    for o in detalle.observaciones
                ],
                # Las últimas MAX_ELEMENTOS, en orden de paso (A5): lo próximo ya va en proxima_estacion.
                "ya_paso_por": [{"estacion": p.estacion_nombre, "hora_paso": p.hora_aprox} for p in pasadas[-MAX_ELEMENTOS:]],
                "ya_paso_por_total": len(pasadas),
                # T3 (2026-12-11): "¿a qué hora llega a Pamplona?" no tenía respuesta. Las 3 siguientes + el destino.
                "proximas_paradas": [
                    dict(zip(("estacion", "llegada_prevista", "llegada_estimada"),
                             (p.estacion_nombre, *_horas(p, retraso, pasada=False)), strict=True))
                    for p in proximas[:3] + proximas[3:][-1:]
                ],
                "proximas_paradas_total": len(proximas),
                "cancelacion_renfe": cancelacion and {"vigente_desde": cancelacion.primera_vez_vista},
            })
            # Datos que ya se guardaban y no se daban ("no tengo la vía"): solo los que traen valor (tanda amplia).
            extras = {"anden_proximo": detalle.anden_proximo, "velocidad_kmh": detalle.velocidad_kmh,
                      "material": detalle.material, "accesible": detalle.accesible}
            datos[-1] |= {k: v for k, v in extras.items() if v not in (None, [])}
            if args.estacion is not None:
                pedida = self._parada_pedida(recorrido, args.estacion)
                datos[-1]["parada_pedida"] = pedida and dict(zip(
                    ("estacion", "ya_paso", "hora_prevista", "hora_estimada"),
                    (pedida.estacion_nombre, pedida.pasada, *_horas(pedida, retraso, pedida.pasada)), strict=True,
                ))
                if pedida is None:
                    notas.append(
                        f"El tren {detalle.codigo_tren} no tiene recorrido guardado (Cercanías o tren solo de Trenalia): "
                        f"de sus paradas solo se sabe la próxima, no si pasa por {args.estacion} ni a qué hora"
                        if not recorrido
                        else f"Según su recorrido, el tren {detalle.codigo_tren} no para en {args.estacion}"
                    )
            if proximas or datos[-1].get("parada_pedida"):
                notas.append(NOTA_HORAS)
            if detalle.ultima_estacion_codigo is None and detalle.proxima_estacion_codigo is not None:
                # T5/T8 (2026-12-11): ~90 trenes (los que solo da Trenalia) no la traen; que no parezca un fallo.
                notas.append(
                    f"Del tren {detalle.codigo_tren} no se sabe su última estación (la fuente no la da): a \"¿dónde "
                    "está?\" responde con su próxima estación"
                )
            if detalle.obsoleto:  # sin esta nota, el 75530 salía como "lleva 7 min de retraso" (2026-12-11)
                notas.append(
                    f"El tren {detalle.codigo_tren} del {detalle.fecha_salida} tiene dato no fiable (posición congelada o "
                    f"sin actualizar; último dato: {hora_madrid(detalle.ts_ingesta)}): dilo y no des su retraso ni su "
                    "posición como actuales"
                )
        if cancelacion is not None:
            desde = hora_madrid(cancelacion.primera_vez_vista)
            notas.append(
                f"Renfe publica una cancelación vigente del tren {cancelacion.codigo_tren} (desde {desde}), pero el tren "
                "aparece circulando: puede ser de otro día o parcial (la fecha de Renfe no es la del tren); dilo así"
                if trenes
                else f"Renfe da el tren {cancelacion.codigo_tren} como cancelado (aviso vigente desde {desde}): dilo"
            )
        if not trenes:  # sin nota, contestaba "no hay información fiable" en vez de "no circula"
            notas.append(
                f"Ningún tren con el código {args.codigo} circula ahora: puede que ya haya llegado a destino "
                "(historial_tren lo sabría) o que el código no exista"
            )
        resultado = self._con_lo_mas_reciente("estado_tren", datos, len(trenes), trenes)
        # dict.fromkeys: sin repetir la misma nota por cada fecha del tren (el orden se conserva).
        resultado.nota = ". ".join(dict.fromkeys(notas)) + "." if notas else None
        return resultado

    def _parada_pedida(self, recorrido: list, nombre: str):
        """La parada del recorrido que se llama `nombre`: por los códigos del catálogo (la API aplica alias y
        complejos: "Atocha") o, si el catálogo no la tiene, porque su nombre en el recorrido lo contiene."""
        codigos = {e.codigo for e in self.cliente.estaciones(q=nombre)}
        buscado = normalizar(nombre)
        return next(
            (p for p in recorrido if p.estacion_codigo in codigos or buscado in normalizar(p.estacion_nombre)), None
        )

    def trenes_con_retraso(self, args: ArgsTrenesConRetraso) -> ResultadoHerramienta:
        # retraso_min filtra "al menos N" en la API y deja fuera los de retraso desconocido (None).
        todos = self.cliente.trenes(segmento=args.segmento, nucleo=args.nucleo, retraso_min=args.minimo)
        # Fuera los obsoletos (posición congelada o sin actualizar): su retraso no es fiable. El 15255, congelado con
        # 379 min, salía como "el que más retraso lleva" (2026-12-10, notebook 07).
        trenes = sorted((t for t in todos if not t.obsoleto), key=lambda t: t.retraso_min or 0, reverse=True)
        datos = [_tren(t) for t in trenes[:MAX_ELEMENTOS]]
        resultado = self._con_lo_mas_reciente("trenes_con_retraso", datos, len(trenes), trenes)
        # Sin esto, ante "(y 434 más)" el modelo contestaba "podría haber otros con más retraso" (2026-12-10).
        # Con filtro, el primero es el máximo DE LO PEDIDO, no "de toda la red" (auditoría del 2026-12-11).
        segmento = {"cercanias": "Cercanías", "ld": "larga y media distancia"}.get(args.segmento or "")
        de = (f" de {segmento}" if segmento else "") + (f" del núcleo {args.nucleo}" if args.nucleo else "")
        nota = "Ordenados de mayor a menor retraso: el primero es el que más retraso lleva " + (
            f"de los trenes{de}" if de else "de toda la red"
        )
        if (faltan := len(trenes) - len(datos)) > 0:
            nota += f"; los {faltan} que no se muestran llevan menos"
        if fuera := len(todos) - len(trenes):
            n = "n" if fuera > 1 else ""
            nota += f". No se cuenta{n} {fuera} tren{'es' if n else ''} con dato no fiable (posición congelada o sin actualizar)"
        # "¿Cómo van los Cercanías de X?": sin el total, "ninguno con retraso" no dice si circula alguno (2026-12-11).
        circulan = len(self.cliente.trenes(segmento=args.segmento, nucleo=args.nucleo))
        nota += f". Circulan ahora {circulan} trenes{de}; {len(trenes)} con al menos {args.minimo} min de retraso"
        if args.minimo <= 0:  # "≥ 0 min" incluye los que van en hora: el modelo dijo "68 registran algún retraso"
            con_retraso = sum((t.retraso_min or 0) > 0 for t in trenes)
            nota += f"; de ellos, {con_retraso} con retraso y {len(trenes) - con_retraso} en hora"
        resultado.nota = nota + "."
        return resultado

    def estado_estacion(self, args: ArgsEstadoEstacion) -> ResultadoHerramienta:
        if args.codigo is not None:  # el agente ya eligió entre candidatas con el mismo nombre (E1, 2026-12-11)
            elegidas = [e for e in self.cliente.estaciones() if e.codigo == args.codigo]
            if not elegidas:
                return _error("estado_estacion", f"No hay ninguna estación con el código {args.codigo!r}.")
        else:
            candidatas = self.cliente.estaciones(q=args.nombre)  # la API ya aplica alias y ordena por importancia
            if not candidatas:
                return _error("estado_estacion", f"No hay ninguna estación que se llame {args.nombre!r}.")
            exactas = [e for e in candidatas if normalizar(e.nombre) == normalizar(args.nombre)]
            # E6 (2026-12-11, decidido por Álvaro): con una exacta, si OTRA la contiene como palabra entera
            # ("Delicias" → "Zaragoza - Delicias"), también se pregunta: casi siempre se quería la otra.
            contenedoras = [e for e in candidatas if e not in exactas and contiene_palabra(e.nombre, args.nombre)]
            complejos = {e.complejo for e in candidatas}
            if len(candidatas) > 1 and len(complejos) == 1 and None not in complejos:
                elegidas = candidatas  # un complejo ("Atocha"): sus estaciones, juntas (E2, 2026-12-11)
            elif len(candidatas) > 1 and (len(exactas) != 1 or contenedoras):
                # Ambigua ("Madrid", dos "Cartagena", "Delicias"): las candidatas, para que el agente pregunte (A5).
                ambiguas = candidatas if len(exactas) != 1 else exactas + contenedoras
                datos = [
                    {"codigo": e.codigo, "nombre": e.nombre, "ciudad": e.ciudad, "cercanias": e.es_cercanias}
                    for e in ambiguas[:MAX_ELEMENTOS]
                ]
                resultado = _resultado("estado_estacion", datos, len(ambiguas))
                resultado.nota = (
                    "Varias estaciones encajan: pregunta al usuario cuál (por su nombre, su ciudad o si es de Cercanías) "
                    "y vuelve a llamar a estado_estacion con el `codigo` de la elegida."
                )
                return resultado
            else:
                elegidas = [exactas[0] if exactas else candidatas[0]]
        codigos = {e.codigo for e in elegidas}

        # Trenes cuya PRÓXIMA estación es una de estas (sin repetir) y los que ya pasaron, del más reciente al más
        # antiguo (la API los ordena por estación; con un complejo hay que volver a ordenarlos juntos).
        trenes = list({t.id: t for c in sorted(codigos) for t in self.cliente.trenes(estacion=c)}.values())
        pasados = [p for c in sorted(codigos) for p in self.cliente.pasados(c)]
        pasados.sort(key=lambda p: (p.hora_paso is not None, p.hora_paso or datetime.min), reverse=True)
        # La API no filtra incidencias ni alertas por estación: se filtran aquí por el código.
        incidencias = [i for i in self.cliente.incidencias() if any(a.codigo in codigos for a in i.estaciones)]
        alertas = [a for a in self.cliente.alertas().items if codigos & set(a.estaciones)]
        def ficha(e: Any) -> dict[str, Any]:
            # Tanda amplia 2026-12-11: la accesibilidad (0-2 de Radar) se guardaba y no se daba.
            return {"codigo": e.codigo, "nombre": e.nombre} | (
                {"accesibilidad_radar": f"nivel {e.accesibilidad} de 2"} if e.accesibilidad is not None else {}
            )

        if len(elegidas) == 1:
            estacion = ficha(elegidas[0]) | {"ciudad": elegidas[0].ciudad}
        else:
            estacion = {"complejo": elegidas[0].complejo, "ciudad": elegidas[0].ciudad,
                        "estaciones": [ficha(e) for e in elegidas]}
        datos = [{
            "estacion": estacion,
            # Los que llegan: su próxima estación es la consultada, no se repite.
            "trenes": [_tren_compacto(t, "proxima_estacion") for t in trenes[:MAX_TRENES_ESTACION]],
            "trenes_total": len(trenes),
            # Los que pasaron: su próxima estación dice a dónde van; la hora de paso va aunque sea desconocida.
            "ya_pasaron": [_tren_compacto(p.tren) | {"hora_paso": p.hora_paso} for p in pasados[:MAX_TRENES_ESTACION]],
            "ya_pasaron_total": len(pasados),
            "incidencias": [self._incidencia(i) for i in incidencias[:MAX_ELEMENTOS]],
            "incidencias_total": len(incidencias),
            "alertas": [self._alerta(a) for a in alertas[:MAX_ELEMENTOS]],
            "alertas_total": len(alertas),
        }]
        resultado = self._con_lo_mas_reciente("estado_estacion", datos, 1, trenes + [p.tren for p in pasados])
        if any(e.accesibilidad is not None for e in elegidas):
            # Radar no define los niveles (openapi: "Accessibility level reported by the source"): no inventar.
            resultado.nota = (
                "accesibilidad_radar es la escala de Radar (0-2), que no documenta qué significa cada nivel: dila así "
                "(\"nivel N de 2 según Radar\") y no la traduzcas a \"adaptada\" o \"no adaptada\"."
            )
        return resultado

    def alertas(self, args: ArgsAlertas) -> ResultadoHerramienta:
        pagina = self.cliente.alertas(
            estado="activas" if args.activas else "todas",
            severidad_min=args.severidad_min,
            limit=MAX_ELEMENTOS,  # la API ya pagina: pide solo las que se van a mostrar y da el total
            segmento=args.segmento,
            nucleo=args.nucleo,
            tipo=args.tipo,
            desde=args.desde,
            hasta=args.hasta,
        )
        hora = max((a.ultima_vez for a in pagina.items), default=None)
        return _resultado("alertas", [self._alerta(a) for a in pagina.items], pagina.total, hora=hora)

    def incidencias(self, args: ArgsIncidencias) -> ResultadoHerramienta:
        nucleo = _nucleo_incidencias(args.nucleo) if args.nucleo else None
        incidencias = self.cliente.incidencias(segmento=args.segmento, nucleo=nucleo)
        reciente = max(incidencias, key=lambda i: i.ts_ingesta, default=None)
        return _resultado(
            "incidencias",
            [self._incidencia(i) for i in incidencias[:MAX_ELEMENTOS]],
            len(incidencias),
            fuente=reciente.fuente_original if reciente else None,
            hora=reciente.ts_ingesta if reciente else None,
        )

    def trenes_entre(self, args: ArgsTrenesEntre) -> ResultadoHerramienta:
        # T4 (2026-12-11): "¿qué trenes van de Madrid a Barcelona?" no tenía herramienta. Decidido por Álvaro: solo
        # destino FINAL del tren (no los que paran y siguen), y una ciudad cuenta con todas sus estaciones.
        codigos = {}
        for lado, texto in (("origen", args.origen), ("destino", args.destino)):
            codigos[lado] = self._codigos_de(texto)
            if not codigos[lado]:
                return _error("trenes_entre", f"No hay ninguna ciudad ni estación que se llame {texto!r}.")
        # shortcut: filtra en la herramienta los ~500 trenes de /trenes; si crecen mucho, filtro origen/destino en la API.
        # Diccionario por id: un tren puede salir de A y además haber pasado por otra estación de A (no se repite).
        trenes = {
            t.id: t for t in self.cliente.trenes()
            if t.origen_codigo in codigos["origen"] and t.destino_codigo in codigos["destino"]
        }
        # T4b (2026-12-18, decidido por Álvaro): "¿a qué hora salió el último tren de Zaragoza a Madrid?" fallaba
        # porque casi todos son AVE Barcelona → Madrid que solo PARAN en Zaragoza, y el origen de T4 los dejaba fuera.
        # Se añaden los que ya pasaron por una estación de `origen` y van a `destino`, con su hora de paso (la misma
        # que `ya_pasaron` de estado_estacion). Se ordena aquí, en código: no se deja al modelo filtrar una lista.
        salidas: dict[str, datetime] = {}
        for codigo in sorted(codigos["origen"]):
            for paso in self.cliente.pasados(codigo):
                if paso.tren.destino_codigo not in codigos["destino"]:
                    continue
                trenes.setdefault(paso.tren.id, paso.tren)
                # Con dos estaciones de la ciudad (Chamartín y luego Atocha), sale de la ciudad en la ÚLTIMA: la más tardía.
                if paso.hora_paso is not None:
                    salidas[paso.tren.id] = max(paso.hora_paso, salidas.get(paso.tren.id, paso.hora_paso))

        # Del que salió más tarde al que antes; sin hora conocida, al final. `reverse=True` mantiene estable el orden
        # de los empates, así que los que no tienen hora conservan el de la API.
        ordenados = sorted(trenes.values(), key=lambda t: salidas.get(t.id, _SIN_HORA), reverse=True)
        datos = [self._fila_trayecto(t, salidas.get(t.id), codigos["origen"]) for t in ordenados[:MAX_ELEMENTOS]]
        resultado = self._con_lo_mas_reciente("trenes_entre", datos, len(ordenados), ordenados)
        nota = (
            f"Trenes que circulan ahora de {args.origen} a {args.destino} (destino final): los que salieron de "
            f"{args.origen} y los que ya pasaron por allí camino de {args.destino}, del que salió más tarde al que "
            "antes. `salida_estimada` = hora aproximada a la que salió (prevista + retraso actual); vacía si el tren no "
            "tiene recorrido. Para '¿cuál salió el último?', el primero. No es el horario del día (los que aún no han "
            "salido o ya llegaron no salen) ni cuenta los que paran allí pero siguen más allá"
        )
        if no_fiables := sum(t.obsoleto for t in ordenados):
            nota += f". {no_fiables} con dato no fiable (posición congelada o sin actualizar)"
        resultado.nota = nota + "."
        return resultado

    def _fila_trayecto(self, tren: TrenSalida, salida: datetime | None, origen: set[str]) -> dict[str, Any]:
        """Un tren de trenes_entre: lo compacto, su `salida_estimada` del origen si se sabe y, SOLO si el tren
        empieza allí, su `salida_prevista` del horario. A uno que viene de Barcelona, la prevista de su origen
        (Barcelona) se leería como la de Zaragoza: es justo el error de "hora leída como del horario" (2026-12-11)."""
        fila = _tren(tren) | (self._salida_prevista(tren) if tren.origen_codigo in origen else {})
        return fila | ({"salida_estimada": salida} if salida is not None else {})

    def _salida_prevista(self, tren: TrenSalida) -> dict[str, Any]:
        """{"salida_prevista": hora del horario en su origen} si el tren tiene recorrido; si no, {}."""
        recorrido = self.cliente.recorrido(tren.id) if tren.segmento == "ld" else None
        origen = recorrido[0] if recorrido else None
        return {"salida_prevista": origen.salida_prevista} if origen and origen.salida_prevista else {}

    def _codigos_de(self, texto: str) -> set[str]:
        """Estaciones de `texto`: todas las de la ciudad si es una ciudad ("Madrid"); si no, las que se llaman así
        (la API aplica alias y complejos: "Puerta de Atocha", "Atocha")."""
        candidatas = self.cliente.estaciones(q=texto)  # `q` busca en nombre y ciudad
        de_la_ciudad = [e for e in candidatas if e.ciudad and normalizar(e.ciudad) == normalizar(texto)]
        return {e.codigo for e in de_la_ciudad or candidatas}

    def historial_tren(self, args: ArgsHistorialTren) -> ResultadoHerramienta:
        ids = [t.id for t in self.cliente.trenes(codigo=args.codigo)]
        if not ids:
            # Ya no circula (llegó a destino): no está en /trenes, pero sus eventos sí. Se prueba su id de hoy
            # en los dos segmentos (D4). zfill(5) como en la API: Cercanías ya trae 5 cifras y no cambia.
            hoy = self.ahora().astimezone(MADRID).date()
            codigo = args.codigo.zfill(5) if args.codigo.isdigit() else args.codigo
            ids = [f"ld-{codigo}-{hoy}", f"cercanias-{codigo}-{hoy}"]
        eventos = []
        for tren_id in ids:
            eventos += self.cliente.eventos_tren(tren_id, desde=args.desde) or []  # None = la API no lo conoce
        eventos.sort(key=lambda e: e.ts)
        campos = {"tren_id", "tipo", "ts", "retraso_anterior_min", "retraso_min", "motivo"}
        # Los ÚLTIMOS, en orden cronológico: para "¿cómo ha ido?" importa lo más reciente. Con el nombre de la
        # estación: con el código, la respuesta decía "aparece en la estación 78604" (tanda amplia 2026-12-11).
        datos = [
            e.model_dump(include=campos) | {"proxima_estacion": self._nombre_estacion(e.proxima_estacion_codigo)}
            for e in eventos[-MAX_ELEMENTOS:]
        ]
        return _resultado("historial_tren", datos, len(eventos), hora=eventos[-1].ts if eventos else None)

    def buscar_procedimientos(self, args: ArgsBuscarProcedimientos) -> ResultadoHerramienta:
        # A9: el RAG no relaciona "LTV" con su forma larga; se añade antes de buscar (determinista).
        pregunta = expandir_siglas(args.pregunta, self.glosario)
        filtros = Filtros(operador=args.operador, solo_vigentes=args.solo_vigentes)
        try:
            resultado = self.buscar(pregunta, K, filtros)
        except Exception:  # índice ausente o incompatible, Qdrant bloqueado por otro proceso… (D6)
            log.exception("buscar_procedimientos: falló buscar()")
            return _error("buscar_procedimientos", "La búsqueda en la documentación no está disponible ahora mismo.")
        return ResultadoHerramienta(
            herramienta="buscar_procedimientos",
            fragmentos=resultado.fragmentos,
            total=len(resultado.fragmentos),
            rag_rechazado=resultado.rechazada,
        )

    # ---------------------------------------------------------------------------------
    # Ayudantes
    # ---------------------------------------------------------------------------------

    @staticmethod
    def _incidencia(i) -> dict[str, Any]:
        # Sin `url`: el LLM nunca escribe URLs (A7).
        return {
            # Texto de fuera: sin frases de inyección antes de recortar (A-D11, 2026-12-12).
            "titulo": sin_ordenes(i.titulo),
            "texto": _recortar(sin_ordenes(i.texto)),
            "nivel": i.nivel,
            "fuente_original": i.fuente_original,
            "lineas": i.lineas,
            "estaciones": [e.nombre for e in i.estaciones],
            "inicio": i.inicio,
            "fin": i.fin,
        }

    @staticmethod
    def _alerta(a) -> dict[str, Any]:
        # Sin `evidencia`: pesa mucho y el título ya resume lo que pasa.
        campos = {"tipo", "titulo", "severidad", "activa", "segmento", "nucleo", "trenes", "estaciones",
                  "primera_vez", "ultima_vez"}
        return a.model_dump(include=campos)

    @staticmethod
    def _con_lo_mas_reciente(
        herramienta: str, datos: list[dict[str, Any]], total: int, trenes: list[TrenSalida]
    ) -> ResultadoHerramienta:
        """`fuente` y `hora` del resultado = las del tren con el dato más reciente (plan, Tarea 4)."""
        reciente = max(trenes, key=lambda t: t.ts_ingesta, default=None)
        return _resultado(
            herramienta, datos, total,
            fuente=reciente.fuente if reciente else None,
            hora=reciente.ts_ingesta if reciente else None,
        )

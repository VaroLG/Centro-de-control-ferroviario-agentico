"""Cargador del XML de legislación consolidada del BOE (RCF y LSF; docs/diseno_rag.md R3).

Cómo es el XML (API de datos abiertos, /legislacion-consolidada/id/<id>/texto):

    <response><data><texto>
      <bloque id="a19" tipo="precepto" titulo="Artículo 19">     ← un bloque = un trozo de la norma
        <version fecha_vigencia="20151001"> <p class="articulo">…</p> <p class="parrafo">…</p> </version>
        <version fecha_vigencia="20181228"> …redacción tras una modificación… <blockquote>nota</blockquote> </version>
      </bloque>
      <bloque id="s2" tipo="encabezado" titulo="Sección 2">       ← RCF: una sección con MUCHOS artículos dentro
        <version …> <p class="seccion">Sección 2. Señales…</p> <p class="parrafo_2">2.1.2.1. Vía libre.</p> … </version>
      </bloque>

Reglas (las razones están en diseno_rag R3 y en los casos reales comprobados el 2026-12-04):
1. De cada bloque se usa la ÚLTIMA versión ya en vigor (fecha_vigencia <= hoy). Las anteriores son
   redacciones antiguas: no se indexan nunca (antiobjetivo: dar como vigente un texto antiguo).
2. Se quitan las notas de consolidación (`<blockquote>`: "Se modifica…", "Téngase en cuenta…") y las
   imágenes. Ojo: la nota "Téngase en cuenta…" del RCF 2.1.2.7 trae DENTRO la redacción anterior del
   artículo; quitándola, esa redacción no se cuela. Se apunta en el log para que quede rastro.
3. Bloques `precepto` (artículos de la LSF, disposiciones): una sección por bloque, "art. 19".
4. Bloques `encabezado` (libros, capítulos, secciones del RCF): abren un nivel de la RUTA y, dentro,
   cada artículo se detecta por su número al principio del párrafo: "2.1.2.7.", "2.1.2.7" (sin punto),
   "2ET1.4.2.4", "5AN1.1.5.3", "5AN1.AP1.1", "Crit SGS1.1".
5. Derogados: el texto que queda es "(Derogado)" → se indexa con vigente=False (se filtra por defecto).
   Artículos que solo tienen figuras (señales del RCF, p. ej. 2.1.3.14): se indexan con un aviso como texto,
   para que el título se pueda encontrar y citar. Las disposiciones (adicionales, finales…) cierran la ruta:
   no pertenecen al último Título de la ley.
6. Bloques CADUCADOS (atributo fecha_caducidad <= hoy): no se indexan ni abren niveles de la ruta. Caso
   real: las especificaciones transitorias 1 (Control de Circulación por Radio) y 2 antiguas del Libro 4
   del RCF caducaron el 2018-01-09 (18 artículos); la ET1 actual es la de Bloqueo Eléctrico Manual y
   reutiliza su numeración "4ET1.x". Decidido con Álvaro el 2026-12-04: solo se indexa lo actual. (Los
   derogados sí se indexan, regla 5: su texto ya es solo "(Derogado)", que es el dato actual.)
7. Por seguridad, si aun así un número se repitiera en bloques distintos, el segundo se distingue con el
   nombre del primer nivel de su ruta que cambie ("… · Bloqueo eléctrico manual") y se avisa en el log.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from ccf.rag.modelos import Seccion

log = logging.getLogger(__name__)

# Niveles de la ruta, de más general a más concreto. Al abrir uno se cierran los que tiene debajo
# (un "Capítulo 2" nuevo deja sin efecto la "Sección 3" del capítulo anterior).
NIVELES = ("anexo", "libro", "titulo", "capitulo", "seccion")

# Clase del <p> → (nivel, parte). "num" abre el nivel; "tit" completa su texto ("LIBRO SEGUNDO. SEÑALES…").
CLASES_ENCABEZADO: dict[str, tuple[str, str]] = {
    "anexo_num": ("anexo", "num"),
    "anexo_tit": ("anexo", "tit"),
    "libro_num": ("libro", "num"),
    "libro_tit": ("libro", "tit"),
    "titulo_num": ("titulo", "num"),
    "titulo_tit": ("titulo", "tit"),
    "capitulo_num": ("capitulo", "num"),
    "capitulo_tit": ("capitulo", "tit"),
    "capitulo": ("capitulo", "num"),  # dos capítulos del RCF vienen con número y título en un solo <p>
    "seccion": ("seccion", "num"),
}
# Subtítulo del nivel abierto más concreto (RCF: "LIBRO CUARTO / ESPECIFICACIÓN TRANSITORIA 1 /
# CONTROL DE CIRCULACIÓN POR RADIO"). Es lo que distingue las dos "4ET1" (regla 6).
CLASE_SUBTITULO = "titulo"
# Lo que nunca es texto de la norma.
CLASES_IGNORADAS = {"imagen", "nota_pie", "firma_rey", "firma_ministro"}

# Número de artículo al principio de un párrafo (regla 4). Se exige un número "con forma de artículo"
# para no confundirlo con los apartados de una lista ("1. Ordena…", "a) …"):
#   - solo dígitos: al menos 3 niveles (1.5.1.4); con letras (2ET1.4.2.4, 5AN1.AP1.1, Crit SGS1.1): 2 bastan.
RE_ARTICULO = re.compile(
    r"^(?P<num>(?:Crit SGS\d+(?:\.\d+)+)|(?:\d+[A-Z]{2}\d+(?:\.(?:\d+|AP\d+))+)|(?:\d+(?:\.\d+){2,}))"
    r"\.?\s+(?P<titulo>\S.*)$"
)
# Un título de artículo es corto ("Parada."). Si lo que sigue al número es largo, es un párrafo que
# empieza citando un artículo, no un artículo nuevo.
MAX_LARGO_TITULO = 150
# Texto suelto antes del primer artículo de un bloque `encabezado`: si es corto es un subtítulo (va a la
# ruta); si es largo es contenido propio (los anexos de la LSF no tienen artículos) y se indexa como sección.
MAX_LARGO_SUBTITULO = 200

# Texto de un artículo que en el original solo tiene figuras (el título va en la ruta y en `titulo`).
TEXTO_SOLO_FIGURAS = "[Este apartado solo contiene figuras en el original; consúltense en el BOE.]"

RE_DEROGADO = re.compile(r"^\(\s*derogad[oa]s?\s*\)\.?$", re.IGNORECASE)
RE_REDACCION_ANTERIOR = re.compile(r"este art\. (?P<num>\S+?),.*Redacción anterior", re.IGNORECASE | re.DOTALL)


@dataclass
class _Ruta:
    """Estado de los niveles abiertos mientras se recorre el documento (regla 4)."""

    niveles: dict[str, str] = field(default_factory=dict)

    def abrir(self, nivel: str, texto: str) -> None:
        self.niveles[nivel] = texto
        # Cerrar los niveles de debajo.
        for inferior in NIVELES[NIVELES.index(nivel) + 1 :]:
            self.niveles.pop(inferior, None)

    def completar(self, nivel: str, texto: str) -> None:
        """Añade el título al número del nivel: "LIBRO SEGUNDO" + "SEÑALES" → "LIBRO SEGUNDO. SEÑALES"."""
        previo = self.niveles.get(nivel)
        if previo is None:
            self.abrir(nivel, texto)
        else:
            self.niveles[nivel] = f"{previo.rstrip('.')}. {texto}"

    def subtitular(self, texto: str) -> None:
        """Añade un subtítulo al nivel abierto más concreto (o abre un nivel `titulo` si no hay ninguno)."""
        abiertos = [n for n in NIVELES if n in self.niveles]
        if abiertos:
            self.completar(abiertos[-1], texto)
        else:
            self.abrir("titulo", texto)

    def cerrar_todo(self) -> None:
        self.niveles.clear()

    def lista(self) -> list[str]:
        return [self.niveles[n] for n in NIVELES if n in self.niveles]


# =====================================================================================
# Utilidades de texto
# =====================================================================================


def _limpiar(texto: str) -> str:
    """Une los espacios y saltos internos del XML en uno solo (los <p> ya separan los párrafos)."""
    return " ".join(texto.split())


def _texto_elemento(elemento: ET.Element) -> str:
    """Texto de un <p> o de una <table>. En las tablas: una línea por fila, celdas separadas por " | "."""
    if elemento.tag == "table":
        filas = []
        for fila in elemento.iter("tr"):
            celdas = [_limpiar("".join(c.itertext())) for c in fila if c.tag in ("td", "th")]
            celdas = [c for c in celdas if c]
            if celdas:
                filas.append(" | ".join(celdas))
        return "\n".join(filas)
    return _limpiar("".join(elemento.itertext()))


def _fecha(valor: str | None) -> date | None:
    """"20231012" → date(2023, 10, 12)."""
    return datetime.strptime(valor, "%Y%m%d").date() if valor else None


def _version_en_vigor(bloque: ET.Element, hoy: date) -> ET.Element:
    """La última <version> que ya está en vigor (regla 1). Si todas fueran futuras, la primera."""
    versiones = bloque.findall("version")
    en_vigor = [v for v in versiones if (_fecha(v.get("fecha_vigencia")) or date.min) <= hoy]
    if len(en_vigor) < len(versiones):
        log.info("Bloque %s: se ignora una redacción que aún no está en vigor", bloque.get("id"))
    return en_vigor[-1] if en_vigor else versiones[0]


def _nombre_precepto(cabecera: str) -> tuple[str, str]:
    """"Artículo 19. Contenido y alcance…" → ("art. 19", "Contenido y alcance…").

    El resto de preceptos conservan su nombre: "Disposición adicional primera. Xxx" →
    ("Disposición adicional primera", "Xxx").
    """
    nombre, _, titulo = cabecera.partition(". ")
    nombre = nombre.rstrip(".")
    if nombre.startswith("Artículo"):
        nombre = "art. " + nombre.removeprefix("Artículo").strip()
    return nombre, titulo.strip().rstrip(".")


def _desambiguador(ruta: list[str], ruta_primera: list[str]) -> str:
    """Nombre que distingue una sección repetida (regla 7): el último trozo del primer nivel que cambia.

    "LIBRO CUARTO. ESPECIFICACIÓN TRANSITORIA 1. BLOQUEO ELÉCTRICO MANUAL" → "Bloqueo eléctrico manual".
    """
    for propio, primero in zip(ruta, ruta_primera, strict=False):
        if propio != primero:
            ultimo = propio.rstrip(".").split(". ")[-1]
            return ultimo.capitalize() if ultimo.isupper() else ultimo
    return "repetido"


# =====================================================================================
# Cargador
# =====================================================================================


@dataclass
class _Pendiente:
    """Sección que se está acumulando mientras se leen sus párrafos."""

    seccion: str
    titulo: str
    ruta: list[str]
    bloque: str
    fecha: date | None
    parrafos: list[str] = field(default_factory=list)
    tiene_figuras: bool = False


def cargar_boe_xml(archivo: Path, doc: str, hoy: date | None = None) -> list[Seccion]:
    """Lee el XML consolidado del BOE y devuelve sus secciones en orden de lectura.

    `hoy` solo existe para los tests (qué versiones están en vigor); por defecto, la fecha actual.
    """
    hoy = hoy or date.today()
    raiz = ET.parse(archivo).getroot()
    texto = raiz.find("data/texto")
    if texto is None:
        raise ValueError(f"{archivo}: no tiene <data><texto>; ¿es el XML de /texto de la API del BOE?")

    ruta = _Ruta()
    pendientes: list[_Pendiente] = []

    for bloque in texto.findall("bloque"):
        tipo = bloque.get("tipo")
        if tipo == "firma":
            continue
        caducidad = _fecha(bloque.get("fecha_caducidad"))
        if caducidad is not None and caducidad <= hoy:
            log.info("%s: bloque %s caducado el %s; no se indexa", doc, bloque.get("id"), caducidad)
            continue
        version = _version_en_vigor(bloque, hoy)
        fecha = _fecha(version.get("fecha_vigencia"))
        id_bloque = bloque.get("id", "?")

        if tipo == "preambulo":
            actual = _Pendiente("preámbulo", "", [], id_bloque, fecha)
            pendientes.append(actual)
        elif tipo == "precepto":
            if bloque.get("titulo", "").startswith("Disposición"):
                ruta.cerrar_todo()
            # El nombre sale del <p class="articulo"> (o, si no lo hay, del atributo titulo del bloque).
            actual = _Pendiente(*_nombre_precepto(bloque.get("titulo", id_bloque)), ruta.lista(), id_bloque, fecha)
            pendientes.append(actual)
        else:  # encabezado: los artículos se van abriendo al encontrar su número
            actual = None
        sueltos: list[str] = []  # texto antes del primer artículo de un encabezado

        for elemento in version:
            clase = elemento.get("class")
            if elemento.tag == "blockquote":
                _registrar_nota(elemento, doc)
                continue
            if clase == "imagen" and actual is not None:
                actual.tiene_figuras = True
            if clase in CLASES_IGNORADAS:
                continue
            contenido = _texto_elemento(elemento)
            if not contenido:
                continue

            if clase in CLASES_ENCABEZADO:
                nivel, parte = CLASES_ENCABEZADO[clase]
                if parte == "num":
                    ruta.abrir(nivel, contenido)
                else:
                    ruta.completar(nivel, contenido)
                continue
            if clase == CLASE_SUBTITULO and tipo == "encabezado" and actual is None:
                ruta.subtitular(contenido)
                continue
            if clase == "articulo" and tipo == "precepto":
                pendientes[-1].seccion, pendientes[-1].titulo = _nombre_precepto(contenido)
                continue

            coincidencia = RE_ARTICULO.match(contenido) if tipo == "encabezado" else None
            if coincidencia and len(coincidencia["titulo"]) <= MAX_LARGO_TITULO:
                _cerrar_sueltos(sueltos, ruta, pendientes, id_bloque, fecha)
                actual = _Pendiente(
                    coincidencia["num"], coincidencia["titulo"].rstrip("."), ruta.lista(), id_bloque, fecha
                )
                pendientes.append(actual)
            elif actual is not None:
                actual.parrafos.append(contenido)
            else:
                sueltos.append(contenido)

        _cerrar_sueltos(sueltos, ruta, pendientes, id_bloque, fecha)

    return _a_secciones(pendientes, doc)


def _registrar_nota(nota: ET.Element, doc: str) -> None:
    """Las notas no se indexan; si traen una redacción anterior, se apunta (regla 2)."""
    contenido = _limpiar("".join(nota.itertext()))
    if coincidencia := RE_REDACCION_ANTERIOR.search(contenido):
        log.info("%s: descartada la redacción anterior de %s (venía en una nota de consolidación)", doc, coincidencia["num"])


def _cerrar_sueltos(
    sueltos: list[str], ruta: _Ruta, pendientes: list[_Pendiente], bloque: str, fecha: date | None
) -> None:
    """Texto de un encabezado que no pertenece a ningún artículo: subtítulo si es corto, sección si es largo."""
    if not sueltos:
        return
    junto = "\n".join(sueltos)
    if len(junto) <= MAX_LARGO_SUBTITULO:
        for suelto in sueltos:
            ruta.subtitular(suelto)
    else:
        # Se nombra por el nivel más concreto abierto: "ANEXO I. Definiciones" → seccion "anexo I", titulo "Definiciones".
        niveles = ruta.lista()
        nombre, _, titulo = (niveles[-1] if niveles else "texto").partition(". ")
        if nombre.upper().startswith("ANEXO"):
            nombre = "anexo" + nombre[len("ANEXO") :]
        pendientes.append(_Pendiente(nombre, titulo.rstrip("."), niveles[:-1], bloque, fecha, list(sueltos)))
    sueltos.clear()


def _a_secciones(pendientes: list[_Pendiente], doc: str) -> list[Seccion]:
    """Convierte lo acumulado en `Seccion`, resolviendo derogados y números repetidos (reglas 5 y 6)."""
    primera_vez: dict[str, _Pendiente] = {}
    secciones: list[Seccion] = []
    for p in pendientes:
        if not p.parrafos and p.tiene_figuras:
            p.parrafos = [TEXTO_SOLO_FIGURAS]
        if not p.parrafos:
            log.warning("%s: %s no tiene texto; se omite", doc, p.seccion)
            continue
        nombre = p.seccion
        if (anterior := primera_vez.get(nombre)) is not None:
            if anterior.bloque == p.bloque:
                # Mismo bloque y mismo número: dos redacciones del mismo artículo. Se queda la primera.
                log.warning("%s: %s aparece dos veces en el mismo bloque; se descarta la segunda", doc, nombre)
                continue
            nombre = f"{nombre} · {_desambiguador(p.ruta, anterior.ruta)}"
            log.warning("%s: número repetido en bloques distintos; el segundo se indexa como «%s»", doc, nombre)
        else:
            primera_vez[nombre] = p
        texto = "\n".join(p.parrafos)
        vigente = not RE_DEROGADO.match(texto.strip())
        if not vigente:
            log.info("%s: %s derogado (se indexa con vigente=False)", doc, nombre)
        secciones.append(
            Seccion(
                doc=doc, seccion=nombre, titulo=p.titulo, ruta=p.ruta, texto=texto, vigente=vigente, fecha_version=p.fecha
            )
        )
    return secciones

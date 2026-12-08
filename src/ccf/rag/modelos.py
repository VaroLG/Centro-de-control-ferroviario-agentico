"""Modelos del RAG (fase 6): qué sale de cada paso del indexado (docs/diseno_rag.md R4, R10).

El indexado va en tres pasos y cada uno tiene su modelo:

    archivo ──(cargador)──> Seccion ──(troceado)──> Fragmento ──(índice)──> búsqueda ──> Cita

- `Documento`: la ficha de catálogo de cada uno de los 7 documentos (qué es, de quién, dónde está).
- `Seccion`: una unidad ESTRUCTURAL completa tal como la entiende el propio documento: un artículo del
  BOE, un apartado numerado de un PDF, un desplegable de la web de Renfe. Es lo que devuelve un cargador.
  Todavía no se ha cortado por tamaño: un artículo larguísimo es UNA sección.
- `Fragmento`: el trozo que se indexa (R4). Una sección corta da un fragmento; una larga, varios con
  solapamiento. Lleva copiados los datos del documento (operador, ámbito…) para poder FILTRAR en Qdrant
  sin consultar nada más.
- `Cita`: lo mínimo para que una persona encuentre el texto original ("RCF, 2.1.2.7").

Decisiones (2026-12-04, con Álvaro):
- El identificador de sección sigue el formato del YAML de evaluación, para comparar directamente:
  rcf "2.1.2.7" · lsf/ue "art. 19" (Anexo I de la UE: "anexo I art. 3") · renfe_ccgt "Título IX · 2.4" ·
  Ouigo/Iryo "3.2.5" · puntualidad = título del desplegable. El título del apartado va aparte (`titulo`).
- El id del fragmento es "doc:seccion#n" (n = número de parte, desde 0): estable entre indexados mientras
  el documento no cambie, así que sirve de clave en Qdrant y en la evaluación.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field, computed_field

from ccf.processing.modelos import ModeloDominio

# Para qué sirve cada documento. Es un dato INTERNO para afinar la búsqueda, nunca para limitar quién ve
# qué: hay un solo chatbot para técnicos y viajeros (R1).
Ambito = Literal["circulacion", "sector", "viajeros"]
# Operadores con condiciones propias. Las normas generales (BOE, UE) no tienen operador (None).
OperadorRag = Literal["Renfe", "Ouigo", "Iryo"]
# Qué cargador sabe leer cada documento (R10: uno por formato).
Formato = Literal["boe_xml", "pdf_numerado", "renfe_html"]
# Librería que saca el texto de un PDF. Ninguna sirve para los cuatro (comprobado el 2026-12-04 contra
# pdftotext): pypdf lee bien UE, Renfe y Ouigo; pdfplumber es la única que no desordena los títulos de Iryo.
ExtractorPdf = Literal["pypdf", "pdfplumber"]

# Separador de la ruta legible: "RCF › Libro segundo › … › 2.1.2.7 Parada".
SEPARADOR_RUTA = " › "


class Documento(ModeloDominio):
    """Ficha de catálogo de un documento del corpus (R2). Las 7 fichas viven en `catalogo.py`."""

    clave: str  # "rcf", "renfe_ccgt"… (la misma que en el YAML de evaluación)
    titulo: str  # título completo, para mostrar en la cita
    titulo_corto: str  # "RCF", "Renfe (condiciones)"… primer elemento de la ruta
    archivo: str  # ruta relativa a data/knowledge_base/
    formato: Formato
    ambito: Ambito
    operador: OperadorRag | None = None
    fecha_version: date  # fecha de la versión del documento (vigor o descarga, ver catálogo)
    url_origen: str
    extractor: ExtractorPdf | None = None  # solo para PDF


class Seccion(ModeloDominio):
    """Unidad estructural completa de un documento, tal como sale del cargador (sin cortar por tamaño)."""

    doc: str  # clave del documento
    seccion: str  # identificador normalizado (formato del YAML, ver arriba)
    titulo: str = ""  # título propio del apartado, si lo tiene ("Parada", "Retrasos")
    # Niveles POR ENCIMA de la sección, de más general a más concreto, sin el documento ni la propia
    # sección: ["Libro segundo. Señales ferroviarias", "Capítulo 1. …", "Sección 2. …"].
    ruta: list[str] = Field(default_factory=list)
    texto: str = Field(min_length=1)  # texto limpio (sin notas de consolidación ni cabeceras de página)
    pagina: int | None = Field(default=None, ge=1)  # página donde empieza (solo documentos PDF)
    vigente: bool = True  # False = derogado (se indexa igual, pero se filtra por defecto, R8)
    fecha_version: date | None = None  # BOE: fecha de vigencia de la redacción usada; resto: la del documento

    @computed_field
    @property
    def encabezado(self) -> str:
        """Cómo se nombra la sección en la ruta: "2.1.2.7 Parada", "art. 19 Retrasos…"."""
        return f"{self.seccion} {self.titulo}".strip()


class Cita(ModeloDominio):
    """Dónde está el texto original. `texto` es la forma corta para mostrar al usuario."""

    doc: str
    titulo_doc: str
    seccion: str
    ruta: str
    pagina: int | None = None
    url_origen: str

    @computed_field
    @property
    def texto(self) -> str:
        """Ejemplos: "Reglamento de Circulación Ferroviaria, 2.1.2.7" · "…, art. 19 (pág. 19)"."""
        pagina = f" (pág. {self.pagina})" if self.pagina else ""
        return f"{self.titulo_doc}, {self.seccion}{pagina}"


class Fragmento(ModeloDominio):
    """Trozo que se indexa en Qdrant (R4). Lleva todo lo necesario para filtrar y para citar."""

    id: str  # "doc:seccion#n"
    doc: str
    titulo_doc: str
    ruta: str  # ruta legible completa, ya unida con SEPARADOR_RUTA (incluye el documento y la sección)
    seccion: str
    pagina: int | None = None
    ambito: Ambito
    operador: OperadorRag | None = None
    vigente: bool = True
    fecha_version: date | None = None
    url_origen: str
    parte: int = Field(default=0, ge=0)  # 0, 1, 2… si la sección se ha subdividido
    total_partes: int = Field(default=1, ge=1)
    # Texto del trozo SIN la ruta. La ruta se antepone solo al calcular el embedding (ver troceado.py):
    # así ayuda a la búsqueda ("¿qué dice el RCF de la señal de parada?") sin ensuciar lo que se muestra.
    texto: str = Field(min_length=1)

    def cita(self) -> Cita:
        return Cita(
            doc=self.doc,
            titulo_doc=self.titulo_doc,
            seccion=self.seccion,
            ruta=self.ruta,
            pagina=self.pagina,
            url_origen=self.url_origen,
        )


# =====================================================================================
# Búsqueda (busqueda.py): filtros y resultado
# =====================================================================================


class Filtros(ModeloDominio):
    """Qué fragmentos pueden salir en una búsqueda (R8). Por defecto: todos, de cualquier operador.

    Los derogados salen por defecto, MARCADOS (vigente=False). Cambio sobre R8 decidido con Álvaro el
    2026-12-04: en el índice no hay texto antiguo (los caducados no se indexan y de un derogado solo queda
    "(Derogado)"), así que no se puede dar nada derogado como vigente; y que algo esté derogado es un dato
    actual que el agente tiene que poder decir (pregunta T11).
    """

    solo_vigentes: bool = False  # True = excluir también los derogados
    # Operador con el que viaja el usuario: entran SUS condiciones y las normas generales (BOE, UE), que
    # obligan a todos; quedan fuera las de los otros operadores. Decidido con Álvaro el 2026-12-04.
    operador: OperadorRag | None = None


class FragmentoEncontrado(ModeloDominio):
    fragmento: Fragmento
    puntuacion: float  # la de la reordenación (0-1) si la hubo; si no, la de la fusión RRF
    puntuacion_fusion: float  # la de la fusión RRF de Qdrant (para comparar en el notebook 06)

    @computed_field
    @property
    def cita(self) -> Cita:
        return self.fragmento.cita()


class ResultadoBusqueda(ModeloDominio):
    """Lo que devuelve `buscar()`: los fragmentos con su cita, o un rechazo explicado."""

    pregunta: str
    fragmentos: list[FragmentoEncontrado] = Field(default_factory=list)  # vacío si se rechaza
    rechazada: bool = False
    motivo_rechazo: str | None = None
    mejor_puntuacion: float | None = None  # se guarda aunque se rechace: es lo que calibra el umbral
    umbral: float | None = None
    # False si no hay umbral (RAG_UMBRAL_RECHAZO=ninguno o sin reordenador): entonces nunca se rechaza.
    umbral_calibrado: bool = False
    configuracion: dict[str, str] = Field(default_factory=dict)  # embedder, léxico y reordenador usados

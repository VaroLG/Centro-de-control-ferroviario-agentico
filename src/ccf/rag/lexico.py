"""Parte LÉXICA de la búsqueda híbrida: texto → vector disperso (docs/diseno_rag.md R6, R7, R8).

La búsqueda semántica (embeddings.py) entiende paráfrasis ("llegué una hora tarde" ≈ "retraso de 60
minutos"), pero falla con términos exactos: siglas (LTV, ASFA), códigos de señal (FF7B) o números de
artículo (2.1.2.7). Para eso está la parte léxica, que busca por PALABRAS. Hay dos candidatas, configurables
con LEXICO_TIPO. El notebook 06 §3 (2026-12-08) vio que NINGUNA ayuda con los tres modelos probados, ni
siquiera en las preguntas de términos exactos, así que por defecto la búsqueda es solo densa (LEXICO_TIPO=ninguno).
El índice sigue llevando BM25 (barato) por si se quiere volver a activar sin reindexar.

- `CodificadorBM25`: BM25 clásico, escrito aquí (decidido con Álvaro el 2026-12-04).
- `CodificadorDispersoBgeM3`: el vector disperso que aprende bge-m3 (pesos por palabra aprendidos).

Las dos devuelven un `VectorDisperso` (solo las posiciones distintas de cero: índices + valores) que se
guarda en Qdrant junto al vector denso del mismo fragmento. Así Qdrant puede hacer él solo la fusión RRF.

Cómo se reparte BM25 entre este módulo y Qdrant. La puntuación de un documento d para una consulta q es

    BM25(q, d) = Σ_{t en q}  IDF(t) · tf(t,d)·(k1+1) / (tf(t,d) + k1·(1 − b + b·|d|/media|d|))

- La fracción (la parte del DOCUMENTO: cuántas veces sale t, con saturación k1 y corrección por longitud b)
  la calcula `CodificadorBM25` y es el valor del vector disperso del documento.
- El IDF (lo rara que es t en el corpus) lo calcula QDRANT al buscar (colección con `modifier=IDF`): así
  no hay que guardar ni recalcular un vocabulario cuando cambia el corpus.
- La consulta lleva un 1 por cada palabra distinta: el producto escalar suma exactamente la fórmula de arriba.

Normalización de las palabras (decidida con Álvaro el 2026-12-04):
1. minúsculas; los números con puntos y los códigos ("2.1.2.7", "19.10", "4et1.1.1.1") quedan como UNA palabra;
2. fuera las palabras vacías ("de", "la", "que"…), salvo las negaciones "no", "sin", "ni": en normativa
   cambian el sentido ("sin derecho a reembolso");
3. raíz con Snowball en español (PyStemmer): "indemnizaciones" → "indemniz" (solo palabras sin dígitos);
4. fuera las tildes DESPUÉS de sacar la raíz (el algoritmo de Snowball las necesita): así "indemnizacion"
   escrito sin tilde encuentra "indemnización".
Cada palabra normalizada se convierte en un índice entero con un hash estable (md5): no hace falta guardar
un vocabulario, y en ~2.000 millones de posiciones las colisiones son despreciables para este corpus.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

from ccf import config

K1 = 1.2  # saturación de la frecuencia: a partir de unas pocas apariciones, una más apenas suma
B = 0.75  # cuánto penaliza ser más largo que la media (0 = nada, 1 = proporcional)


@dataclass(frozen=True)
class VectorDisperso:
    """Solo las posiciones con valor: Qdrant lo recibe tal cual (SparseVector(indices, values))."""

    indices: list[int]
    valores: list[float]


class CodificadorLexico(Protocol):
    nombre: str
    # True si Qdrant debe aplicar el IDF al buscar (BM25). El disperso de bge-m3 ya trae los pesos finales.
    usa_idf: bool
    vector: str  # nombre del vector en la colección ("bm25" / "disperso"): pueden convivir los dos

    def vectores_documentos(self, textos: Sequence[str]) -> list[VectorDisperso]: ...

    def vector_consulta(self, texto: str) -> VectorDisperso: ...


# =====================================================================================
# Normalización (tokenizador)
# =====================================================================================

# Palabras vacías: lista de Snowball para el español SIN las negaciones "no", "sin" y "ni" (ver arriba).
PALABRAS_VACIAS = frozenset(
    """
    de la que el en y a los del se las por un para con una su al lo como más pero sus le ya o este sí
    porque esta entre cuando muy también me hasta hay donde quien desde todo nos durante todos uno les
    contra otros ese eso ante ellos e esto mí antes algunos qué unos yo otro otras otra él tanto esa
    estos mucho quienes nada muchos cual poco ella estar estas algunas algo nosotros mi mis tú te ti tu
    tus ellas nosotras vosotros vosotras os mío mía míos mías tuyo tuya tuyos tuyas suyo suya suyos
    suyas nuestro nuestra nuestros nuestras vuestro vuestra vuestros vuestras esos esas estoy estás está
    estamos estáis están esté estés estemos estéis estén estaré estarás estará estaremos estaréis
    estarán estaría estarías estaríamos estaríais estarían estaba estabas estábamos estabais estaban
    estuve estuviste estuvo estuvimos estuvisteis estuvieron estuviera estuvieras estuviéramos
    estuvierais estuvieran estuviese estuvieses estuviésemos estuvieseis estuviesen estando estado
    estada estados estadas estad he has ha hemos habéis han haya hayas hayamos hayáis hayan habré habrás
    habrá habremos habréis habrán habría habrías habríamos habríais habrían había habías habíamos
    habíais habían hube hubiste hubo hubimos hubisteis hubieron hubiera hubieras hubiéramos hubierais
    hubieran hubiese hubieses hubiésemos hubieseis hubiesen habiendo habido habida habidos habidas soy
    eres es somos sois son sea seas seamos seáis sean seré serás será seremos seréis serán sería serías
    seríamos seríais serían era eras éramos erais eran fui fuiste fue fuimos fuisteis fueron fuera
    fueras fuéramos fuerais fueran fuese fueses fuésemos fueseis fuesen siendo sido tengo tienes tiene
    tenemos tenéis tienen tenga tengas tengamos tengáis tengan tendré tendrás tendrá tendremos tendréis
    tendrán tendría tendrías tendríamos tendríais tendrían tenía tenías teníamos teníais tenían tuve
    tuviste tuvo tuvimos tuvisteis tuvieron tuviera tuvieras tuviéramos tuvierais tuvieran tuviese
    tuvieses tuviésemos tuvieseis tuviesen teniendo tenido tenida tenidos tenidas tened
    """.split()  # noqa: SIM905 (una cadena partida se lee mejor que 300 comillas)
)
NEGACIONES = frozenset({"no", "sin", "ni"})
assert not PALABRAS_VACIAS & NEGACIONES  # que nadie las vuelva a meter sin darse cuenta

# Un número o código con puntos ("2.1.2.7", "19.10", "4ET1.1.1.1") o una palabra. \w ya incluye ñ y tildes.
RE_PALABRA = re.compile(r"\w+(?:\.\w+)+|\w+")
SIN_TILDES = str.maketrans("áéíóúüàèìòù", "aeiouuaeiou")  # la ñ se conserva: "año" ≠ "ano"


@lru_cache(maxsize=1)
def _stemmer() -> Any:
    """Stemmer de Snowball en español. Import dentro: PyStemmer es del extra `rag`."""
    import Stemmer

    return Stemmer.Stemmer("spanish")


def normalizar_palabras(texto: str) -> list[str]:
    """Texto → palabras normalizadas (pasos 1-4 del docstring), en orden y con repeticiones."""
    stemmer = _stemmer()
    salida: list[str] = []
    for palabra in RE_PALABRA.findall(texto.lower()):
        if palabra in PALABRAS_VACIAS:
            continue
        if not any(c.isdigit() for c in palabra) and "." not in palabra:
            if len(palabra) < 2:
                continue  # letras sueltas de listas: "a)", "b)"
            palabra = stemmer.stemWord(palabra)
        salida.append(palabra.translate(SIN_TILDES))
    return salida


def indice_de(palabra: str) -> int:
    """Índice estable de una palabra: los 31 primeros bits de su md5 (Qdrant usa enteros sin signo de 32 bits)."""
    return int(hashlib.md5(palabra.encode("utf-8")).hexdigest()[:8], 16) & 0x7FFFFFFF


def _vector(pesos: dict[int, float]) -> VectorDisperso:
    indices = sorted(pesos)
    return VectorDisperso(indices=indices, valores=[pesos[i] for i in indices])


# =====================================================================================
# BM25
# =====================================================================================


class CodificadorBM25:
    """BM25 repartido con Qdrant (ver docstring del módulo): aquí la parte del documento, allí el IDF."""

    usa_idf = True
    vector = "bm25"  # nombre del vector disperso en la colección de Qdrant

    def __init__(self, k1: float = K1, b: float = B) -> None:
        self.k1, self.b = k1, b
        self.nombre = f"bm25:k1={k1},b={b}"

    def vectores_documentos(self, textos: Sequence[str]) -> list[VectorDisperso]:
        """Vectores de TODO el corpus a la vez: la longitud media se calcula sobre estos textos.

        `ccf-indexar` reconstruye el índice entero, así que la media siempre corresponde al corpus indexado.
        """
        palabras = [normalizar_palabras(t) for t in textos]
        media = (sum(len(p) for p in palabras) / len(palabras)) if palabras else 0.0
        vectores = []
        for doc in palabras:
            correccion = self.k1 * (1 - self.b + self.b * len(doc) / media) if media else self.k1
            pesos: dict[int, float] = {}
            for palabra, tf in Counter(doc).items():
                indice = indice_de(palabra)
                pesos[indice] = pesos.get(indice, 0.0) + tf * (self.k1 + 1) / (tf + correccion)
            vectores.append(_vector(pesos))
        return vectores

    def vector_consulta(self, texto: str) -> VectorDisperso:
        """Un 1 por palabra distinta: Qdrant multiplica por el peso del documento y por el IDF."""
        return _vector({indice_de(p): 1.0 for p in normalizar_palabras(texto)})


# =====================================================================================
# Disperso de bge-m3 (FlagEmbedding)
# =====================================================================================


def _cargar_bge_m3(modelo: str) -> Any:
    try:
        from FlagEmbedding import BGEM3FlagModel
    except ImportError as error:
        raise ImportError("Falta FlagEmbedding: `uv sync --extra rag --extra rag-modelos`") from error
    return BGEM3FlagModel(modelo, use_fp16=False, devices="cpu")  # fp16 solo compensa en GPU


class CodificadorDispersoBgeM3:
    """Pesos por palabra que aprende bge-m3 ("lexical weights"). Sus índices son los del tokenizador del modelo.

    El mismo cálculo vale para documentos y consultas, y los pesos ya son finales: Qdrant no aplica IDF.
    `cargador` solo existe para los tests (modelo falso sin FlagEmbedding).
    """

    usa_idf = False
    vector = "disperso"

    def __init__(
        self, modelo: str = "BAAI/bge-m3", tamano_lote: int = 16, cargador: Callable[[str], Any] = _cargar_bge_m3
    ) -> None:
        self.modelo = modelo
        self.nombre = f"disperso:{modelo}"
        self.tamano_lote = tamano_lote
        self._cargador = cargador
        self._flag: Any = None

    def _codificar(self, textos: Sequence[str]) -> list[VectorDisperso]:
        if self._flag is None:
            self._flag = self._cargador(self.modelo)
        salida = self._flag.encode(
            list(textos), batch_size=self.tamano_lote, return_dense=False, return_sparse=True, return_colbert_vecs=False
        )
        # lexical_weights: una lista de diccionarios {id_del_token (texto): peso}.
        return [_vector({int(t): float(p) for t, p in pesos.items()}) for pesos in salida["lexical_weights"]]

    def vectores_documentos(self, textos: Sequence[str]) -> list[VectorDisperso]:
        return self._codificar(textos)

    def vector_consulta(self, texto: str) -> VectorDisperso:
        return self._codificar([texto])[0]


def crear_codificador_lexico(tipo: str | None = None) -> CodificadorLexico | None:
    """El que dice LEXICO_TIPO, o el que se pida. None con 'ninguno' (el valor por defecto): solo denso."""
    tipo = (tipo or config.lexico_tipo()).lower()
    if tipo == "ninguno":
        return None
    if tipo == "bm25":
        return CodificadorBM25()
    if tipo == "disperso":
        return CodificadorDispersoBgeM3()
    raise ValueError(f"LEXICO_TIPO desconocido: {tipo!r} (vale: ninguno, bm25, disperso)")

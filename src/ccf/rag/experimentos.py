"""Experimentos del notebook 06: indexar y evaluar configuraciones del RAG por BLOQUES (diseno_rag R12).

Por qué no se hace dentro del notebook: en CPU, indexar 1.445 trozos con cada modelo y pasar 76 preguntas
por el reordenador tarda bastante. Aquí se calcula en segundo plano (`scripts/evaluar_rag.py`) y se deja
TODO en disco; el notebook 06 solo lee esos archivos y hace tablas, gráficas y la conclusión.

Bloques (decididos con Álvaro el 2026-12-04; uno por modelo para tener resultados completos cuanto antes):

    B1  bge-m3    reindexar con BM25 + disperso → denso, +BM25, +disperso   × {sin, con reordenación} = 6
    B2  e5-large  indexar con BM25              → denso, +BM25              × {sin, con}              = 4
    B3  Qwen3     indexar con BM25              → denso, +BM25              × {sin, con}              = 4
    B4  latencia  la ganadora (--config) ± reordenación, SIN caché y tras calentar los modelos
    B5  tamaños   la ganadora con otros tamaños de trozo (--tamanos), cada uno en data/vectorstore_t<N>
    B6  reordenadores más rápidos: bge-reranker con 10 candidatos y gte-multilingual-reranker-base, medidos
        como B4 (sin caché, calidad y latencia a la vez). Añadido el 2026-12-08: con 20 candidatos,
        bge-reranker tarda ~27 s por pregunta en CPU.

Tres ideas para que cueste poco:
1. Una sola búsqueda da las DOS variantes. Se piden los 20 primeros de la fusión RRF: "sin reordenación"
   son los 5 primeros tal cual; "con reordenación", los 5 mejores según el reordenador. Es exactamente lo
   que haría `Buscador` en cada caso (hay un test que lo comprueba), pero buscando una vez.
2. Caché del reordenador en disco: muchos candidatos se repiten entre configuraciones (la misma pregunta
   con el mismo trozo). La clave es el TEXTO del trozo, no su id: en B5 el mismo id tiene otro texto.
3. Reanudable: cada configuración se guarda al acabar (`<nombre>.jsonl` + `<nombre>.ficha.json`, la ficha
   la última: si existe, la configuración está completa). Relanzar un bloque se salta lo hecho, y tampoco
   reindexa si la ficha del índice (indice.json) ya cuadra. Si el YAML gana preguntas (X15, 2026-12-08),
   relanzar el bloque busca SOLO las nuevas y las añade a cada archivo.

Corregir una pregunta que ya está (otra referencia, otro tipo) no necesita volver a buscar: el notebook
recalcula las métricas desde el ranking guardado (`evaluacion.recalcular`).

La ganadora la elige Álvaro mirando el notebook (con 76 preguntas las diferencias pequeñas engañan, riesgo
§7 de diseno_rag) y se la pasa a B4 y B5 con su nombre: `bge-m3__bm25__rr`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any, Literal, Protocol

from ccf.processing.modelos import ModeloDominio
from ccf.rag.embeddings import Embedder
from ccf.rag.evaluacion import PreguntaEvaluacion, ResultadoPregunta, fila_de_resultado, recalcular, resumen
from ccf.rag.lexico import CodificadorLexico
from ccf.rag.modelos import Fragmento, FragmentoEncontrado, ResultadoBusqueda
from ccf.rag.troceado import SOLAPAMIENTO, TAMANO_MAXIMO, texto_para_indexar

log = logging.getLogger(__name__)

CARPETA_RESULTADOS = Path("data/evaluacion/resultados")  # relativa a la raíz del repo
CARPETA_BASE = Path("data")  # aquí cuelgan vectorstore/ y vectorstore_t<N>/
A_REORDENAR = 20  # los 20 primeros de la fusión (como busqueda.A_REORDENAR)
K = 5

# Nombre corto (el de los archivos de resultados) → modelo de Hugging Face (R5).
MODELOS = {
    "bge-m3": "BAAI/bge-m3",
    "e5-large": "intfloat/multilingual-e5-large",
    "qwen3-0.6b": "Qwen/Qwen3-Embedding-0.6B",
}
TipoLexico = Literal["ninguno", "bm25", "disperso"]

# Qué modelo y qué partes léxicas evalúa cada bloque de modelo. El disperso solo con bge-m3: es SU vector.
PLAN: dict[str, tuple[str, list[TipoLexico]]] = {
    "B1": ("bge-m3", ["ninguno", "bm25", "disperso"]),
    "B2": ("e5-large", ["ninguno", "bm25"]),
    "B3": ("qwen3-0.6b", ["ninguno", "bm25"]),
}
BLOQUES = (*PLAN, "B4", "B5", "B6")

# Reordenadores: nombre corto (el de los archivos) → modelo de Hugging Face. "rr" a secas = bge con 20 candidatos.
REORDENADORES = {
    "bge": "BAAI/bge-reranker-v2-m3",
    "gte": "Alibaba-NLP/gte-multilingual-reranker-base",
}
REORDENADOR_POR_DEFECTO = "bge"
# B6: (reordenador, candidatos) que se comparan con la ganadora de B4 (bge, 20).
PLAN_B6 = [("bge", 10), ("gte", A_REORDENAR)]


# =====================================================================================
# Configuración: qué se evalúa y cómo se llama
# =====================================================================================


class Configuracion(ModeloDominio):
    """Una configuración del §3: modelo × parte léxica × reordenación (× tamaño de trozo en B5).

    Su `nombre` es también el nombre de sus archivos: "bge-m3__bm25__rr", "e5-large__ninguno__sinrr",
    "bge-m3__bm25__rr__t1000". Con dos guiones bajos de separador porque los modelos llevan guiones.
    La reordenación puede llevar reordenador y candidatos (B6): "rr-gte" (gte, 20), "rr-bge-c10" (bge, 10);
    "rr" a secas es bge con 20, así que los nombres de B1-B5 no cambian.
    """

    corto: str  # clave de MODELOS
    lexico: TipoLexico
    reordenacion: bool
    tamano: int | None = None  # None = el índice de siempre (data/vectorstore, tamaño por defecto)
    reordenador: str = REORDENADOR_POR_DEFECTO  # clave de REORDENADORES (solo cuenta si reordenacion)
    candidatos: int = A_REORDENAR  # cuántos de la fusión pasan por el reordenador

    @property
    def modelo(self) -> str:
        return MODELOS[self.corto]

    @property
    def modelo_reordenador(self) -> str:
        return REORDENADORES[self.reordenador]

    @property
    def _parte_reordenacion(self) -> str:
        if not self.reordenacion:
            return "sinrr"
        parte = "rr" if self.reordenador == REORDENADOR_POR_DEFECTO else f"rr-{self.reordenador}"
        if self.candidatos != A_REORDENAR:
            parte = f"rr-{self.reordenador}-c{self.candidatos}"
        return parte

    @property
    def nombre(self) -> str:
        partes = [self.corto, self.lexico, self._parte_reordenacion]
        if self.tamano is not None:
            partes.append(f"t{self.tamano}")
        return "__".join(partes)

    @classmethod
    def desde_nombre(cls, nombre: str) -> Configuracion:
        partes = nombre.split("__")
        if len(partes) not in (3, 4):
            raise ValueError(f"Nombre de configuración no válido: {nombre!r} (ejemplo: bge-m3__bm25__rr)")
        corto, lexico, rr, *resto = partes
        if corto not in MODELOS:
            raise ValueError(f"Nombre de modelo desconocido en {nombre!r}: usa uno de {sorted(MODELOS)}")
        if lexico not in ("ninguno", "bm25", "disperso") or not (rr == "sinrr" or rr.split("-")[0] == "rr"):
            raise ValueError(f"Nombre de configuración no válido: {nombre!r} (léxico ninguno|bm25|disperso, rr|sinrr)")
        tamano = int(resto[0].removeprefix("t")) if resto else None
        # "rr", "rr-gte", "rr-bge-c10": reordenador y candidatos opcionales.
        _, *detalle = rr.split("-") if rr != "sinrr" else ("sinrr",)
        reordenador = detalle[0] if detalle else REORDENADOR_POR_DEFECTO
        if reordenador not in REORDENADORES:
            raise ValueError(f"Nombre de reordenador desconocido en {nombre!r}: usa uno de {sorted(REORDENADORES)}")
        candidatos = int(detalle[1].removeprefix("c")) if len(detalle) > 1 else A_REORDENAR
        return cls(corto=corto, lexico=lexico, reordenacion=rr != "sinrr", tamano=tamano,  # type: ignore[arg-type]
                   reordenador=reordenador, candidatos=candidatos)  # fmt: skip

    def con_reordenacion(self, si: bool) -> Configuracion:
        return self.model_copy(update={"reordenacion": si})

    def vectorstore(self, base: Path = CARPETA_BASE) -> Path:
        """Carpeta del índice: la de siempre, o una aparte por tamaño para no borrar la buena (B5)."""
        return Path(base) / ("vectorstore" if self.tamano is None else f"vectorstore_t{self.tamano}")

    def descripcion(self) -> dict[str, Any]:
        extra = {"modelo_reordenador": self.modelo_reordenador} if self.reordenacion else {}
        return {"nombre": self.nombre, "modelo": self.modelo, **extra, **self.model_dump()}


# =====================================================================================
# Caché del reordenador
# =====================================================================================


class _Reordenador(Protocol):
    nombre: str

    def puntuar(self, pregunta: str, textos: Sequence[str]) -> list[float]: ...


class CacheReordenador:
    """Envuelve un reordenador y guarda en un JSONL cada puntuación ya calculada.

    Se usa igual que el reordenador (mismo `nombre` y `puntuar`). La clave junta modelo, pregunta y TEXTO
    del trozo: si cambia cualquiera de los tres, se vuelve a puntuar. El archivo solo crece (una línea por
    puntuación nueva), así que si el proceso se corta no se pierde lo ya calculado.
    """

    def __init__(self, reordenador: _Reordenador, archivo: Path) -> None:
        self.reordenador, self.archivo = reordenador, Path(archivo)
        self.nombre = reordenador.nombre
        self.aciertos = self.fallos = 0
        self._puntos: dict[str, float] = {}
        if self.archivo.exists():
            for linea in self.archivo.read_text(encoding="utf-8").splitlines():
                if linea.strip():
                    dato = json.loads(linea)
                    self._puntos[dato["clave"]] = dato["puntuacion"]

    def _clave(self, pregunta: str, texto: str) -> str:
        # \x1f (separador de unidades) no aparece en los textos: "a"+"bc" y "ab"+"c" no dan la misma clave.
        return hashlib.sha256(f"{self.nombre}\x1f{pregunta}\x1f{texto}".encode()).hexdigest()

    def puntuar(self, pregunta: str, textos: Sequence[str]) -> list[float]:
        claves = [self._clave(pregunta, t) for t in textos]
        faltan = [i for i, c in enumerate(claves) if c not in self._puntos]
        self.aciertos += len(textos) - len(faltan)
        self.fallos += len(faltan)
        if faltan:
            nuevos = self.reordenador.puntuar(pregunta, [textos[i] for i in faltan])  # de una vez: más rápido
            self.archivo.parent.mkdir(parents=True, exist_ok=True)
            with self.archivo.open("a", encoding="utf-8") as f:
                for i, p in zip(faltan, nuevos, strict=True):
                    self._puntos[claves[i]] = p
                    f.write(json.dumps({"clave": claves[i], "puntuacion": p}) + "\n")
        return [self._puntos[c] for c in claves]


# =====================================================================================
# Una recuperación, dos variantes
# =====================================================================================


def recuperar(
    cliente: Any,
    embedder: Embedder,
    lexico: CodificadorLexico | None,
    reordenador: _Reordenador,
    preguntas: Sequence[PreguntaEvaluacion],
    ruta_fichas: Path | None = None,
    a_reordenar: int = A_REORDENAR,
    k: int = K,
) -> tuple[list[ResultadoPregunta], list[ResultadoPregunta]]:
    """(filas sin reordenación, filas con reordenación) de las mismas preguntas, buscando UNA vez cada una.

    Latencias: "sin" = lo que tarda la búsqueda; "con" = búsqueda + reordenación. Solo valen como medida
    si el reordenador no tiene caché y los modelos ya estaban cargados (bloque B4).
    """
    from ccf.rag.busqueda import Buscador  # import dentro: busqueda importa qdrant_client (extra `rag`)

    # Sin reordenador, Buscador devuelve la fusión RRF tal cual: pidiendo k=20 tenemos los candidatos.
    buscador = Buscador(cliente, embedder, lexico, None, ruta_fichas=ruta_fichas, a_reordenar=a_reordenar)
    configuracion_con = {**buscador.configuracion, "reordenador": reordenador.nombre}
    filas_sin, filas_con = [], []
    for p in preguntas:
        inicio = time.perf_counter()
        fusion = buscador.buscar(p.pregunta, k=a_reordenar)
        t_busqueda = time.perf_counter() - inicio
        sin = fusion.model_copy(update={"fragmentos": fusion.fragmentos[:k]})

        inicio = time.perf_counter()
        if fusion.rechazada:  # ningún fragmento cumple los filtros: igual en las dos variantes
            con = fusion.model_copy(update={"configuracion": configuracion_con})
        else:
            # Igual que Buscador: el reordenador lee ruta + texto, y sorted() es estable, así que en caso
            # de empate se mantiene el orden de la fusión.
            puntos = reordenador.puntuar(p.pregunta, [texto_para_indexar(e.fragmento) for e in fusion.fragmentos])
            reordenados = sorted(
                (FragmentoEncontrado(fragmento=e.fragmento, puntuacion=pt, puntuacion_fusion=e.puntuacion_fusion)
                 for e, pt in zip(fusion.fragmentos, puntos, strict=True)),
                key=lambda e: e.puntuacion,
                reverse=True,
            )  # fmt: skip
            con = ResultadoBusqueda(pregunta=p.pregunta, fragmentos=reordenados[:k], configuracion=configuracion_con,
                                    mejor_puntuacion=reordenados[0].puntuacion)  # fmt: skip
        t_reordenacion = time.perf_counter() - inicio

        filas_sin.append(fila_de_resultado(p, sin, t_busqueda, k))
        filas_con.append(fila_de_resultado(p, con, t_busqueda + t_reordenacion, k))
    return filas_sin, filas_con


# =====================================================================================
# Resultados en disco
# =====================================================================================


def _versiones() -> dict[str, str | None]:
    """Versiones de las librerías que cambian los números (para poder explicar una diferencia futura)."""
    versiones: dict[str, str | None] = {}
    for paquete in ("torch", "sentence-transformers", "FlagEmbedding", "qdrant-client", "PyStemmer"):
        try:
            versiones[paquete] = metadata.version(paquete)
        except metadata.PackageNotFoundError:
            versiones[paquete] = None
    return versiones


def ya_hecho(carpeta: Path, nombre: str) -> bool:
    return (carpeta / f"{nombre}.jsonl").exists() and (carpeta / f"{nombre}.ficha.json").exists()


def leer_filas(carpeta: Path, nombre: str) -> list[ResultadoPregunta]:
    """Las filas guardadas de una configuración ([] si no está completa)."""
    if not ya_hecho(carpeta, nombre):
        return []
    lineas = (carpeta / f"{nombre}.jsonl").read_text(encoding="utf-8").splitlines()
    return [ResultadoPregunta.model_validate_json(linea) for linea in lineas if linea.strip()]


def preguntas_que_faltan(carpeta: Path, configuracion: Configuracion,
                         preguntas: Sequence[PreguntaEvaluacion]) -> list[PreguntaEvaluacion]:  # fmt: skip
    """Las preguntas del YAML que no están en los archivos de las DOS variantes (sin y con reordenación)."""
    guardadas = [{f.id for f in leer_filas(carpeta, c.nombre)} for c in (configuracion.con_reordenacion(False),
                                                                         configuracion.con_reordenacion(True))]  # fmt: skip
    en_las_dos = guardadas[0] & guardadas[1]
    return [p for p in preguntas if p.id not in en_las_dos]


def guardar(carpeta: Path, configuracion: Configuracion, filas: Sequence[ResultadoPregunta], **ficha: Any) -> None:
    """Una fila por pregunta en <nombre>.jsonl y, AL FINAL, la ficha (marca de configuración completa)."""
    carpeta.mkdir(parents=True, exist_ok=True)
    nombre = configuracion.nombre
    with (carpeta / f"{nombre}.jsonl").open("w", encoding="utf-8") as f:
        for fila in filas:
            f.write(fila.model_dump_json() + "\n")
    datos = {"configuracion": configuracion.descripcion(), "fecha": datetime.now(UTC).isoformat(),
             "versiones": _versiones(), "preguntas": len(filas), "resumen": resumen(filas), **ficha}  # fmt: skip
    (carpeta / f"{nombre}.ficha.json").write_text(
        json.dumps(datos, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    r = datos["resumen"]
    log.info(
        "%-32s Recall@5 %.2f · MRR %.2f · nDCG@5 %.2f", nombre, r["recall@5"] or 0, r["mrr"] or 0, r["ndcg@5"] or 0
    )


# =====================================================================================
# Modelos y corpus (lo único que toca el exterior; los tests ponen falsos)
# =====================================================================================


class Fabrica(Protocol):
    def embedder(self, modelo: str) -> Embedder: ...
    def lexico(self, tipo: str) -> CodificadorLexico: ...
    def reordenador(self, modelo: str) -> _Reordenador: ...
    def fragmentos(self, tamano: int, solapamiento: int) -> list[Fragmento]: ...


class FabricaReal:
    """Modelos locales (se descargan de Hugging Face la primera vez) y el corpus de data/knowledge_base."""

    def embedder(self, modelo: str) -> Embedder:
        from ccf.rag.embeddings import crear_embedder

        return crear_embedder("local", modelo)

    def lexico(self, tipo: str) -> CodificadorLexico:
        from ccf.rag.lexico import crear_codificador_lexico

        return crear_codificador_lexico(tipo)

    def reordenador(self, modelo: str) -> _Reordenador:
        from ccf.rag.busqueda import ReordenadorLocal

        return ReordenadorLocal(modelo)

    def fragmentos(self, tamano: int, solapamiento: int) -> list[Fragmento]:
        from ccf.rag.catalogo import CARPETA_KNOWLEDGE_BASE, DOCUMENTOS
        from ccf.rag.indexar import fragmentos_del_corpus

        return fragmentos_del_corpus(list(DOCUMENTOS.values()), CARPETA_KNOWLEDGE_BASE, tamano, solapamiento)


# =====================================================================================
# Índices
# =====================================================================================


def _indice_listo(cliente: Any, embedder: Embedder, lexicos: Sequence[CodificadorLexico], tamano: int,
                  solapamiento: int, ruta: Path) -> Any:  # fmt: skip
    """La ficha del índice si ya sirve tal cual (mismo modelo, partes léxicas y troceado); si no, None."""
    from ccf.rag.indice import leer_fichas, nombre_coleccion

    ficha = leer_fichas(ruta).get(nombre_coleccion(embedder))
    sirve = (
        ficha is not None
        and ficha.embedder == embedder.nombre
        and all(ficha.lexicos.get(lex.vector) == lex.nombre for lex in lexicos)
        and (ficha.tamano_maximo, ficha.solapamiento) == (tamano, solapamiento)
        and cliente.collection_exists(ficha.coleccion)
    )
    return ficha if sirve else None


def _asegurar_indice(cliente: Any, embedder: Embedder, lexicos: Sequence[CodificadorLexico], tamano: int,
                     solapamiento: int, ruta: Path, fabrica: Fabrica) -> Any:  # fmt: skip
    from ccf.rag.indice import indexar

    ficha = _indice_listo(cliente, embedder, lexicos, tamano, solapamiento, ruta)
    if ficha is not None:
        log.info("Índice %s ya listo en %s: no se reindexa", ficha.coleccion, ruta)
        return ficha
    log.info("Indexando con %s (%s) en %s, trozos de %d / solapamiento %d…",
             embedder.nombre, ", ".join(lex.nombre for lex in lexicos), ruta, tamano, solapamiento)  # fmt: skip
    inicio = time.perf_counter()
    ficha = indexar(fabrica.fragmentos(tamano, solapamiento), embedder, lexicos, cliente, tamano, solapamiento, ruta)
    log.info("Indexado en %.1f min", (time.perf_counter() - inicio) / 60)
    return ficha


def solapamiento_para(tamano: int) -> int:
    """B5: el solapamiento crece con el trozo en la misma proporción que el de partida (200 / 1.500 ≈ 13 %)."""
    return round(tamano * SOLAPAMIENTO / TAMANO_MAXIMO)


# =====================================================================================
# Bloques
# =====================================================================================


def ejecutar_bloque(
    bloque: str,
    config: str | None = None,
    tamanos: Sequence[int] = (),
    *,
    fabrica: Fabrica | None = None,
    preguntas: Sequence[PreguntaEvaluacion] | None = None,
    carpeta_resultados: Path = CARPETA_RESULTADOS,
    carpeta_base: Path = CARPETA_BASE,
    calentamiento: int = 3,
) -> list[str]:
    """Ejecuta un bloque y devuelve los nombres de las configuraciones que ha guardado (vacío si ya estaba)."""
    from ccf.rag.evaluacion import cargar_preguntas

    if bloque not in BLOQUES:
        raise ValueError(f"Bloque desconocido: {bloque!r} (usa {', '.join(BLOQUES)})")
    if bloque in ("B4", "B5", "B6") and not config:
        raise ValueError(f"{bloque} necesita la configuración ganadora: --config bge-m3__bm25__rr")
    if bloque == "B5" and not tamanos:
        raise ValueError("B5 necesita los tamaños de trozo que propone el §1 del notebook: --tamanos 1000 2000")
    fabrica = fabrica or FabricaReal()
    preguntas = list(preguntas) if preguntas is not None else cargar_preguntas()
    carpeta_resultados, carpeta_base = Path(carpeta_resultados), Path(carpeta_base)

    if bloque in PLAN:
        corto, lexicos = PLAN[bloque]
        trabajos = [Configuracion(corto=corto, lexico=lex, reordenacion=True) for lex in lexicos]
        return _evaluar_con_cache(trabajos, fabrica, preguntas, carpeta_resultados, carpeta_base,
                                  TAMANO_MAXIMO, SOLAPAMIENTO, bloque)  # fmt: skip
    ganadora = Configuracion.desde_nombre(config or "")
    if bloque == "B5":
        hechas = []
        for tamano in tamanos:
            trabajo = ganadora.model_copy(update={"tamano": tamano, "reordenacion": True})
            hechas += _evaluar_con_cache([trabajo], fabrica, preguntas, carpeta_resultados, carpeta_base,
                                         tamano, solapamiento_para(tamano), bloque)  # fmt: skip
        return hechas
    if bloque == "B6":
        variantes = [ganadora.model_copy(update={"reordenacion": True, "reordenador": r, "candidatos": c})
                     for r, c in PLAN_B6]  # fmt: skip
        return _medir_latencia(variantes, fabrica, preguntas, carpeta_resultados / "latencia", carpeta_base,
                               calentamiento, "B6")  # fmt: skip
    con_rr = ganadora.con_reordenacion(True)
    return _medir_latencia([con_rr.con_reordenacion(False), con_rr], fabrica, preguntas,
                           carpeta_resultados / "latencia", carpeta_base, calentamiento, "B4")  # fmt: skip


def _lexicos_de(trabajos: Sequence[Configuracion], fabrica: Fabrica) -> dict[str, CodificadorLexico]:
    # BM25 siempre: el índice lo lleva siempre y Buscador lo usa para comprobar la ficha si no hay léxico.
    tipos = {"bm25"} | {t.lexico for t in trabajos if t.lexico != "ninguno"}
    return {tipo: fabrica.lexico(tipo) for tipo in sorted(tipos)}


def _evaluar_con_cache(trabajos: Sequence[Configuracion], fabrica: Fabrica, preguntas: Sequence[PreguntaEvaluacion],
                       carpeta: Path, base: Path, tamano: int, solapamiento: int, bloque: str) -> list[str]:  # fmt: skip
    """Bloques de modelo (B1-B3) y de tamaños (B5): todos los trabajos comparten índice, embedder y caché."""
    from ccf.rag.indice import crear_cliente

    # Qué preguntas faltan en cada configuración: todas si no está hecha; solo las nuevas si el YAML ha crecido.
    faltan = {t.nombre: preguntas_que_faltan(carpeta, t, preguntas) for t in trabajos}
    pendientes = [t for t in trabajos if faltan[t.nombre]]
    if not pendientes:
        log.info("%s: todo hecho, nada que calcular", bloque)
        return []
    ruta = trabajos[0].vectorstore(base)
    embedder = fabrica.embedder(trabajos[0].modelo)
    lexicos = _lexicos_de(trabajos, fabrica)
    cache = CacheReordenador(fabrica.reordenador(trabajos[0].modelo_reordenador), carpeta / "cache_reordenador.jsonl")
    cliente = crear_cliente(ruta=ruta)
    hechas: list[str] = []
    try:
        ficha = _asegurar_indice(cliente, embedder, list(lexicos.values()), tamano, solapamiento, ruta, fabrica)
        for trabajo in pendientes:
            nuevas = faltan[trabajo.nombre]
            parcial = len(nuevas) < len(preguntas)
            log.info("%s: evaluando %s (sin y con reordenación)%s…", bloque, trabajo.nombre,
                     f", solo {[p.id for p in nuevas]}" if parcial else "")  # fmt: skip
            lexico = lexicos.get(trabajo.lexico)  # None si "ninguno"
            sin, con = recuperar(
                cliente, embedder, lexico, cache, nuevas, ruta_fichas=ruta, a_reordenar=trabajo.candidatos
            )
            comun = {"bloque": bloque, "indice": ficha.model_dump(mode="json"), "latencia_valida": False}
            if parcial:  # junta lo guardado con lo nuevo; recalcular ordena como el YAML y quita lo que sobra
                comun["preguntas_completadas"] = [p.id for p in nuevas]
                sin = recalcular([*leer_filas(carpeta, trabajo.con_reordenacion(False).nombre), *sin], preguntas)
                con = recalcular([*leer_filas(carpeta, trabajo.nombre), *con], preguntas)
            guardar(carpeta, trabajo.con_reordenacion(False), sin, **comun)
            guardar(carpeta, trabajo, con, **comun, cache={"aciertos": cache.aciertos, "fallos": cache.fallos})
            hechas += [trabajo.con_reordenacion(False).nombre, trabajo.nombre]
    finally:
        cliente.close()  # Qdrant embebido: libera la carpeta para el siguiente proceso
    return hechas


def _medir_latencia(configuraciones: Sequence[Configuracion], fabrica: Fabrica,
                    preguntas: Sequence[PreguntaEvaluacion], carpeta: Path, base: Path, calentamiento: int,
                    bloque: str) -> list[str]:  # fmt: skip
    """B4 y B6: calidad y latencia de cada configuración, SIN caché y con los modelos ya cargados (calentados).

    Todas comparten índice y embedder (la ganadora con distintas reordenaciones). Una sin reordenación solo
    necesita la búsqueda; las demás, además, su reordenador con sus candidatos.
    """
    from ccf.rag.indice import crear_cliente

    pendientes = [c for c in configuraciones if not ya_hecho(carpeta, c.nombre)]
    if not pendientes:
        log.info("%s: %s ya medidas", bloque, [c.nombre for c in configuraciones])
        return []
    primera = pendientes[0]
    ruta = primera.vectorstore(base)
    embedder = fabrica.embedder(primera.modelo)
    lexicos = _lexicos_de([primera], fabrica)
    cliente = crear_cliente(ruta=ruta)
    hechas: list[str] = []
    try:
        tamano = primera.tamano or TAMANO_MAXIMO
        solapamiento = solapamiento_para(tamano) if primera.tamano else SOLAPAMIENTO
        ficha = _indice_listo(cliente, embedder, list(lexicos.values()), tamano, solapamiento, ruta)
        if ficha is None:
            raise RuntimeError(f"No hay índice para {primera.nombre} en {ruta}: lanza antes su bloque (B1-B3 o B5)")
        lexico = lexicos.get(primera.lexico)
        comun = {"bloque": bloque, "indice": ficha.model_dump(mode="json"), "latencia_valida": True,
                 "calentamiento": calentamiento}  # fmt: skip
        # Las variantes con reordenación, de una en una (cada una con su reordenador, SIN caché: si no, los
        # tiempos serían de leer un diccionario). Una sin reordenación sale de la misma búsqueda ("sin").
        sin_rr = [c for c in pendientes if not c.reordenacion]
        for c in [c for c in pendientes if c.reordenacion]:
            reordenador = fabrica.reordenador(c.modelo_reordenador)
            # Calentar: la primera llamada carga los modelos en memoria (segundos) y no es latencia de verdad.
            recuperar(cliente, embedder, lexico, reordenador, preguntas[:calentamiento], ruta_fichas=ruta,
                      a_reordenar=c.candidatos)  # fmt: skip
            log.info("%s: midiendo %s en %d preguntas…", bloque, c.nombre, len(preguntas))
            sin, con = recuperar(cliente, embedder, lexico, reordenador, preguntas, ruta_fichas=ruta,
                                 a_reordenar=c.candidatos)  # fmt: skip
            for s_rr in sin_rr:  # B4: la variante sin reordenación, medida en la misma pasada
                guardar(carpeta, s_rr, sin, **comun)
                hechas.append(s_rr.nombre)
            sin_rr = []
            guardar(carpeta, c, con, **comun)
            hechas.append(c.nombre)
    finally:
        cliente.close()
    return hechas

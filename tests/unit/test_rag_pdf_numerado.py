"""Tests del cargador de PDF numerados (src/ccf/rag/cargadores/pdf_numerado.py; diseno_rag R3, R11).

Los textos de Renfe, Ouigo e Iryo no se pueden subir (licencia), así que aquí se prueban las reglas con
texto SINTÉTICO que imita la estructura de cada documento (lo que de verdad sale del extractor: cabeceras
del navegador, notas al pie, títulos en líneas separadas…). La extracción del PDF se prueba aparte con un
PDF mínimo que genera el propio test.
"""

from pathlib import Path

import pytest

from ccf.rag.cargadores.pdf_numerado import (
    REGLAS_IRYO,
    REGLAS_OUIGO,
    REGLAS_RENFE,
    REGLAS_UE,
    _es_siguiente_numero,
    extraer_paginas,
    secciones_desde_paginas,
    unir_lineas,
)

pytest.importorskip("pypdf")  # extra `rag`


def _por_id(secciones):
    return {s.seccion: s for s in secciones}


# ------------------------------------------------------------------ utilidades del motor


@pytest.mark.parametrize(
    ("numero", "actual", "esperado"),
    [
        ([3, 2, 5, 1], [3, 2, 5], True),  # bajar un nivel
        ([3, 2, 6], [3, 2, 5], True),  # siguiente en el mismo nivel
        ([4], [3, 2, 5], True),  # siguiente principal
        ([1], [3, 2, 5], False),  # un "1." de una lista
        ([5], [3, 2, 5], False),  # saltarse el 4
        ([1], [], True),  # el primero del documento
    ],
)
def test_orden_de_la_numeracion(numero, actual, esperado):
    assert _es_siguiente_numero(numero, actual) is esperado


def test_unir_lineas_deshace_los_saltos_del_pdf():
    lineas = ["El viajero tendrá derecho a la", "indemnización del billete:", "a) el 25 %", "b) el 50 % del precio, modifi-", "cado después."]  # fmt: skip
    assert unir_lineas(lineas) == (
        "El viajero tendrá derecho a la indemnización del billete:\na) el 25 %\nb) el 50 % del precio, modificado después."
    )


# ------------------------------------------------------------------ UE


PAGINAS_UE = [
    "REGLAMENTO (UE) 2021/782\nConsiderando lo siguiente:\n(1) El Reglamento (CE) n.o 1371/2007 debe\nrefundirse.\n"
    "(2) Es importante garantizar los derechos.\nES 17.5.2021 Diario Oficial de la Unión Europea L 172/1\n"
    "( 1 ) DO C 197 de 8.6.2018, p. 66.",  # nota al pie: tras la cabecera, no se indexa
    "CAPÍTULO IV\nRetrasos, pérdida de enlaces y cancelaciones\nArtículo 19\nIndemnización\n"
    "1. El viajero que vaya a sufrir un retraso podrá exigir una indemnización.\n"
    "Artículo 41\nEntrada en vigor\nSerá aplicable a partir del 7 de junio de 2023.\n"
    "Hecho en Bruselas, el 29 de abril de 2021.\nPor el Parlamento Europeo\nEl Presidente",
    "ANEXO I\nEXTRACTO DE LAS REGLAS UNIFORMES (CIV)\nTÍTULO I\nDISPOSICIONES GENERALES\nArtículo 3\nDefiniciones\n"
    "A los fines de las presentes Reglas Uniformes, se entenderá por: transportista.\n"
    "ANEXO II\nINFORMACIÓN MÍNIMA\nParte I: Información previa al viaje",
]


@pytest.fixture(scope="module")
def ue():
    return _por_id(secciones_desde_paginas(PAGINAS_UE, "ue", REGLAS_UE))


def test_ue_considerandos_sin_notas_al_pie(ue):
    assert ue["considerando 1"].texto == "El Reglamento (CE) n.o 1371/2007 debe refundirse."
    assert "DO C 197" not in ue["considerando 2"].texto


def test_ue_articulo_con_titulo_ruta_y_pagina(ue):
    s = ue["art. 19"]
    assert (s.titulo, s.pagina) == ("Indemnización", 2)
    assert s.ruta == ["Capítulo IV Retrasos, pérdida de enlaces y cancelaciones"]


def test_ue_sin_firmas(ue):
    assert ue["art. 41"].texto == "Será aplicable a partir del 7 de junio de 2023."


def test_ue_articulos_del_anexo_llevan_prefijo(ue):
    # El Anexo I vuelve a numerar desde el art. 3: sin prefijo chocaría con el art. 3 del reglamento.
    s = ue["anexo I art. 3"]
    assert s.titulo == "Definiciones"
    assert s.ruta == ["anexo I Extracto de las reglas uniformes (civ)", "Título I Disposiciones generales"]
    assert "art. 3" not in ue
    assert ue["anexo II"].texto == "Parte I: Información previa al viaje"


# ------------------------------------------------------------------ Renfe


PAGINAS_RENFE = [
    "Condiciones Generales\nÍndice\nTÍTULO IX. RESPONSABILIDAD........ 28\n2.4 : Garantía de enlace........ 30",
    "28\nTítulo IX\nResponsabilidad de Renfe Viajeros\nRenfe Viajeros está obligada a prestar el servicio.\n"
    "Capítulo 2.\nResponsabilidad por cancelación, interrupción o retraso\nSi el retraso supera 60 minutos, habrá asistencia.\n"
    "2.4 Garantía de enlace\nRenfe Viajeros garantiza el enlace entre sus trenes.\n"
    "1.1. Esto es una lista dentro del apartado, no un apartado.\n29",
    "Título V\nCondiciones de viaje para menores\nLos menores de 14 años viajarán acompañados.\nPara más\ninformación",
]


def test_renfe_titulos_capitulos_y_apartados():
    renfe = _por_id(secciones_desde_paginas(PAGINAS_RENFE, "renfe_ccgt", REGLAS_RENFE))
    assert list(renfe) == ["Título IX", "Título IX · 2", "Título IX · 2.4", "Título V"]  # sin el índice
    s = renfe["Título IX · 2.4"]
    assert s.titulo == "Garantía de enlace"
    assert s.ruta == ["Título IX Responsabilidad de Renfe Viajeros", "Título IX · 2 Responsabilidad por cancelación, interrupción o retraso"]  # fmt: skip
    assert "1.1. Esto es una lista" in s.texto  # "1.1." no es un apartado del capítulo 2
    assert "29" not in s.texto  # número de página fuera
    assert renfe["Título V"].texto == "Los menores de 14 años viajarán acompañados."  # sin la contraportada


# ------------------------------------------------------------------ Ouigo


CABECERA = "4/12/26, 12:59 CONDICIONES GENERALES DE TRANSPORTE | Ouigo"
PIE = "https://web.archive.org/web/20261119200228/https://www.ouigo.com/es/condiciones 1/12"
PAGINAS_OUIGO = [
    f"{CABECERA}\nPasar al contenido principal\n1. Inicio 2. CONDICIONES\n1. Disposiciones generales\nLas presentes condiciones se aplican.\n"
    "MI CUENTA\nIniciar sesión\nWith your agreement, we and our partners use cookies or similar technologies\nStore\n"
    f"{CABECERA}\n{PIE}",
    "2. Responsabilidad del transportista\n2.1. Retrasos\nSe entiende por retraso el tiempo transcurrido.\n"
    "2.1.1. Derechos en caso de retraso\n1. Cuando se prevea un retraso, el Comprador puede elegir.\n"
    "3. No dispone de un Billete.\n"  # lista: "N." y acaba en punto → no es el apartado 3
    "3 Accesibilidad y asistencia para personas con movilidad reducida.\nOUIGO presta asistencia.\n"
    "Recibe nuestras últimas ofertas\nSuscribirse",
]


def test_ouigo_numeracion_y_web_fuera():
    ouigo = _por_id(secciones_desde_paginas(PAGINAS_OUIGO, "ouigo_cgt", REGLAS_OUIGO))
    assert list(ouigo) == ["1", "2.1", "2.1.1", "3"]
    assert ouigo["1"].texto == "Las presentes condiciones se aplican."  # sin menú de cuenta ni cookies
    s = ouigo["2.1.1"]
    assert s.titulo == "Derechos en caso de retraso"
    assert s.ruta == ["2 Responsabilidad del transportista", "2.1 Retrasos"]
    assert "3. No dispone de un Billete." in s.texto
    assert ouigo["3"].texto == "OUIGO presta asistencia."  # sin la newsletter del pie


# ------------------------------------------------------------------ Iryo


PAGINAS_IRYO = [
    "Inicio\nCondiciones generales del contrato de transportes\nLas presentes Condiciones Generales del contrato de transporte\n"
    "establecen las condiciones.\nContrato de transporte\n1.\nhttps://iryo.eu/es/legal/condiciones 1/32",
    "4/12/26, 13:11 Condiciones generales | Iryo\nLa EMPRESA se compromete a transportar al cliente.\n"
    "Cancelaciones, interrupciones, retr...\n2.\n2.1 Retrasos\nEn caso de retraso superior a 60 minutos:\n"
    "1. Contenido de una lista, no un apartado.\nCondiciones Generales del Contrato de Transporte\nanteriores al 26/10/2026",
]


def test_iryo_titulo_antes_del_numero():
    iryo = _por_id(secciones_desde_paginas(PAGINAS_IRYO, "iryo_cgt", REGLAS_IRYO))
    assert list(iryo) == ["introducción", "1", "2.1"]  # el "2" no tiene texto propio
    assert iryo["introducción"].texto == "Las presentes Condiciones Generales del contrato de transporte establecen las condiciones."
    assert iryo["1"].titulo == "Contrato de transporte"
    assert iryo["1"].texto == "La EMPRESA se compromete a transportar al cliente."  # sin cabecera ni pie
    s = iryo["2.1"]
    assert s.ruta == ["2 Cancelaciones, interrupciones, retr..."]
    assert s.texto.endswith("1. Contenido de una lista, no un apartado.")  # sin las versiones anteriores


# ------------------------------------------------------------------ extracción de un PDF real (mínimo)


def _pdf_minimo(lineas: list[str]) -> bytes:
    """PDF de una página con las líneas dadas, escrito a mano (los PDF son texto con un índice de bytes).

    Fuente Helvetica con codificación WinAnsi: los acentos van como bytes latin-1 escapados en octal.
    """
    texto = "".join(
        "({}) Tj 0 -16 Td ".format("".join(f"\\{ord(c):03o}" if ord(c) > 127 else c for c in linea)) for linea in lineas
    )
    contenido = f"BT /F1 12 Tf 72 720 Td {texto}ET".encode("latin-1")
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(contenido) + contenido + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    salida, posiciones = b"%PDF-1.4\n", []
    for n, cuerpo in enumerate(objetos, start=1):
        posiciones.append(len(salida))
        salida += b"%d 0 obj\n" % n + cuerpo + b"\nendobj\n"
    inicio_xref = len(salida)
    salida += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    salida += b"".join(b"%010d 00000 n \n" % p for p in posiciones)
    salida += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objetos) + 1, inicio_xref)
    return salida


@pytest.mark.parametrize("extractor", ["pypdf", "pdfplumber"])
def test_extraer_paginas_de_un_pdf(tmp_path: Path, extractor):
    pytest.importorskip(extractor)
    archivo = tmp_path / "mini.pdf"
    archivo.write_bytes(_pdf_minimo(["Artículo 19", "Indemnización", "1. El viajero tiene derecho."]))
    (pagina,) = extraer_paginas(archivo, extractor)
    assert [linea.strip() for linea in pagina.splitlines() if linea.strip()] == [
        "Artículo 19",
        "Indemnización",
        "1. El viajero tiene derecho.",
    ]

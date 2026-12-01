"""Test mínimo: comprueba que el paquete se importa.

Sirve para verificar que la estructura (src layout + pyproject) está bien montada
y para que el pipeline de CI tenga algo que ejecutar desde el primer día."""
import ccf


def test_paquete_importa():
    assert ccf.__version__

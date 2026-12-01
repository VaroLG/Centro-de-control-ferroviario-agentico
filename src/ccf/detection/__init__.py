"""Detección de anomalías (determinista, sin LLM).

Reglas y estadística sobre el histórico: retrasos fuera de lo normal, incidencias que afectan a
varios servicios, degradación por corredor. Produce 'alertas' estructuradas que los agentes
interpretan. Separarlo de los agentes hace la detección reproducible y testeable."""

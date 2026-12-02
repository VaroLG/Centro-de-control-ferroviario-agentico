# 0004 — UI en Streamlit, backend en FastAPI
Fecha: 2026-12-01 · Estado: aceptada

## Contexto
Hace falta un panel (mapa, retrasos, incidencias, alertas) y un chat. Prioridad: dedicar el tiempo
a datos, agentes y RAG, no a un frontend JavaScript.

## Opciones consideradas
- Streamlit: solo Python, mapa con pydeck/folium, chat nativo; se re-ejecuta el script en cada interacción.
- React + FastAPI: mejor experiencia y tiempo real, pero un segundo proyecto en otro lenguaje.
- Gradio: muy bueno para chat, limitado para un panel de control.

## Decisión
Streamlit como cliente de una API propia en FastAPI. La UI no llama a fuentes ni al LLM directamente.

## Consecuencias
- Dos servicios (api + ui): encaja con docker-compose.
- La API es el punto donde se miden peticiones, latencias y errores.
- La UI es sustituible (p. ej. por React) sin tocar el resto.

## Ampliación 2026-12-02 — dos pestañas: Larga/Media distancia y Cercanías
- Decisión de presentación: no cambia el flujo de datos.
- Esquema común único con un campo `segmento` (`ld` | `cercanias`) y campos opcionales propios de cada uno.
- La API filtra por segmento (`?segmento=ld`); la UI pide cada pestaña por separado.
- Transversal (fuera de las pestañas o en ambas): chat con el agente y alertas que afecten a los dos segmentos.

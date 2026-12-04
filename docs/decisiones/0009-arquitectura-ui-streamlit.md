# 0009 — Arquitectura de la UI v1 (Streamlit)
Fecha: 2026-12-03 · Estado: aceptada · Detalle completo: docs/diseno_ui.md (decisiones D1-D24)

## Contexto
La fase 5 pide un panel que se refresque solo con datos reales: pestañas LD/MD y Cercanías (mapa, retrasos,
incidencias), alertas comunes, edición de umbrales y filtros. Debe ser visual e interactivo (clic en un tren o en
una alerta para ver el porqué) y dejar preparadas la fase 7 (chat y agentes, que también leen la API) y la fase 9
(un contenedor por servicio). Streamlit vuelve a ejecutar el script en cada interacción y, por defecto, ejecuta
el contenido de todas las pestañas.

## Opciones consideradas
- A) Un solo script `app.py` — arranque rápido / inmanejable con salto entre pestañas y chat; difícil de probar.
- B) Paquete `ccf/ui/` por capas + cliente de la API tipado (`ccf/cliente_api.py`) que devuelve los esquemas de
  `ccf.api.esquemas` — contrato validado y reutilizable por los agentes / la UI importa código de `ccf`.
- C) Como B, con diccionarios o DataFrames — UI totalmente desacoplada / sin validación; los agentes no lo reutilizan.

Dependencia: Streamlit como dependencia normal (más simple) o como extra opcional `ui` (la imagen de la API no
carga Streamlit: el entorno pasa de 135 MB a 415 MB con él).

## Decisión
B, con Streamlit como extra `ui` (`uv sync --extra ui`, versión ≥ 1.68).
- Refresco con `st.fragment(run_every=10 s)` solo en los bloques de datos; barra lateral y formularios fuera.
- Pestañas perezosas (`on_change="rerun"` + `.open`): cada refresco pide solo el segmento visible.
- Selección central en `st.session_state` y `seleccionar_tren()`: la usan el mapa y las alertas, y la usará el chat.
- La clave del PUT de umbrales la escribe el operador en el panel y vive solo en la sesión del navegador.
- El JSON de una alerta no se puede volver a validar tal cual con `AlertaSalida` (la evidencia trae campos
  calculados y el dominio usa `extra="forbid"`): el cliente los quita antes de validar. Hay un test de contrato.

## Consecuencias
- Nuevo comando `ccf-ui`; variables `CCF_API_URL` y `CCF_UI_REFRESCO_S`. El panel necesita `ccf-sondeo` y `ccf-api` en marcha.
- La CI instala el extra `ui` para ejecutar los tests del panel (AppTest).
- Si la API cambia un campo que usa la UI, falla un test, no la pantalla.
- Riesgo: que el refresco del mapa resetee el zoom; plan B, interruptor "Mapa en directo" (D14).

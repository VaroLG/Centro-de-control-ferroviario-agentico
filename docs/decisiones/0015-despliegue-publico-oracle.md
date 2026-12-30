# 0015 — Panel público: Oracle Always Free, túnel de Cloudflare y sin chat de momento
Fecha: 2026-12-29 · Estado: propuesta (falta desplegarlo) · Amplía: ADR 0007 (atribución), ADR 0014 (contenedores)

## Contexto
Se quiere que cualquiera pueda ver el panel por internet, gratis y sin que un curioso o un abuso lo tumbe.
Lo que hay (ADR 0014) está pensado para una máquina propia: puertos en 127.0.0.1, sin control de cuánta gente entra
e imágenes solo para amd64.

## Opciones consideradas
1. **Dónde**: A) Oracle Always Free (ARM, 2 OCPU y 12 GB, 0 €) · B) servidor pequeño de pago · C) el PC de casa.
2. **Cómo se llega**: A) túnel de Cloudflare · B) abrir los puertos 80/443 con un proxy inverso y certificados.
3. **Chat**: A) fuera de momento · B) con la clave de LLM del proyecto · C) cada usuario pone su clave.
4. **Imágenes ARM**: A) la CI construye las dos arquitecturas, cada una en su máquina · B) emular ARM · C) construir
   en el propio servidor.

## Decisión
1-A, 2-A, 3-A y 4-A.
- **Solo se publica el panel** (`docker-compose.publico.yml`). API, Qdrant, Prometheus y Grafana no salen de la máquina.
- **Túnel**: `cloudflared` abre la conexión hacia fuera, así que el servidor no tiene puertos web abiertos. Cloudflare
  pone el HTTPS y absorbe los ataques de saturación (DDoS).
- **Chat oculto** (`CCF_UI_CHAT=no`): las capas gratuitas de LLM son para pruebas o muy pequeñas, y cualquiera podría
  agotarlas. Se retomará con una clave por usuario o un modelo barato con tope de gasto, tras repetir la evaluación.
- **Refresco de 30 s y aforo de 30 pestañas, 5 por IP** (`src/ccf/ui/aforo.py`). Medido con
  `scripts/medir_carga_ui.py`, con 700 trenes simulados y 2 núcleos (mediana del refresco):

  | Personas a la vez | Refresco 10 s | Refresco 30 s |
  |---|---|---|
  | 20 | 0,45 s | – |
  | 30 | 1,6 s | – |
  | 40 | 7,0 s | 0,26 s |
  | 80 | – | 7,6 s |

  Se midió en un Xeon, no en el ARM de Oracle: por eso el aforo es 30 y no 40. Hay que repetirlo allí.
- **Pie con las fuentes** y aviso de proyecto no oficial en todas las páginas: lo pedía el ADR 0007 §4 y no estaba.

## Consecuencias
- Streamlit usa un solo núcleo: más RAM no da más aforo. Para crecer habría que repartir entre varios procesos de `ui`.
- Oracle puede retirar una máquina inactiva: 7 días con CPU, red y (en ARM) memoria por debajo del 20 %. Se crea con
  4 GB en vez de 12 para que la memoria usada pase de ese umbral; conviene comprobarlo en su panel.
- Retención (2026-12-30): el sondeo borra una vez al día los eventos y las alertas cerradas de más de 7 días
  (`CCF_RETENCION_DIAS`). Sin ella la base crecía unos 24 MB al día. Solo en modo público, que usa su propio volumen
  (`ccf_datos-publico`): fuera de él no se borra nada, porque los notebooks analizan el historial largo.
- El límite por IP confía en la cabecera `Cf-Connecting-Ip`: vale porque solo se llega a través de Cloudflare.
- Hace falta un dominio propio gestionado en Cloudflare.

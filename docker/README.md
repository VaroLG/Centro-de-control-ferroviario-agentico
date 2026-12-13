# docker/
`Dockerfile` con tres etapas (fase 9): `base` (sondeo, migraciones, ccf-referencia), `ui` y `api`.
Lo usa el `docker-compose.yml` de la raíz. Qué entra en las imágenes lo decide `.dockerignore` (raíz),
comprobado por `tests/unit/test_docker.py`.

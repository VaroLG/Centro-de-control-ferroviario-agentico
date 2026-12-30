# Publicar el panel en internet

Panel público en un servidor gratuito de Oracle, detrás de Cloudflare y sin el chat. El porqué de cada decisión está en
el [ADR 0015](decisiones/0015-despliegue-publico-oracle.md).

```
visitante ──HTTPS──▶ Cloudflare ◀──túnel── servidor de Oracle: panel ▶ API ▶ base ◀ sondeo ◀ RadarDeTrenes, Trenalia, Renfe
```

El túnel lo abre el servidor **hacia** Cloudflare. Por eso no hay que abrir ningún puerto web en Oracle.

## 1. Servidor en Oracle

1. Crea la cuenta en [oracle.com/cloud/free](https://www.oracle.com/cloud/free/). **La región no se puede cambiar
   después**, y las máquinas gratuitas solo se crean en ella.
2. Crea una instancia: imagen **Ubuntu 24.04** (aarch64), forma **VM.Standard.A1.Flex** con **2 OCPU y 4 GB**.
   - Guarda la clave SSH privada que te ofrece: es la única forma de entrar.
   - 4 GB y no 12: Oracle puede retirar las máquinas que usan menos del 20 % de CPU, red y memoria durante 7 días.
   - Si sale *Out of host capacity*, no quedan máquinas gratuitas en ese momento: prueba otro dominio de
     disponibilidad o más tarde.
3. Entra por SSH e instala Docker ([guía oficial](https://docs.docker.com/engine/install/ubuntu/)).

## 2. Túnel en Cloudflare

Necesitas una cuenta gratuita y un dominio cuyo DNS gestione Cloudflare.

1. En **Networking > Tunnels**, crea un túnel. En el comando de instalación que enseña, copia solo el token (el texto
   largo del final). **Es una contraseña**: quien lo tenga puede publicar en tu dominio.
2. Añade al túnel una ruta **Published application**: tu subdominio (p. ej. `trenes.tudominio.com`) y, como
   **Service URL**, `http://ui:8501`. `ui` es el nombre del contenedor del panel dentro de Docker.

## 3. Arrancar

En el servidor:

```bash
git clone https://github.com/VaroLG/Centro-de-control-ferroviario-agentico.git
cd Centro-de-control-ferroviario-agentico
cp .env.example .env
nano .env        # HTTP_USER_AGENT con tu correo y TUNNEL_TOKEN con el del paso 2
chmod 600 .env   # que solo tu usuario pueda leerlo

docker compose -f docker-compose.yml -f docker-compose.publico.yml pull sondeo ui api migraciones qdrant tunel
docker compose -f docker-compose.yml -f docker-compose.publico.yml up -d sondeo ui tunel
```

**Para antes el sondeo de tu PC** (`ccf-todo` o Docker) si comparten conexión a internet; en redes distintas no
se molestan.

## 4. Comprobar

- `docker compose ps`: `sondeo`, `api`, `ui`, `qdrant` y `tunel` en marcha.
- `https://trenes.tudominio.com` abre el panel, con trenes, el pie de fuentes y sin la página «Asistente».
- Abre 6 pestañas: la sexta debe decir que el panel está lleno (máximo 5 por IP).
- `http://IP-DEL-SERVIDOR:8501` **no** debe abrir nada.
- Mide el aforo en el propio servidor antes de difundir el enlace (`scripts/medir_carga_ui.py`) y ajusta
  `CCF_UI_MAX_SESIONES`.

## 5. Mantenimiento

```bash
git pull && docker compose -f docker-compose.yml -f docker-compose.publico.yml pull sondeo ui api migraciones qdrant tunel
docker compose -f docker-compose.yml -f docker-compose.publico.yml up -d sondeo ui tunel   # actualizar
docker compose -f docker-compose.yml -f docker-compose.publico.yml logs -f ui              # ver qué pasa
docker compose -f docker-compose.yml -f docker-compose.publico.yml stop tunel              # cerrar al público ya
df -h / && docker system df -v | grep ccf_datos-publico                                    # disco: la base se estabiliza (7 días)
```

# Infraestructura

## Configuración

Variables de entorno leídas con pydantic-settings en `src/app/config.py`. `.env.example` las lista todas con valores vacíos o de ejemplo, y `.env` nunca se versiona.

| Variable | Ejemplo | Regla |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://app:app@db:5432/app` | Obligatoria |
| `JWT_SECRET` | (`openssl rand -hex 32`) | Obligatoria, al menos 32 caracteres; si no, la API no arranca |
| `ACCESS_TOKEN_TTL_MINUTES` | `15` | Opcional |
| `REFRESH_TOKEN_TTL_DAYS` | `30` | Opcional |
| `INBOUND_EMAIL_DOMAIN` | `in.landed.local` | Opcional; dominio para las direcciones de correo entrante por usuario (`in.landed.local` por defecto, ver ADR-005 en FunWork) |
| `INBOUND_WEBHOOK_SECRET` | (`openssl rand -hex 32`) | Obligatoria, al menos 32 caracteres; firma HMAC-SHA256 del webhook `POST /inbound/email`. Si falta o es corta, la API no arranca |
| `INBOUND_MAX_BYTES` | `5242880` | Opcional; tamaño máximo en bytes del MIME entrante (`5 MiB` por defecto) |
| `JOB_BOARDS_FILE` | `config/job_boards.toml` | Opcional; ruta al archivo TOML con los tableros de Greenhouse y Lever (`config/job_boards.toml` por defecto) |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | `app` | Solo para el servicio `db` de compose |

## Docker

- `Dockerfile` multi-stage: la etapa `builder` instala las dependencias con uv a partir de `uv.lock` (sin las de desarrollo) y descarga y verifica por SHA-256 el binario de `supercronic` (`v0.2.51`). La etapa `runtime` instala `tzdata`, copia el entorno virtual, el código, `config/`, `docker/` y `supercronic`, agrega el entorno virtual al `PATH` y corre como usuario no root (`app`).
- Dentro del contenedor los comandos se corren directo (`alembic`, `uvicorn`, `python`, `supercronic`), sin `uv run`, para que uv no intente sincronizar las dependencias de desarrollo al arrancar.
- `docker-compose.yml`:
  - `db`: PostgreSQL 17 con volumen persistente y `healthcheck` (`pg_isready`).
  - `api`: depende de `db` en estado `healthy`, corre `alembic upgrade head` y después Uvicorn en el puerto 8000, expone `healthcheck` sobre `GET /health` con `urllib` y lee `.env`.
  - `scheduler`: reutiliza la misma imagen de `api`, corre `supercronic /app/docker/scheduler/crontab` como usuario no root con `TZ=UTC`, depende de `db` y `api` en estado `healthy` (garantizando que las migraciones ya corrieron), lee `.env` y usa `restart: unless-stopped`.
- `docker-compose.yml` es para desarrollo local (publica puertos y corre `alembic upgrade head` al arrancar); en el VPS se usa `compose.prod.yml` (sin puertos publicados en `db` y con migraciones desde `scripts/deploy.sh`).

## Scheduler

Los jobs periódicos se definen en `docker/scheduler/crontab` (horarios en `UTC`) y los ejecuta `supercronic` dentro del servicio `scheduler`.

- **Agregar un job**:
  1. Crear el script en `scripts/` (manteniendo la lógica importable para testearla de forma unitaria) y probarlo en local.
  2. Añadir la línea cron en `docker/scheduler/crontab` (por ejemplo `*/5 * * * * python scripts/heartbeat.py`).
  3. Reconstruir la imagen (`docker compose build scheduler`) y validar la sintaxis dentro del contenedor:
     ```bash
     docker compose exec scheduler supercronic -test /app/docker/scheduler/crontab
     ```
- **Ver logs del scheduler**:
  ```bash
  docker compose logs -f scheduler
  ```
- **Ejecutar un job manualmente**:
  ```bash
  docker compose run --rm scheduler python scripts/heartbeat.py
  ```

## Salud

`GET /health` ejecuta `SELECT 1` contra la base. Responde 200 `{"status": "ok"}` si responde y 503 `{"status": "unavailable"}` si no.

## Calidad

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run pytest
```

Configuración en `pyproject.toml` (de la skill `python-conventions`, más `asyncio_mode` para los tests async):

```toml
[tool.ruff]
line-length = 100

[tool.ruff.lint]
select = [
  "E", "F", "I", "N", "UP", "B", "SIM",
  "C90",      # cyclomatic complexity
  "FBT",      # boolean trap: no flag parameters
  "PLR2004",  # magic value comparison
  "RET505",   # no else after return
  "PLR0913",  # too many arguments
  "PLR0915",  # too many statements
]

[tool.ruff.lint.mccabe]
max-complexity = 10

[tool.ruff.lint.per-file-ignores]
"tests/**" = ["PLR2004", "FBT"]

[tool.mypy]
strict = true
plugins = ["pydantic.mypy"]
files = ["src", "tests"]

[tool.pytest.ini_options]
testpaths = ["tests"]
python_files = ["*_test.py"]
asyncio_mode = "auto"
```

## Integración continua

`.github/workflows/ci.yml` corre en cada push a `main` y en cada pull request: `uv sync --locked`, `ruff format --check`, `ruff check`, `mypy` y `pytest`. Los tests de integración usan un servicio PostgreSQL 17 del runner, con `TEST_DATABASE_URL` apuntando a la base `app_test`.

Para reproducirlo en local sin chocar con otra base en el puerto 5432:

```bash
docker run -d --rm --name landed-api-ci-db -e POSTGRES_USER=app -e POSTGRES_PASSWORD=app -e POSTGRES_DB=app -p 127.0.0.1:55432:5432 postgres:17
TEST_DATABASE_URL=postgresql+asyncpg://app:app@localhost:55432/app_test uv run pytest
docker stop landed-api-ci-db
```

## Producción (VPS)

La API corre en el mismo VPS que FunWork, lifeforge-api y ahorra-api, detrás del proxy compartido.

- **Dominio**: `https://landed-api.duckdns.org`. El Caddy compartido (`~/proxy` en el VPS) termina TLS y redirige al contenedor `api` por la red Docker externa `edge`, con el alias `landed-api:8000`. La plantilla vive en `deploy/caddy/landed.caddy` y se copia en el VPS a `~/proxy/sites/landed.caddy`.
- **Stack**: `compose.prod.yml` levanta `api` (`uvicorn ... --proxy-headers --forwarded-allow-ips '*'`), `scheduler` (`TZ=UTC`, dependiente de `db` y `api` saludables) y `db` (`postgres:17`). La base no publica puertos; solo es accesible dentro del stack. Las migraciones no corren al arrancar el contenedor, sino desde `scripts/deploy.sh` antes de reiniciar.
- **Directorio en el VPS** (`~/landed-api`): `.env` de producción (permisos `600`, nunca en el repo), `src/` (clon del repo), `compose.prod.yml`, `backup_db.sh`, `backup_offsite.sh` y `backups/`.
- **Deploy**: `scripts/deploy.sh` corre los checks locales (`ruff`, `mypy`, `pytest tests/unit`) y, por SSH, actualiza `src/`, construye `landed-api:<sha>`, hace un backup, corre `alembic upgrade head` en un contenedor temporal y reinicia el stack. Conserva la imagen anterior para volver atrás. El destino se configura con `LANDED_DEPLOY_HOST` (o un `.deploy.env` ignorado por git).
- **Backups**:
  - Local: `backup_db.sh` guarda un `pg_dump` comprimido en `~/landed-api/backups` en cada deploy y todos los días a las `03:35` (hora del VPS), conservando los 14 más recientes:
    ```cron
    35 3 * * * $HOME/landed-api/backup_db.sh >> $HOME/landed-api/backups/cron.log 2>&1
    ```
  - Externo: `backup_offsite.sh` sube el dump (`landed-api.sql`) y el `.env` con `restic` al bucket S3 `landed-api-backups` todos los días a las `03:45`, con retención de 7 diarios, 4 semanales y 6 mensuales:
    ```cron
    45 3 * * * $HOME/landed-api/backup_offsite.sh >> $HOME/landed-api/backups/offsite.log 2>&1
    ```
    Las credenciales (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `RESTIC_REPOSITORY`) y `RESTIC_PASSWORD` viven en `~/.config/backup/landed-api.env` (permisos `600`). Sin la contraseña de restic los backups no se pueden restaurar.
- **Primer usuario**: se crea dentro del contenedor `api`:
  ```bash
  docker compose -f compose.prod.yml exec api python scripts/create_user.py --email <email>
  ```

### Checklist de primer deploy

1. Verificar en el VPS que `docker` y `restic` están instalados, que `~/proxy` está corriendo (dueño de la red Docker `edge`) y que `landed-api.duckdns.org` apunta a la IP del VPS.
2. Copiar la plantilla `deploy/caddy/landed.caddy` al VPS en `~/proxy/sites/landed.caddy` y recargar la configuración del Caddy compartido para habilitar HTTPS.
3. Crear `~/landed-api/.env` en el VPS con permisos `600`:
   - Credenciales propias de PostgreSQL (`POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`) y `DATABASE_URL` apuntando a `@db:5432/`.
   - `JWT_SECRET` y `INBOUND_WEBHOOK_SECRET` generados con `openssl rand -hex 32` (dos secretos distintos, mínimo 32 caracteres).
   - `INBOUND_EMAIL_DOMAIN=in.landed.local` temporalmente (se cambia a `in.<dominio>` al configurar Cloudflare Email Routing).
4. Crear `~/.config/backup/landed-api.env` en el VPS con permisos `600` (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `RESTIC_REPOSITORY` apuntando al bucket `landed-api-backups`, `RESTIC_PASSWORD`) e inicializar el repositorio si el bucket es nuevo (`restic init`).
5. En tu máquina local, configurar `LANDED_DEPLOY_HOST` (en el entorno o en `.deploy.env`) y ejecutar `scripts/deploy.sh` (crea `~/landed-api/src`, construye la imagen, levanta `db`, corre `alembic upgrade head`, levanta `api` + `scheduler` e instala los crons de las `03:35` y `03:45`).
6. Verificar salud pública (`curl -fsS https://landed-api.duckdns.org/health`) y crear el primer usuario con `docker compose -f ~/landed-api/compose.prod.yml exec api python scripts/create_user.py --email <email>`.
7. Probar un backup externo manual (`~/landed-api/backup_offsite.sh`) y confirmar el snapshot con `restic snapshots`.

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
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | `app` | Solo para el servicio `db` de compose |

## Docker

- `Dockerfile` multi-stage: la etapa `builder` instala las dependencias con uv a partir de `uv.lock` (sin las de desarrollo) y descarga y verifica por SHA-256 el binario de `supercronic` (`v0.2.51`). La etapa `runtime` instala `tzdata`, copia el entorno virtual, el código, `docker/` y `supercronic`, agrega el entorno virtual al `PATH` y corre como usuario no root (`app`).
- Dentro del contenedor los comandos se corren directo (`alembic`, `uvicorn`, `python`, `supercronic`), sin `uv run`, para que uv no intente sincronizar las dependencias de desarrollo al arrancar.
- `docker-compose.yml`:
  - `db`: PostgreSQL 17 con volumen persistente y `healthcheck` (`pg_isready`).
  - `api`: depende de `db` en estado `healthy`, corre `alembic upgrade head` y después Uvicorn en el puerto 8000, expone `healthcheck` sobre `GET /health` con `urllib` y lee `.env`.
  - `scheduler`: reutiliza la misma imagen de `api`, corre `supercronic /app/docker/scheduler/crontab` como usuario no root con `TZ=UTC`, depende de `db` y `api` en estado `healthy` (garantizando que las migraciones ya corrieron), lee `.env` y usa `restart: unless-stopped`.
- El mismo compose sirve en local y en el VPS; en el VPS solo cambia el `.env`.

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

# Changelog

## 2026-12-01

- Stack de producción y despliegue en VPS: `compose.prod.yml` (`api` detrás de la red externa `edge` como `landed-api:8000`, `scheduler` con `TZ=UTC`, `db` sin puertos publicados), `scripts/deploy.sh` (checks locales, build con tag de commit, backup, `alembic upgrade head`, reinicio, retención de imagen previa para rollback e instalación de crons), `scripts/backup_db.sh` (`03:35`, 14 dumps locales), `scripts/backup_offsite.sh` (`03:45`, restic a `landed-api-backups`, 7d/4w/6m), plantilla `deploy/caddy/landed.caddy`, `.deploy.env` en `.gitignore` y guía `Producción (VPS)` + checklist de primer deploy en `docs/areas/infrastructure.md`.
- Corrección del checksum SHA-256 de `supercronic-linux-arm64` (`v0.2.51`) en `Dockerfile` (64 caracteres hex completos).
- Servicio `scheduler` con `supercronic` (`v0.2.51`, verificado por SHA-256) en `Dockerfile`, `docker/scheduler/crontab` (`*/5 * * * * python scripts/heartbeat.py`), `scripts/heartbeat.py` (`record_heartbeat` con `Clock` inyectado y log `INFO` en UTC sin escrituras en DB), `healthcheck` HTTP sobre `/health` para `api` y servicio `scheduler` (`TZ=UTC`, `depends_on` `db` y `api` saludables, `restart: unless-stopped`) en `docker-compose.yml`; test unitario en `tests/unit/scripts/heartbeat_test.py` y documentación actualizada (`README.md`, `docs/01-architecture.md`, `docs/areas/infrastructure.md`).

## 2026-11-30

- Webhook de correo entrante `POST /inbound/email` (`src/app/inbound/`): configuración `INBOUND_WEBHOOK_SECRET` (obligatoria, mínimo 32 caracteres) e `INBOUND_MAX_BYTES` (`5 MiB` por defecto) en `src/app/config.py` y `.env.example`; verificación HMAC-SHA256 con ventana de ±300 s (`verify_webhook_signature`) y lectura acotada por tamaño (`413`); parseo puro con `email.policy.default`, preferencia por `text/plain`, limpieza de HTML cuando solo hay HTML, decodificación RFC 2047 y charsets, e ignorado de adjuntos (`parse_inbound_email`); tabla `inbound_emails` (`src/app/inbound/models.py`, migración `migrations/versions/b9eb30c4caf6_create_inbound_emails.py`) con `UNIQUE(user_id, message_id)` y deduplicación por `ON CONFLICT DO NOTHING`; descarte silencioso con 202 para destinatarios desconocidos/inactivos o duplicados; documentación (`docs/areas/inbound-email.md`, `docs/areas/database.md`, `docs/areas/infrastructure.md`, `docs/01-architecture.md`, `docs/README.md`, `README.md`) y tests unitarios y de integración.
- Dirección de correo entrante por usuario (`INBOUND_EMAIL_DOMAIN` en `src/app/config.py` y `.env.example`, con valor por defecto `in.landed.local`): columna `inbound_local_part` en `users` (`src/app/users/models.py` y migración `migrations/versions/17b874e8517c_add_inbound_local_part_to_users.py` con backfill de usuarios existentes), generador con `secrets` y reintentos hasta 5 veces en `src/app/users/domain.py` y `src/app/users/service.py`, búsqueda insensible a mayúsculas por dirección entrante en `SqlAlchemyUserRepository` y `UserService`, exposición de `inbound_email` en `GET /users/me` (`src/app/users/api.py`, `src/app/users/schemas.py`), alta en `scripts/create_user.py`, documentación actualizada (`README.md`, `docs/areas/auth.md`, `docs/areas/database.md`, `docs/areas/infrastructure.md`, `docs/01-architecture.md`) y tests unitarios y de integración.

## 2026-11-17

- Guía de uso en `README.md` (creación desde plantilla, Docker Compose, primer usuario, desarrollo local y creación de un dominio copiando `users/`) verificada desde cero en un clon limpio.
- Logout en `POST /auth/logout` (`src/app/auth/api.py`): revoca la familia del refresh token y responde siempre 204. Tests en `tests/integration/auth_logout_test.py`.
- Detección de reúso en `POST /auth/refresh`: un token ya revocado revoca toda su familia, responde 401 y registra un `warning` con el `family_id`. `migrations/env.py` ya no apaga los loggers de la app. Tests en `tests/integration/auth_refresh_reuse_test.py`.
- Refresh con rotación en `POST /auth/refresh` (`src/app/auth/api.py`): revoca el token usado y emite otro de la misma familia en una sola transacción, con 401 `Invalid refresh token`. Tests en `tests/integration/auth_refresh_test.py`.
- Usuario actual en `GET /users/me` (`src/app/users/api.py`) y dependencia `get_current_user` en `src/app/auth/dependencies.py`; el vencimiento del access token se valida con el `Clock` inyectado. Tests en `tests/integration/users_me_test.py`.
- Login en `POST /auth/token` (`src/app/auth/api.py`): access token JWT y refresh token opaco guardado como hash SHA-256, con 401 uniforme para credenciales inválidas. Tests en `tests/unit/app/auth/` y `tests/integration/auth_token_test.py`.

## 2026-11-16

- Hasher Argon2 con `pwdlib` en `src/app/auth/passwords.py`, script `scripts/create_user.py`, copia de `scripts/` en `Dockerfile` y tests en `tests/unit/app/auth/passwords_test.py` y `tests/integration/create_user_script_test.py`.
- Base de errores `BusinessRuleError` (`src/app/errors.py`), `Clock`/`SystemClock` (`src/app/clock.py`), dominio, errores, servicio y repositorio de usuarios (`src/app/users/`) con tests unitarios en `tests/unit/app/`.
- Modelos `UserModel` (`src/app/users/models.py`) y `RefreshTokenModel` (`src/app/auth/models.py`), migración inicial en `migrations/versions/2e215cbe92c7_create_users_and_refresh_tokens.py` y tests en `tests/integration/migrations_test.py`.
- Movidas las tareas de Fase 1 desde `docs/tasks/backlog.md` a `docs/tasks/sprint-actual.md`.
- Endpoint `GET /health` en `src/app/health/api.py`, dependencia `get_session` en `src/app/db.py`, registro en `src/app/main.py`, `httpx` en dependencias de desarrollo y tests de integración en `tests/integration/health_test.py`.
- `Dockerfile` multi-stage con usuario no root, `.dockerignore`, `docker-compose.yml` (`db` PostgreSQL 17 y `api`), dependencia `uvicorn`, `src/app/main.py` (`create_app` y ciclo de vida) y tests en `tests/unit/app/main_test.py`.
- Conexión async con SQLAlchemy 2.0 en `src/app/db.py`, configuración async de Alembic en `alembic.ini` y `migrations/env.py`, y tests unitarios en `tests/unit/app/db_test.py`.
- Configuración con `pydantic-settings` en `src/app/config.py`, plantilla de variables `.env.example` y tests unitarios en `tests/unit/app/config_test.py`.
- Inicialización del proyecto con `uv` (`src/app/`), Python 3.13 en `.python-version`, configuración de `ruff`, `mypy --strict` y `pytest` en `pyproject.toml`, `.gitignore` y test mínimo en `tests/unit/app/init_test.py`.
- Documentación inicial de la plantilla: visión, arquitectura, roadmap, áreas de autenticación, base de datos e infraestructura, ADR-001 a ADR-004, tareas de la Fase 0 en el sprint y prompt para construir la plantilla con Antigravity.

# Arquitectura

## Stack

- Python 3.13, gestionado con uv (`uv python pin 3.13`).
- FastAPI y Uvicorn.
- PostgreSQL 17, con SQLAlchemy 2.0 async (driver asyncpg) y Alembic para las migraciones. Ver [ADR-001](decisions/ADR-001-postgresql-sqlalchemy-async.md).
- Autenticación: PyJWT (access token) y pwdlib con Argon2 (contraseñas). Ver [ADR-002](decisions/ADR-002-jwt-refresh-token-rotation.md).
- Configuración: pydantic-settings, leída de variables de entorno.
- Calidad: ruff, mypy `--strict` y pytest (con pytest-asyncio y httpx para los tests de la API).
- Docker: `Dockerfile` multi-stage con uv y `supercronic`, y `docker-compose.yml` con los servicios `api`, `scheduler` y `db`.

## Capas y responsabilidades

Código organizado por dominio y no por rol técnico. Ver [ADR-003](decisions/ADR-003-domain-folders-and-layers.md).

```
pyproject.toml
uv.lock
alembic.ini
migrations/                  Alembic: env.py async y versions/
src/app/
├── main.py                  create_app(): routers, manejadores de errores, ciclo de vida
├── config.py                Settings (pydantic-settings), cargadas una vez al arrancar
├── db.py                    Engine async, fábrica de sesiones y Base declarativa
├── errors.py                BusinessRuleError, la base de todos los errores de negocio
├── clock.py                 Protocolo Clock y SystemClock (la hora se inyecta)
├── html.py                  Conversión pura de fragmentos HTML a texto plano (`strip_html_tags`)
├── users/
│   ├── domain.py            User (dataclass congelada), generación/parseo de correo entrante y puerto UserRepository
│   ├── errors.py            EmailAlreadyRegistered, PasswordTooShort, InboundAddressCollision
│   ├── models.py            UserModel (SQLAlchemy)
│   ├── repository.py        SqlAlchemyUserRepository
│   ├── service.py           Casos de uso: crear usuario, obtener por id/email/correo entrante
│   ├── schemas.py           Esquemas Pydantic de entrada y salida HTTP
│   └── api.py               Router: GET /users/me
├── preferences/
│   ├── catalog.py           Catálogo cerrado de stack (`STACK_CATALOG`), alias (`STACK_ALIASES`) y `normalize_stack_term`
│   ├── countries.py         Tabla estática ISO 3166-1 alpha-2 (`ISO_COUNTRIES`, `COUNTRY_NAMES`), `lookup_country_code` y `resolve_country_name`
│   ├── domain.py            `Seniority`, `UserPreferences`, validadores/normalizadores puros y puerto `UserPreferencesRepository`
│   ├── errors.py            `InvalidPreferences`
│   ├── models.py            `UserPreferencesModel` (SQLAlchemy)
│   ├── repository.py        `SqlAlchemyUserPreferencesRepository`
│   ├── service.py           `UserPreferencesService` (lectura con defaults y reemplazo completo)
│   ├── dependencies.py      `get_user_preferences_service`
│   ├── schemas.py           Esquemas Pydantic `UserPreferencesUpdate` y `UserPreferencesResponse`
│   └── api.py               Router: GET y PUT /users/me/preferences
├── auth/
│   ├── domain.py            TokenPair, RefreshToken y el puerto RefreshTokenRepository
│   ├── errors.py            InvalidCredentials, InvalidRefreshToken, RefreshTokenReused
│   ├── passwords.py         PasswordHasher (pwdlib, Argon2)
│   ├── tokens.py            AccessTokenIssuer (PyJWT) y generación de refresh tokens
│   ├── models.py            RefreshTokenModel (SQLAlchemy)
│   ├── repository.py        SqlAlchemyRefreshTokenRepository
│   ├── service.py           Casos de uso: login, refresh, logout
│   ├── dependencies.py      get_current_user para proteger endpoints
│   ├── schemas.py           Esquemas Pydantic de entrada y salida HTTP
│   └── api.py               Router: /auth/token, /auth/refresh, /auth/logout
├── inbound/
│   ├── domain.py            InboundEmail, ParsedEmail, firma HMAC y parseo MIME puro
│   ├── errors.py            InvalidWebhookSignature, InvalidEmailPayload
│   ├── models.py            InboundEmailModel (SQLAlchemy)
│   ├── repository.py        SqlAlchemyInboundEmailRepository
│   ├── service.py           InboundEmailService (recepción y deduplicación)
│   ├── dependencies.py      get_inbound_email_service
│   ├── schemas.py           Esquema HTTP 202
│   └── api.py               Router: POST /inbound/email
├── jobs/
│   ├── domain.py            Job, JobIn, UpsertResult, JobPage, SourceIngestResult, puertos JobRepository/JobSource y build_dedup_key
│   ├── models.py            JobModel (SQLAlchemy)
│   ├── repository.py        SqlAlchemyJobRepository (upsert_many y list_jobs)
│   ├── sources.py           Adaptadores HTTP async (RemotiveSource, RemoteOkSource, GreenhouseSource, LeverSource), parseo de salario y carga de `job_boards.toml`
│   ├── service.py           JobService e ingest_jobs (persistencia, listado e ingesta independiente por fuente)
│   ├── ingest.py            CLI `python -m app.jobs.ingest` para ejecutar la ingesta y loguear resultados
│   ├── dependencies.py      get_job_service
│   ├── schemas.py           Esquemas HTTP de JobResponse y JobListResponse
│   └── api.py               Router: GET /jobs
└── health/
    └── api.py               Router: GET /health
config/
└── job_boards.toml          Lista versionada de tableros de empresas (Greenhouse y Lever)
scripts/
├── create_user.py           Alta de usuario por línea de comandos
└── heartbeat.py             Job de prueba del scheduler (registra latido en UTC sin escribir en DB)
docker/
└── scheduler/
    └── crontab              Horarios del scheduler en UTC (supercronic)
tests/
├── unit/
│   ├── app/                 Espeja src/app/; sin base de datos ni red
│   └── scripts/             Tests unitarios de scripts sin base de datos ni red
└── integration/             API completa contra PostgreSQL real
Dockerfile
docker-compose.yml
.env.example
```

Reglas entre capas:

1. `domain.py` es Python puro: no importa FastAPI, SQLAlchemy ni Pydantic.
2. `service.py` depende de los puertos de `domain.py` (protocolos), nunca de una implementación concreta. Los colaboradores se inyectan por `__init__`.
3. `repository.py` y `models.py` implementan los puertos con SQLAlchemy. Los modelos no salen de esa capa: el repositorio devuelve dataclasses de dominio.
4. `api.py` y `schemas.py` son el borde HTTP: traducen Pydantic a dominio, llaman al servicio y traducen los errores de negocio a respuestas HTTP.
5. Un dominio puede usar el `service.py` de otro (por ejemplo, `auth` usa `users`), nunca sus modelos ni su repositorio.

## Convenciones críticas

- Los montos de dinero, cuando una app los agregue, se guardan como `NUMERIC` y se manejan con `Decimal`. Nunca `float`.
- Toda fecha y hora se guarda en UTC (`TIMESTAMP WITH TIME ZONE`) y se obtiene del `Clock` inyectado, nunca de `datetime.now()` directo en el dominio o los servicios.
- Los ids son UUID generados por la aplicación.
- Cada cambio de esquema es una migración de Alembic versionada; nunca `create_all()` fuera de los tests.
- Los errores de negocio heredan de `BusinessRuleError`, uno por regla. Solo el borde HTTP los convierte en códigos de estado.
- Los secretos solo vienen del entorno. `.env.example` lista todas las variables con valores vacíos y `.env` nunca se versiona.
- Los textos que devuelve la API (`detail` de los errores) van en inglés.

## Mapa de rutas

| Método | Ruta | Autenticación | Qué hace |
|---|---|---|---|
| GET | `/health` | No | Confirma que la API y la base responden |
| POST | `/auth/token` | No | Login con email y contraseña; devuelve el par de tokens |
| POST | `/auth/refresh` | No (usa el refresh token) | Rota el refresh token y devuelve un par nuevo |
| POST | `/auth/logout` | No (usa el refresh token) | Revoca la sesión del refresh token |
| GET | `/users/me` | Bearer | Devuelve el usuario autenticado |
| GET | `/users/me/preferences` | Bearer | Devuelve las preferencias del usuario autenticado o los valores por defecto |
| PUT | `/users/me/preferences` | Bearer | Reemplaza el documento completo de preferencias tras normalizar y validar |
| POST | `/inbound/email` | Firma HMAC-SHA256 | Recibe correo entrante crudo del Worker y lo guarda por usuario |
| GET | `/jobs` | Bearer | Lista ofertas normalizadas paginadas por `posted_at` descendente (`NULLS LAST`) |

El detalle de cada ruta y sus reglas está en [areas/auth.md](areas/auth.md), [areas/preferences.md](areas/preferences.md), [areas/inbound-email.md](areas/inbound-email.md) y [areas/jobs.md](areas/jobs.md).

## Decisiones

- [ADR-001](decisions/ADR-001-postgresql-sqlalchemy-async.md): PostgreSQL con SQLAlchemy 2.0 async y Alembic.
- [ADR-002](decisions/ADR-002-jwt-refresh-token-rotation.md): JWT de vida corta y refresh token rotativo con detección de reúso.
- [ADR-003](decisions/ADR-003-domain-folders-and-layers.md): carpetas por dominio y capas con puertos.
- [ADR-004](decisions/ADR-004-template-copied-per-app.md): plantilla que se copia por app en lugar de una API compartida.

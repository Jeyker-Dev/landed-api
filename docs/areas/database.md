# Base de datos

Decisión de base: [ADR-001](../decisions/ADR-001-postgresql-sqlalchemy-async.md).

## Tablas de dominio

### `users`

| Columna | Tipo | Reglas |
|---|---|---|
| `id` | `UUID` | Clave primaria, generada por la aplicación |
| `email` | `VARCHAR(320)` | Único, normalizado en minúsculas |
| `inbound_local_part` | `VARCHAR(64)` | No nulo, único, con índice; formato `{prefix}.{suffix}` |
| `password_hash` | `TEXT` | Hash Argon2 de pwdlib |
| `is_active` | `BOOLEAN` | `true` por defecto |
| `created_at` | `TIMESTAMPTZ` | UTC |
| `updated_at` | `TIMESTAMPTZ` | UTC |

### `user_preferences`

| Columna | Tipo | Reglas |
|---|---|---|
| `user_id` | `UUID` | Clave primaria y FK a `users.id`, `ON DELETE CASCADE` |
| `seniority` | `TEXT[]` | Arreglo de niveles (`junior`, `mid`, `senior`, `staff`, `lead`), `{}` por defecto |
| `stack` | `TEXT[]` | Arreglo de slugs canónicos del catálogo, `{}` por defecto |
| `time_zone` | `TEXT` | Nombre IANA válido, `NULL` si falta |
| `min_salary` | `INTEGER` | Salario mínimo `>= 0`, `NULL` si falta; `CHECK` emparejado con `min_salary_currency` |
| `min_salary_currency` | `CHAR(3)` | Código ISO 4217 en mayúsculas, `NULL` si falta; `CHECK` emparejado con `min_salary` |
| `languages` | `TEXT[]` | Arreglo de códigos ISO 639-1 en minúsculas, `{}` por defecto |
| `country` | `CHAR(2)` | Código ISO 3166-1 alpha-2 en mayúsculas, `NULL` si falta |
| `updated_at` | `TIMESTAMPTZ` | UTC |

### `refresh_tokens`

| Columna | Tipo | Reglas |
|---|---|---|
| `id` | `UUID` | Clave primaria |
| `user_id` | `UUID` | FK a `users.id`, `ON DELETE CASCADE`, con índice |
| `family_id` | `UUID` | Una por login, con índice |
| `token_hash` | `CHAR(64)` | SHA-256 en hexadecimal del token, único |
| `expires_at` | `TIMESTAMPTZ` | UTC |
| `revoked_at` | `TIMESTAMPTZ` | `NULL` mientras está activo |
| `created_at` | `TIMESTAMPTZ` | UTC |

### `inbound_emails`

| Columna | Tipo | Reglas |
|---|---|---|
| `id` | `UUID` | Clave primaria, generada por la aplicación |
| `user_id` | `UUID` | FK a `users.id`, `ON DELETE CASCADE`, con índice |
| `message_id` | `TEXT` | Cabecera `Message-ID` o SHA-256 del cuerpo crudo si falta; `UNIQUE(user_id, message_id)` |
| `from_address` | `TEXT` | Dirección remitente extraída de `From` |
| `subject` | `TEXT` | `NULL` si falta |
| `body_text` | `TEXT` | Parte `text/plain` o HTML sin etiquetas si solo hay HTML |
| `body_html` | `TEXT` | `NULL` si solo hay texto plano |
| `sent_at` | `TIMESTAMPTZ` | Cabecera `Date` en UTC; `NULL` si falta o es inválida |
| `received_at` | `TIMESTAMPTZ` | UTC (del `Clock` del servidor) |
| `raw_size` | `INTEGER` | Tamaño en bytes del MIME recibido |

### `jobs`

| Columna | Tipo | Reglas |
|---|---|---|
| `id` | `UUID` | Clave primaria, generada por la aplicación |
| `source` | `TEXT` | Fuente de origen (p. ej. `remotive`); `UNIQUE(source, external_id)` |
| `external_id` | `TEXT` | Identificador de la oferta en la fuente |
| `url` | `TEXT` | URL de la oferta |
| `title` | `TEXT` | Título normalizado de la oferta |
| `company` | `TEXT` | Nombre de la empresa |
| `description` | `TEXT` | Descripción, `NULL` si falta |
| `location` | `TEXT` | Ubicación, `NULL` si falta |
| `remote_scope` | `TEXT` | Alcance remoto crudo (p. ej. `Worldwide`, `USA only`), `NULL` si falta |
| `salary_min` | `INTEGER` | Salario mínimo entero, `NULL` si falta |
| `salary_max` | `INTEGER` | Salario máximo entero, `NULL` si falta |
| `salary_currency` | `VARCHAR(3)` | Código ISO de moneda, `NULL` si falta |
| `tags` | `TEXT[]` | Arreglo de etiquetas, `{}` por defecto |
| `posted_at` | `TIMESTAMPTZ` | Fecha de publicación en UTC, con índice, `NULL` si falta |
| `fetched_at` | `TIMESTAMPTZ` | Fecha de captura en UTC, no nula |
| `dedup_key` | `TEXT` | Clave normalizada de deduplicación `(company, title)`, con índice |

## Reglas

- Una migración de Alembic por cambio de esquema, con un mensaje descriptivo (`alembic revision --autogenerate -m "create users"`), revisada a mano antes de aplicarla.
- La migración inicial crea `users` y `refresh_tokens`.
- Los tests de integración usan una base aparte (`app_test`) en el mismo servicio `db`, nunca la de desarrollo.
- La URL de conexión usa el driver async: `postgresql+asyncpg://...`.

## Riesgos conocidos

- `refresh_tokens` crece con cada rotación y no hay limpieza automática todavía (está en el backlog).
- Cambiar `JWT_SECRET` invalida todas las sesiones de access token, pero no los refresh tokens.

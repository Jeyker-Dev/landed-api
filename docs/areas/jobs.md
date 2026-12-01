# Ofertas de trabajo (`jobs`)

Modelo normalizado, deduplicación entre fuentes y endpoint de lectura de ofertas (`src/app/jobs/`).

## Endpoint

### `GET /jobs`

- Autenticación: cabecera `Authorization: Bearer <access_token>` (`get_current_user`). Sin token válido devuelve `401`.
- Parámetros de consulta:
  - `limit`: entero entre `1` y `100` (`20` por defecto). Valores fuera de rango devuelven `422`.
  - `offset`: entero mayor o igual a `0` (`0` por defecto).
- Orden: `posted_at DESC NULLS LAST` (con desempate determinista por `fetched_at DESC, id ASC`).
- Respuesta `200`:

  ```json
  {
    "items": [
      {
        "id": "<uuid>",
        "source": "remotive",
        "external_id": "12345",
        "url": "https://...",
        "title": "Senior Python Engineer",
        "company": "Acme Inc.",
        "description": "...",
        "location": "Remote",
        "remote_scope": "Worldwide",
        "salary_min": 90000,
        "salary_max": 120000,
        "salary_currency": "USD",
        "tags": ["python", "fastapi"],
        "posted_at": "2026-12-01T10:00:00Z",
        "fetched_at": "2026-12-01T12:00:00Z",
        "dedup_key": "acme::senior python engineer"
      }
    ],
    "total": 1,
    "limit": 20,
    "offset": 0
  }
  ```

## Normalización y deduplicación

1. **`build_dedup_key(company, title)`**: función pura en `src/app/jobs/domain.py`. Pasa a minúsculas, elimina acentos (`NFKD`), colapsa puntuación y espacios, quita sufijos societarios al final de la empresa (`inc`, `llc`, `ltd`, `gmbh`, `sa`, `corp`) y conserva intactos los términos de seniority en el título.
2. **`upsert_many(jobs)`**: devuelve `UpsertResult(inserted, updated, skipped_duplicates)`:
   - Si ya existe `(source, external_id)`, actualiza los campos mutables y `fetched_at`.
   - Si es de otra fuente (`source` distinto) pero coincide `dedup_key` con una oferta existente, se omite y se suma a `skipped_duplicates`, conservando la primera.
   - En otro caso inserta una fila nueva.

## Ingesta de fuentes externas (`src/app/jobs/sources.py`, `ingest.py`)

El caso de uso `ingest_jobs(sources, repository)` (`src/app/jobs/service.py`) ejecuta cada fuente (`JobSource`) de forma independiente. Si una fuente falla (error HTTP, timeout o JSON inválido), se registra en logs y no detiene al resto; devuelve un `SourceIngestResult` por fuente (`source`, `fetched`, `inserted`, `updated`, `skipped_duplicates`, `error`).

### Fuentes activas (Fase 1)

Los adaptadores HTTP usan `httpx.AsyncClient` con timeout de `20` segundos y cabecera `User-Agent: landed-api/<version> (+https://landed-api.duckdns.org)`. En todas las fuentes se recortan los espacios de las cadenas, se elimina el HTML de las descripciones dejándolas en texto plano y se descartan con log de advertencia los ítems individuales inválidos sin abortar el lote.

1. **`remotive`** (`RemotiveSource` — `GET https://remotive.com/api/remote-jobs`):
   - Lee el arreglo `jobs`.
   - Mapeo: `id` -> `external_id`, `url`, `title`, `company_name` -> `company`, `description` (sin HTML), `candidate_required_location` -> `remote_scope`, `tags`, `publication_date` -> `posted_at` (en UTC).
   - `salary`: solo rellena `salary_min`, `salary_max` y `salary_currency` cuando el texto libre es un rango o monto anual inequívoco con moneda explícita; en cualquier otro caso (por hora, `Competitive`, sin moneda, abierto) deja `null`.
2. **`remoteok`** (`RemoteOkSource` — `GET https://remoteok.com/api`):
   - Omite elementos sin clave `id` (como el aviso legal inicial del feed).
   - Mapeo: `id` -> `external_id`, `url`, `position` -> `title`, `company`, `description` (sin HTML), `location` -> `remote_scope`, `tags`, `date` o `epoch` -> `posted_at` (en UTC).
   - `salary_min` y `salary_max`: `0` se convierte en `null`; asigna `salary_currency = "USD"` cuando alguno de los dos límites está presente.

### Programación y ejecución manual

- **Horario automático**: `docker/scheduler/crontab` ejecuta `python -m app.jobs.ingest` cada 4 horas en UTC (`0 */4 * * *`) mediante `supercronic` en el servicio `scheduler`. Emite una línea estructurada en log `INFO` por fuente con sus conteos (`source=... fetched=... inserted=... updated=... skipped_duplicates=... error=...`) y sale con código distinto de `0` si alguna fuente reportó error.
- **Ejecución manual en local**:
  ```bash
  uv run python -m app.jobs.ingest
  ```
- **Ejecución manual con Docker Compose**:
  ```bash
  docker compose run --rm scheduler python -m app.jobs.ingest
  ```
  (En producción: `docker compose -f compose.prod.yml run --rm scheduler python -m app.jobs.ingest`).

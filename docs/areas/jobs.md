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

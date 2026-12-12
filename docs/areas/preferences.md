# Preferencias del usuario (`preferences`)

Perfil y filtros de búsqueda laboral por usuario (`src/app/preferences/`).

## Endpoints

### `GET /users/me/preferences`

- Autenticación: cabecera `Authorization: Bearer <access_token>` (`get_current_user`). Sin token válido devuelve `401` (`{"detail": "Could not validate credentials"}` con cabecera `WWW-Authenticate: Bearer`).
- Respuesta `200`: devuelve las preferencias guardadas del usuario autenticado o, si nunca guardó ninguna, los valores por defecto:

  ```json
  {
    "seniority": [],
    "stack": [],
    "time_zone": null,
    "min_salary": null,
    "min_salary_currency": null,
    "languages": [],
    "country": null,
    "updated_at": null
  }
  ```

### `PUT /users/me/preferences`

- Autenticación: cabecera `Authorization: Bearer <access_token>` (`get_current_user`). Sin token válido devuelve `401`.
- Comportamiento: valida, normaliza y reemplaza el documento completo de preferencias del usuario autenticado (`user_preferences`), actualizando `updated_at` con el `Clock` inyectado en UTC.
- Respuesta `200`: devuelve el documento guardado y normalizado con el mismo esquema que `GET /users/me/preferences`.
- Errores de validación (`422`): si algún campo incumple las reglas del dominio o el esquema de entrada.

## Reglas de negocio y normalización

1. **Aislamiento por usuario**: cada consulta y reemplazo filtra por `current_user.id`; un usuario nunca puede leer ni modificar las preferencias de otro.
2. **`seniority`**: selección múltiple sobre un enum cerrado (`junior`, `mid`, `senior`, `staff`, `lead`). Se recorta, pasa a minúsculas y deduplica preservando el orden. Una lista vacía (`[]`) significa "cualquiera". Valores fuera del enum devuelven `422`.
3. **`stack`**: catálogo cerrado de tecnologías con slugs canónicos definido en `src/app/preferences/catalog.py` (`STACK_CATALOG`), acompañado de un mapa de alias (`STACK_ALIASES`, p. ej. `golang -> go`, `ts -> typescript`, `js -> javascript`, `node.js -> node`, `postgres -> postgresql`, `k8s -> kubernetes`, `py -> python`). La función pública `normalize_stack_term(term)` recorta, pasa a minúsculas, resuelve alias y devuelve el slug canónico o `None` si es desconocido (reutilizable luego para normalizar tags de ofertas). En `PUT /users/me/preferences`, los valores desconocidos devuelven `422` y la lista final se deduplica preservando el orden.
4. **`time_zone`**: nombre IANA validado con `zoneinfo.ZoneInfo` (p. ej. `UTC`, `America/Argentina/Buenos_Aires`). Se recortan los espacios extremos manteniendo la capitalización canónica IANA. Por defecto `null`. Nombres inválidos o vacíos devuelven `422`.
5. **`min_salary` y `min_salary_currency`**: `min_salary` es un entero `>= 0` (no booleano) y `min_salary_currency` es un código ISO 4217 de 3 letras normalizado a mayúsculas (p. ej. `USD`, `EUR`). Ambos deben ser `null` o ambos estar presentes (validado también por `CHECK` en PostgreSQL). Por defecto ambos son `null`.
6. **`languages`**: lista de códigos ISO 639-1 de dos letras en minúsculas (p. ej. `es`, `en`, `pt`). Se recorta, pasa a minúsculas y deduplica preservando el orden. Códigos inválidos devuelven `422`.
7. **`country`**: código de país ISO 3166-1 alpha-2 en mayúsculas (p. ej. `AR`, `DE`, `US`), validado contra el catálogo estático de `src/app/preferences/countries.py`. Se recorta y normaliza a mayúsculas. Por defecto `null`. Códigos desconocidos o inválidos devuelven `422`.

## Errores de dominio

- `InvalidPreferences` (`src/app/preferences/errors.py`, hereda de `BusinessRuleError`): se lanza cuando falla cualquier regla de validación de preferencias en la capa de dominio/servicio; en el borde HTTP se traduce a `422`.

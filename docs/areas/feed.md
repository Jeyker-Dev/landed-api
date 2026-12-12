# Feed

`GET /feed` devuelve las ofertas guardadas ordenadas por puntaje de
compatibilidad con las preferencias del usuario autenticado.

## Respuesta

- `items`: cada elemento tiene `job` (los mismos campos que `GET /jobs`),
  `score` (0 a 100) y `reasons` (una entrada por regla aplicada, con
  `rule`, `points` y `detail`).
- `total`, `limit` y `offset`. `limit` va de 1 a 100 (por defecto 20).

## Cómo se calcula

El puntaje se calcula al leer, no se guarda por usuario. Cada regla se
evalúa en `src/app/feed/domain.py` (`score_job`, función pura):

| Regla | Puntos | Cuándo aplica |
| --- | --- | --- |
| `stack` | hasta 40 | El usuario tiene stack. Proporcional a los términos coincidentes. |
| `seniority` | 20 o 0 | El usuario tiene seniority y el título indica un nivel. |
| `salary` | 15 o 0 | El usuario tiene salario mínimo y la oferta tiene la misma moneda. |
| `remote_location` | +25 o -25 | Siempre (salvo exclusión). Suma con ubicación clara o país coincidente; resta si falta país, es regional o está vacía. |

El total se limita a 0..100. Una regla sin dato de preferencia se omite,
así que un usuario sin salario configurado no puede llegar a 100.

## Bloqueo por país y ubicación ambigua

`detect_country_lock(remote_scope)` (`src/app/feed/domain.py`) detecta
bloqueos explícitos a un único país usando la tabla cerrada de nombres y
alias en `src/app/preferences/countries.py` (p. ej. `"remote: United States"`,
`"USA only"`, `"US only"`, `"United States only"` -> `US`;
`"Remote - Germany"`, `"Germany only"` -> `DE`).

- **País distinto al del usuario**: si la oferta tiene un bloqueo a un
  único país y el usuario tiene `country` configurado con otro código, la
  oferta se excluye del feed (no aparece en `items` ni cuenta en `total`).
- **País coincidente**: si `user.country` coincide con el país del bloqueo,
  la oferta suma `+25` en `remote_location` y el motivo nombra el país.
- **Usuario sin país (`country: null`)**: un bloqueo de país no puede
  evaluarse contra el usuario. La oferta **no se excluye** y recibe la
  penalización de `-25` como ubicación ambigua.
- **Ubicación vacía o regional**: una oferta sin `remote_scope` o con
  bloqueos regionales/multipais (`"Americas only"`, `"Americas / Europe"`,
  `"EMEA"`, etc.) **no se excluye** y recibe `-25` puntos como ubicación
  ambigua.
- **Sin bloqueo reconocido**: valores como `"Remote"`, `"Remote - Worldwide"`
  o nombres desconocidos fuera de la tabla cerrada pasan como ubicación
  remota declarada (`+25`).

## Límites actuales

- La exclusión aplica solo a bloqueos de un único país. Los bloqueos
  regionales (`"Americas only"`, `"Americas / Europe"`, `"EMEA"`) o
  multipais no se excluyen en esta fase: conservan la penalización de
  `-25` por ubicación ambigua.
- La inferencia de seniority usa palabras del título (junior, senior,
  staff, lead, principal, head, mid). Títulos sin esas palabras no
  puntúan esa regla.
- Idiomas y zona horaria de la oferta no se comparan (la fuente no los
  provee).
- Todas las ofertas se puntúan en cada petición. Con mucho volumen habrá
  que guardar puntajes por usuario.

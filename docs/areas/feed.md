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
| `remote_location` | +25 o -25 | Siempre. Con ubicación declarada suma; si está vacía, resta. |

El total se limita a 0..100. Una regla sin dato de preferencia se omite,
así que un usuario sin salario configurado no puede llegar a 100.

## Ubicación ambigua

Una oferta sin `remote_scope` no se excluye: baja 25 puntos y el motivo
"ubicación no clara: verificar antes de postular" aparece en `reasons`.

Los bloqueos explícitos por país o zona horaria (por ejemplo "US only")
todavía no se excluyen: las preferencias no guardan el país del usuario.

## Límites actuales

- La inferencia de seniority usa palabras del título (junior, senior,
  staff, lead, principal, head, mid). Títulos sin esas palabras no
  puntúan esa regla.
- Idiomas y zona horaria de la oferta no se comparan (la fuente no los
  provee).
- Todas las ofertas se puntúan en cada petición. Con mucho volumen habrá
  que guardar puntajes por usuario.

# Visión

## Qué es

`landed-api` es el backend de Landed: guarda el perfil y los filtros de cada usuario, las ofertas de trabajo remoto, las postulaciones y los emails que el usuario reenvía a su dirección de Landed. Incluye el worker `scheduler` que trae ofertas y procesa esos emails.

La visión del producto, el roadmap y el diseño viven en el repositorio de la app, [landed-app](https://github.com/Jeyker-Dev/landed-app) (carpeta local `landed`), en `docs/` (ver `00-vision.md`, `01-architecture.md` y `roadmap.md`). Las tareas y los ADR del producto viven en FunWork (proyecto Landed, id 4).

## Origen

Nació como copia de `fastapi-starter-kit` (ver [ADR-004](decisions/ADR-004-template-copied-per-app.md)): auth con JWT y refresh token rotativo, PostgreSQL, Alembic, Docker y tooling de calidad ya resueltos.

## Alcance

- Auth con alta de usuarios por CLI (el registro público llega en la Fase 6 del roadmap de la app).
- Datos aislados por usuario desde el inicio: toda consulta filtra por el usuario autenticado.
- Correo entrante: una dirección propia por usuario y un webhook que guarda cada email reenviado (Fase 0).

## Fuera de alcance

- Leer el buzón del usuario con la API de Gmail: solo se recibe lo que el usuario reenvía.
- Scraping de plataformas que lo prohíben (LinkedIn, Indeed).
- Interfaz web propia.

# Correo entrante

Contrato entre el Cloudflare Email Worker (ADR-005 en FunWork) y `landed-api` para recibir los correos reenviados a `*@in.<dominio>`.

## Endpoint

### `POST /inbound/email`

No usa JWT de usuario; la única autenticación es la firma HMAC-SHA256 del Worker.

#### Cabeceras requeridas

| Cabecera | Valor | Regla |
|---|---|---|
| `Content-Type` | `message/rfc822` | El cuerpo contiene los bytes crudos del mensaje RFC 822 / MIME |
| `X-Landed-Recipient` | Dirección del sobre SMTP | Destinatario del sobre (`envelope recipient`). Se usa esta cabecera y no `To:`, porque los correos reenviados suelen conservar el `To:` original |
| `X-Landed-Timestamp` | Segundos Unix (entero) | Ventana máxima de ±300 segundos respecto al `Clock` del servidor (protección contra replay) |
| `X-Landed-Signature` | Hex en minúsculas | `HMAC-SHA256(INBOUND_WEBHOOK_SECRET, f"{timestamp}.{recipient}.".encode() + raw_body)` |

#### Respuestas

- **202** `{"status": "accepted"}`:
  - El correo se parseó y se guardó para el usuario dueño de `X-Landed-Recipient`.
  - **O** el destinatario no existe, no coincide con `INBOUND_EMAIL_DOMAIN`, está inactivo o es un duplicado (`(user_id, message_id)` ya existe): el correo se descarta en silencio y se registra en `INFO` sin incluir el cuerpo, para que quien envía no pueda probar qué direcciones existen ni fallar en reintentos del Worker.
- **400** `{"detail": "Invalid email payload"}`: solo cuando el cuerpo no puede parsearse como un email en absoluto (vacío, sin cabeceras estándar de email o estructura malformada).
- **401** `{"detail": "Invalid webhook signature"}`: falta alguna cabecera firmada, el timestamp no es un entero válido o supera los 300 segundos de diferencia respecto a ahora, o la firma no coincide (comparada con `hmac.compare_digest`).
- **413** `{"detail": "Payload too large"}`: el cuerpo supera `INBOUND_MAX_BYTES` (`5 MiB` por defecto). Se verifica primero con `Content-Length` y también al leer el stream por bloques para cortar antes de cargar todo en memoria.

## Reglas de parseo y almacenamiento

1. **Parseo**: función pura (`parse_inbound_email`) con el paquete estándar `email` y `policy.default`.
2. **Cuerpo**: se prefiere la parte `text/plain` para `body_text`; si solo existe HTML, se guarda en `body_html` y una versión sin etiquetas (`<script>` y `<style>` excluidos) en `body_text`. Se decodifican cabeceras RFC 2047 y charsets. Los adjuntos se ignoran y el MIME crudo no se almacena.
3. **Deduplicación**: `message_id` sale de la cabecera `Message-ID` (o del SHA-256 en hex del cuerpo crudo si falta) y forma una restricción `UNIQUE(user_id, message_id)`.
4. **Fechas**: `sent_at` sale de `Date` convertido a UTC (`NULL` si falta o es inválida); `received_at` proviene del `Clock` inyectado en UTC.

## Errores de dominio

Todos heredan de `BusinessRuleError` (`src/app/errors.py`):

| Error | Cuándo | Respuesta HTTP |
|---|---|---|
| `InvalidWebhookSignature` | Firma ausente/inválida o timestamp fuera de ±300 s | 401 |
| `InvalidEmailPayload` | Cuerpo no parseable como email | 400 |

## Cloudflare Email Worker

El Worker vive en `worker/` (`worker/src/index.ts`, `worker/wrangler.toml`, `worker/package.json`) y conecta Cloudflare Email Routing con `POST /inbound/email`.

### Flujo y reglas

1. **Límite de tamaño**: verifica `message.rawSize` y lee el stream `message.raw` por bloques hasta `INBOUND_MAX_BYTES` (`5242880` bytes por defecto). Si supera el límite, llama a `message.setReject(...)` sin enviar nada a la API.
2. **Firma HMAC-SHA256**: calcula con Web Crypto `HMAC-SHA256(INBOUND_WEBHOOK_SECRET, "${ts}.${message.to}." + rawBytes)` en hexadecimal minúsculas (preservando los bytes crudos sin re-codificar a UTF-8).
3. **Envío y reintentos**: hace `POST` a `${LANDED_API_URL}/inbound/email` con `Content-Type: message/rfc822`, `X-Landed-Recipient`, `X-Landed-Timestamp` y `X-Landed-Signature`.
   - **2xx**: entrega aceptada.
   - **4xx**: llama a `message.setReject(...)` y termina sin lanzar error (error permanente, Cloudflare no reintenta).
   - **5xx** o error de red: lanza excepción para que Cloudflare Email Routing reintente la entrega.
4. **Contrato cruzado**: `worker/test/index.test.ts` (vitest) y `tests/unit/app/inbound/domain_test.py` (pytest) fijan un mismo vector de prueba con bytes no UTF-8 para verificar paridad exacta entre Web Crypto y Python.

### Despliegue del Worker (cuando exista el dominio)

El Worker no se despliega todavía porque depende de comprar un dominio y delegar su DNS en Cloudflare. Cuando esté listo:

1. Agregar el dominio a Cloudflare DNS y activar **Email Routing**.
2. En `worker/`, instalar dependencias (`npm ci`) y verificar `LANDED_API_URL` en `worker/wrangler.toml` (`https://landed-api.duckdns.org`).
3. Cargar el secreto compartido (mismo valor que `INBOUND_WEBHOOK_SECRET` en `~/landed-api/.env` del VPS; nunca en `wrangler.toml`):
   ```bash
   npx wrangler secret put INBOUND_WEBHOOK_SECRET
   ```
4. Desplegar el Worker:
   ```bash
   npx wrangler deploy
   ```
5. En el panel de Cloudflare (**Email Routing → Routing rules**), asociar la regla catch-all del subdominio `in.<dominio>` (o las direcciones configuradas) al Worker `landed-inbound-email`.
6. Actualizar `INBOUND_EMAIL_DOMAIN=in.<dominio>` en `~/landed-api/.env` en el VPS y reiniciar el servicio `api`.

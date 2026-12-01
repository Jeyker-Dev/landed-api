export const DEFAULT_INBOUND_MAX_BYTES = 5 * 1024 * 1024;

export interface Env {
  LANDED_API_URL: string;
  INBOUND_WEBHOOK_SECRET: string;
  INBOUND_MAX_BYTES?: string;
}

export class PayloadTooLargeError extends Error {
  constructor(maxBytes: number) {
    super(`Email exceeds maximum allowed size of ${maxBytes} bytes`);
    this.name = "PayloadTooLargeError";
  }
}

export function resolveMaxBytes(rawLimit?: string): number {
  if (!rawLimit) {
    return DEFAULT_INBOUND_MAX_BYTES;
  }
  const parsed = Number.parseInt(rawLimit, 10);
  if (!Number.isFinite(parsed) || parsed <= 0) {
    return DEFAULT_INBOUND_MAX_BYTES;
  }
  return parsed;
}

export async function readBoundedStream(
  stream: ReadableStream<Uint8Array>,
  maxBytes: number,
): Promise<Uint8Array> {
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let totalBytes = 0;

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      totalBytes += value.byteLength;
      if (totalBytes > maxBytes) {
        await reader.cancel("Payload too large");
        throw new PayloadTooLargeError(maxBytes);
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }

  const combined = new Uint8Array(totalBytes);
  let offset = 0;
  for (const chunk of chunks) {
    combined.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return combined;
}

export async function signInboundPayload(
  secret: string,
  timestamp: string,
  recipient: string,
  rawBody: Uint8Array,
): Promise<string> {
  const encoder = new TextEncoder();
  const prefix = encoder.encode(`${timestamp}.${recipient}.`);
  const payload = new Uint8Array(prefix.byteLength + rawBody.byteLength);
  payload.set(prefix, 0);
  payload.set(rawBody, prefix.byteLength);

  const key = await crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const signatureBuffer = await crypto.subtle.sign("HMAC", key, payload);
  return Array.from(new Uint8Array(signatureBuffer), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
}

export async function handleEmail(
  message: ForwardableEmailMessage,
  env: Env,
  nowMs: number = Date.now(),
): Promise<void> {
  if (!env.LANDED_API_URL || !env.INBOUND_WEBHOOK_SECRET) {
    throw new Error("Missing LANDED_API_URL or INBOUND_WEBHOOK_SECRET");
  }

  const maxBytes = resolveMaxBytes(env.INBOUND_MAX_BYTES);
  if (typeof message.rawSize === "number" && message.rawSize > maxBytes) {
    message.setReject(`Payload too large (max ${maxBytes} bytes)`);
    return;
  }

  let rawBody: Uint8Array;
  try {
    rawBody = await readBoundedStream(message.raw, maxBytes);
  } catch (error) {
    if (error instanceof PayloadTooLargeError) {
      message.setReject(`Payload too large (max ${maxBytes} bytes)`);
      return;
    }
    throw error;
  }

  const timestamp = Math.floor(nowMs / 1000).toString();
  const signature = await signInboundPayload(
    env.INBOUND_WEBHOOK_SECRET,
    timestamp,
    message.to,
    rawBody,
  );
  const endpoint = `${env.LANDED_API_URL.replace(/\/+$/, "")}/inbound/email`;

  const response = await fetch(endpoint, {
    method: "POST",
    headers: {
      "Content-Type": "message/rfc822",
      "X-Landed-Recipient": message.to,
      "X-Landed-Timestamp": timestamp,
      "X-Landed-Signature": signature,
    },
    body: rawBody,
  });

  if (response.ok) {
    return;
  }

  const detail = await response.text().catch(() => "");
  if (response.status >= 400 && response.status < 500) {
    message.setReject(
      `Webhook rejected email (${response.status})${detail ? `: ${detail}` : ""}`,
    );
    return;
  }

  throw new Error(
    `Webhook delivery failed (${response.status})${detail ? `: ${detail}` : ""}`,
  );
}

export default {
  async email(message: ForwardableEmailMessage, env: Env): Promise<void> {
    await handleEmail(message, env);
  },
};

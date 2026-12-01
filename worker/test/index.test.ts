import { describe, expect, it, vi } from "vitest";

import worker, { handleEmail, signInboundPayload, type Env } from "../src/index.js";

// Shared contract vector mirrored in tests/unit/app/inbound/domain_test.py.
const CONTRACT_SECRET = "test-inbound-webhook-secret-32-chars";
const CONTRACT_TIMESTAMP = "1796050800";
const CONTRACT_RECIPIENT = "alice.8f3k2q1234@in.landed.local";
const CONTRACT_RAW_BODY = new Uint8Array([
  ...new TextEncoder().encode(
    'From: "Acme Recruiting" <jobs@acme.com>\r\n' +
      "To: alice.8f3k2q1234@in.landed.local\r\n" +
      "Subject: Oferta: Caf",
  ),
  0xe9,
  ...new TextEncoder().encode(
    "\r\nMessage-ID: <contract-1@acme.com>\r\n" +
      "Content-Type: text/plain; charset=iso-8859-1\r\n\r\n" +
      "Hola caf",
  ),
  0xe9,
]);
const CONTRACT_SIGNATURE =
  "d220aa871bfec0e8798a3b874af7cef6da8aba54414cde2735568dc6e7092809";

function makeStream(chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(chunk);
      }
      controller.close();
    },
  });
}

function makeMessage(options: {
  to?: string;
  chunks?: Uint8Array[];
  rawSize?: number;
}): {
  message: ForwardableEmailMessage;
  setReject: ReturnType<typeof vi.fn>;
} {
  const chunks = options.chunks ?? [CONTRACT_RAW_BODY];
  const computedSize = chunks.reduce((acc, c) => acc + c.byteLength, 0);
  const setReject = vi.fn();
  const message = {
    from: "jobs@acme.com",
    to: options.to ?? CONTRACT_RECIPIENT,
    raw: makeStream(chunks),
    rawSize: options.rawSize ?? computedSize,
    headers: new Headers(),
    setReject,
    forward: vi.fn(),
    reply: vi.fn(),
  } as unknown as ForwardableEmailMessage;
  return { message, setReject };
}

function makeEnv(overrides: Partial<Env> = {}): Env {
  return {
    LANDED_API_URL: "https://landed-api.duckdns.org/",
    INBOUND_WEBHOOK_SECRET: CONTRACT_SECRET,
    INBOUND_MAX_BYTES: "5242880",
    ...overrides,
  };
}

describe("signInboundPayload", () => {
  it("matches the Python HMAC-SHA256 verifier for the fixed contract vector", async () => {
    const signature = await signInboundPayload(
      CONTRACT_SECRET,
      CONTRACT_TIMESTAMP,
      CONTRACT_RECIPIENT,
      CONTRACT_RAW_BODY,
    );

    expect(signature).toBe(CONTRACT_SIGNATURE);
  });
});

describe("email worker handler", () => {
  it("posts raw MIME bytes with signed headers on 202 response", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('{"status":"accepted"}', { status: 202 }));
    vi.stubGlobal("fetch", fetchMock);
    const { message, setReject } = makeMessage({});

    try {
      await handleEmail(message, makeEnv(), Number(CONTRACT_TIMESTAMP) * 1000);
    } finally {
      vi.unstubAllGlobals();
    }

    expect(setReject).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("https://landed-api.duckdns.org/inbound/email");
    expect(init.method).toBe("POST");
    expect(init.headers).toEqual({
      "Content-Type": "message/rfc822",
      "X-Landed-Recipient": CONTRACT_RECIPIENT,
      "X-Landed-Timestamp": CONTRACT_TIMESTAMP,
      "X-Landed-Signature": CONTRACT_SIGNATURE,
    });
    expect(init.body).toEqual(CONTRACT_RAW_BODY);
  });

  it("calls setReject and does not throw on 4xx responses", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(new Response('{"detail":"Invalid email payload"}', { status: 400 }));
    vi.stubGlobal("fetch", fetchMock);
    const { message, setReject } = makeMessage({});

    try {
      await expect(
        handleEmail(message, makeEnv(), Number(CONTRACT_TIMESTAMP) * 1000),
      ).resolves.toBeUndefined();
    } finally {
      vi.unstubAllGlobals();
    }

    expect(setReject).toHaveBeenCalledTimes(1);
    expect(setReject.mock.calls[0]?.[0]).toContain("400");
  });

  it("throws without calling setReject on 5xx responses so Cloudflare retries", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("Service unavailable", { status: 503 }));
    vi.stubGlobal("fetch", fetchMock);
    const { message, setReject } = makeMessage({});

    try {
      await expect(
        handleEmail(message, makeEnv(), Number(CONTRACT_TIMESTAMP) * 1000),
      ).rejects.toThrow("503");
    } finally {
      vi.unstubAllGlobals();
    }

    expect(setReject).not.toHaveBeenCalled();
  });

  it("rejects oversized emails without calling fetch", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const { message, setReject } = makeMessage({
      chunks: [new Uint8Array(60), new Uint8Array(60)],
      rawSize: 10, // Even if rawSize underreports, streaming cap catches it.
    });

    try {
      await worker.email(message, makeEnv({ INBOUND_MAX_BYTES: "100" }));
    } finally {
      vi.unstubAllGlobals();
    }

    expect(setReject).toHaveBeenCalledTimes(1);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

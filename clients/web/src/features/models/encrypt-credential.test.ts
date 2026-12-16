import { describe, expect, it } from "vitest";

import type { KeyEncryption } from "@/features/models/api";
import {
  apiKeyProblem,
  encryptCredential,
} from "@/features/models/encrypt-credential";

const subtle = globalThis.crypto.subtle;
const KEY = "gsk_test-key-1234567890";
const NOW = 1_765_000_000_000;

/** A server key pair, and the transport key as GET /settings/llm/key-encryption gives it. */
async function server(): Promise<{
  transport: KeyEncryption;
  privateKey: CryptoKey;
}> {
  const pair = await subtle.generateKey(
    { name: "ECDH", namedCurve: "P-256" },
    true,
    ["deriveBits"],
  );
  const jwk = await subtle.exportKey("jwk", pair.publicKey);
  const transport: KeyEncryption = {
    kid: "0123456789abcdef",
    alg: "ECDH-ES+A256GCM",
    public_key_jwk: {
      kty: "EC",
      crv: "P-256",
      x: jwk.x ?? "",
      y: jwk.y ?? "",
      kid: "0123456789abcdef",
      alg: "ECDH-ES+A256GCM",
      use: "enc",
    },
  };
  return { transport, privateKey: pair.privateKey };
}

function fromBase64url(value: string): Uint8Array<ArrayBuffer> {
  const padded = value.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(padded + "=".repeat((4 - (padded.length % 4)) % 4));
  return Uint8Array.from(binary, (char) => char.charCodeAt(0));
}

/** What credential_crypto.TransportKey.decrypt does. */
async function open(
  body: Awaited<ReturnType<typeof encryptCredential>>,
  privateKey: CryptoKey,
): Promise<unknown> {
  const epk = await subtle.importKey(
    "jwk",
    { ...body.epk_jwk, ext: true },
    { name: "ECDH", namedCurve: "P-256" },
    false,
    [],
  );
  const shared = await subtle.deriveBits(
    { name: "ECDH", public: epk },
    privateKey,
    256,
  );
  const hkdf = await subtle.importKey("raw", shared, "HKDF", false, [
    "deriveKey",
  ]);
  const encoder = new TextEncoder();
  const key = await subtle.deriveKey(
    {
      name: "HKDF",
      hash: "SHA-256",
      salt: encoder.encode("juris-ai/llm-api-key-transport/content"),
      info: encoder.encode("juris-ai/llm-api-key-transport/v1/a256gcm"),
    },
    hkdf,
    { name: "AES-GCM", length: 256 },
    false,
    ["decrypt"],
  );
  const plaintext = await subtle.decrypt(
    {
      name: "AES-GCM",
      iv: fromBase64url(body.iv),
      additionalData: encoder.encode(body.kid),
    },
    key,
    fromBase64url(body.ciphertext),
  );
  return JSON.parse(new TextDecoder().decode(plaintext));
}

describe("encryptCredential", () => {
  it("seals {provider, api_key, iat} so the server's key opens it", async () => {
    const { transport, privateKey } = await server();

    const body = await encryptCredential(transport, "groq", KEY, () => NOW);

    expect(body.kid).toBe(transport.kid);
    expect(fromBase64url(body.iv)).toHaveLength(12);
    expect(await open(body, privateKey)).toEqual({
      provider: "groq",
      api_key: KEY,
      iat: Math.floor(NOW / 1000),
    });
  });

  it("never carries the key in the clear", async () => {
    const { transport } = await server();

    const body = await encryptCredential(transport, "xai", KEY, () => NOW);

    expect(JSON.stringify(body)).not.toContain(KEY);
  });

  it("uses a fresh ephemeral key and IV each time", async () => {
    const { transport } = await server();

    const first = await encryptCredential(transport, "groq", KEY, () => NOW);
    const second = await encryptCredential(transport, "groq", KEY, () => NOW);

    expect(second.epk_jwk.x).not.toBe(first.epk_jwk.x);
    expect(second.iv).not.toBe(first.iv);
    expect(second.ciphertext).not.toBe(first.ciphertext);
  });

  it("is bound to its kid: another kid doesn't open it", async () => {
    const { transport, privateKey } = await server();

    const body = await encryptCredential(transport, "groq", KEY, () => NOW);

    await expect(
      open({ ...body, kid: "fedcba9876543210" }, privateKey),
    ).rejects.toThrow();
  });
});

describe("apiKeyProblem", () => {
  it("accepts 8–256 printable characters without spaces", () => {
    expect(apiKeyProblem(KEY)).toBeNull();
    expect(apiKeyProblem("")).toBe("Enter a key.");
    expect(apiKeyProblem("short")).toMatch(/too short/);
    expect(apiKeyProblem("a".repeat(257))).toMatch(/too long/);
    expect(apiKeyProblem("has a space1")).toMatch(/no spaces/);
    expect(apiKeyProblem("ключ-ключ-ключ")).toMatch(/letters, digits/);
  });
});

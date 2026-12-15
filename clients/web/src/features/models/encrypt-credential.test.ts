import { describe, expect, it } from "vitest";

import type { CredentialKey } from "@/features/models/api";
import {
  apiKeyProblem,
  encryptCredential,
} from "@/features/models/encrypt-credential";

const { subtle } = globalThis.crypto;

async function transportPair(): Promise<{
  transport: CredentialKey;
  privateKey: CryptoKey;
}> {
  const pair = await subtle.generateKey(
    {
      name: "RSA-OAEP",
      modulusLength: 3072,
      publicExponent: new Uint8Array([1, 0, 1]),
      hash: "SHA-256",
    },
    true,
    ["encrypt", "decrypt"],
  );
  const jwk = await subtle.exportKey("jwk", pair.publicKey);
  return {
    privateKey: pair.privateKey,
    transport: {
      kid: "t1",
      alg: "RSA-OAEP-256",
      public_key_jwk: {
        kty: "RSA",
        kid: "t1",
        alg: "RSA-OAEP-256",
        use: "enc",
        key_ops: ["encrypt"],
        n: jwk.n!,
        e: jwk.e!,
      },
    },
  };
}

function fromBase64(value: string): Uint8Array<ArrayBuffer> {
  const binary = atob(value);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

describe("encryptCredential", () => {
  it("sends the key only as RSA-OAEP ciphertext the server's private key opens", async () => {
    const { transport, privateKey } = await transportPair();
    const apiKey = "gsk_test_ABCDEF123456";

    const body = await encryptCredential(
      transport,
      "groq",
      apiKey,
      3,
      () => 1_765_800_000_123,
    );

    expect(Object.keys(body).sort()).toEqual([
      "ciphertext_b64",
      "kid",
      "version",
    ]);
    expect(body.kid).toBe("t1");
    expect(body.version).toBe(3);
    expect(JSON.stringify(body)).not.toContain(apiKey);
    const plaintext = await subtle.decrypt(
      { name: "RSA-OAEP" },
      privateKey,
      fromBase64(body.ciphertext_b64),
    );
    // Exactly what the server checks: provider, key and iat in Unix seconds.
    expect(JSON.parse(new TextDecoder().decode(plaintext))).toEqual({
      provider: "groq",
      api_key: apiKey,
      iat: 1_765_800_000,
    });
  });

  it("encrypts afresh each time", async () => {
    const { transport } = await transportPair();
    const first = await encryptCredential(
      transport,
      "xai",
      "xai-key-12345678",
      0,
    );
    const second = await encryptCredential(
      transport,
      "xai",
      "xai-key-12345678",
      0,
    );
    expect(first.ciphertext_b64).not.toBe(second.ciphertext_b64);
  });
});

describe("apiKeyProblem", () => {
  it("accepts 8 to 256 printable characters", () => {
    expect(apiKeyProblem("abcd-1234")).toBeNull();
    expect(apiKeyProblem("x".repeat(256))).toBeNull();
  });

  it("refuses what the server would", () => {
    expect(apiKeyProblem("")).toBe("Enter a key.");
    expect(apiKeyProblem("short")).toMatch(/too short/);
    expect(apiKeyProblem("x".repeat(257))).toMatch(/too long/);
    expect(apiKeyProblem("has a space")).toMatch(/no spaces/);
    expect(apiKeyProblem("trailing-newline\n")).toMatch(/no spaces/);
    expect(apiKeyProblem("clé-unicode-1234")).toMatch(/letters, digits/);
  });
});

import type { KeyEncryption, ProviderName, SetProviderKey } from "./api";

/** The server's limits on a key: 8–256 printable characters, no spaces. */
export const API_KEY_MIN_CHARS = 8;
export const API_KEY_MAX_CHARS = 256;
const PRINTABLE_NO_SPACE = /^[!-~]+$/;

/** Kept in step with TRANSPORT_CONTENT_SALT / _INFO in credential_crypto.py. */
const CONTENT_SALT = "juris-ai/llm-api-key-transport/content";
const CONTENT_INFO = "juris-ai/llm-api-key-transport/v1/a256gcm";

/** Why a typed key can't be one, or null. Checked before anything is encrypted. */
export function apiKeyProblem(value: string): string | null {
  if (value.length === 0) return "Enter a key.";
  if (/\s/.test(value)) return "A key has no spaces or line breaks.";
  if (value.length < API_KEY_MIN_CHARS) return "That is too short to be a key.";
  if (value.length > API_KEY_MAX_CHARS) return "That is too long to be a key.";
  if (!PRINTABLE_NO_SPACE.test(value))
    return "A key has only letters, digits and symbols.";
  return null;
}

function base64url(bytes: ArrayBuffer | Uint8Array): string {
  let binary = "";
  for (const byte of new Uint8Array(bytes)) binary += String.fromCharCode(byte);
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

/**
 * Encrypt a provider API key to the server's transport key as
 * `{provider, api_key, iat}` (`iat` in Unix seconds: the server refuses it
 * for another provider or after 5 minutes), with ECIES on P-256
 * (ECDH-ES+A256GCM): a fresh ephemeral key pair, ECDH with the server's
 * public key, HKDF-SHA256 to an AES-256 key, AES-GCM with the kid as
 * associated data.
 *
 * The plaintext lives only in this call: the result carries the ephemeral
 * public key, the IV and the ciphertext, nothing else. Callers read the key
 * from the input, clear the input, call this, and only then hand the result
 * to a mutation, so the key never reaches component state, the query cache
 * or a request body.
 */
export async function encryptCredential(
  transport: KeyEncryption,
  provider: ProviderName,
  apiKey: string,
  now: () => number = Date.now,
  subtle: SubtleCrypto = globalThis.crypto.subtle,
): Promise<SetProviderKey> {
  const { x, y } = transport.public_key_jwk;
  const server = await subtle.importKey(
    "jwk",
    { kty: "EC", crv: "P-256", x, y, ext: true },
    { name: "ECDH", namedCurve: "P-256" },
    false,
    [],
  );
  const ephemeral = await subtle.generateKey(
    { name: "ECDH", namedCurve: "P-256" },
    true,
    ["deriveBits"],
  );
  const shared = await subtle.deriveBits(
    { name: "ECDH", public: server },
    ephemeral.privateKey,
    256,
  );
  const hkdf = await subtle.importKey("raw", shared, "HKDF", false, [
    "deriveKey",
  ]);
  const encoder = new TextEncoder();
  const contentKey = await subtle.deriveKey(
    {
      name: "HKDF",
      hash: "SHA-256",
      salt: encoder.encode(CONTENT_SALT),
      info: encoder.encode(CONTENT_INFO),
    },
    hkdf,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt"],
  );
  const iv = globalThis.crypto.getRandomValues(new Uint8Array(12));
  const payload = encoder.encode(
    JSON.stringify({
      provider,
      api_key: apiKey,
      iat: Math.floor(now() / 1000),
    }),
  );
  const ciphertext = await subtle.encrypt(
    { name: "AES-GCM", iv, additionalData: encoder.encode(transport.kid) },
    contentKey,
    payload,
  );
  payload.fill(0);
  const epk = await subtle.exportKey("jwk", ephemeral.publicKey);
  return {
    kid: transport.kid,
    epk_jwk: { kty: "EC", crv: "P-256", x: epk.x ?? "", y: epk.y ?? "" },
    iv: base64url(iv),
    ciphertext: base64url(ciphertext),
  };
}

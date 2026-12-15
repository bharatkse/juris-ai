import type {
  CredentialKey,
  KeyedProvider,
  SetProviderCredential,
} from "./api";

/** The server's limits on a key: 8–256 printable characters, no spaces. */
export const API_KEY_MIN_CHARS = 8;
export const API_KEY_MAX_CHARS = 256;
const PRINTABLE_NO_SPACE = /^[!-~]+$/;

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

function toBase64(bytes: ArrayBuffer): string {
  let binary = "";
  for (const byte of new Uint8Array(bytes)) binary += String.fromCharCode(byte);
  return btoa(binary);
}

/**
 * Encrypt a provider API key to the server's transport key (RSA-OAEP,
 * SHA-256) as `{provider, api_key, iat}`, `iat` in Unix seconds: the server
 * refuses it for another provider or after 5 minutes.
 *
 * The plaintext lives only in this call: the result carries the ciphertext
 * and the key id, nothing else. Callers read the key from the input, clear
 * the input, call this, and only then hand the result to a mutation, so the
 * key never reaches component state, the query cache or a request body.
 */
export async function encryptCredential(
  transport: CredentialKey,
  provider: KeyedProvider,
  apiKey: string,
  version: number,
  now: () => number = Date.now,
  subtle: SubtleCrypto = globalThis.crypto.subtle,
): Promise<SetProviderCredential> {
  const { n, e } = transport.public_key_jwk;
  const key = await subtle.importKey(
    "jwk",
    { kty: "RSA", n, e, alg: "RSA-OAEP-256", ext: true },
    { name: "RSA-OAEP", hash: "SHA-256" },
    false,
    ["encrypt"],
  );
  const payload = new TextEncoder().encode(
    JSON.stringify({
      provider,
      api_key: apiKey,
      iat: Math.floor(now() / 1000),
    }),
  );
  const ciphertext = await subtle.encrypt({ name: "RSA-OAEP" }, key, payload);
  payload.fill(0);
  return { kid: transport.kid, ciphertext_b64: toBase64(ciphertext), version };
}

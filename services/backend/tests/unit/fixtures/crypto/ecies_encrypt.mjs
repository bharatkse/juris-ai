// What the browser does (clients/web/src/features/models/encrypt-credential.ts),
// in Node's WebCrypto: ECIES on P-256 to the server's public JWK.
// Usage: node ecies_encrypt.mjs '<public_key_jwk json>' <kid> <provider> <api_key> <iat>
// Prints the request body: {kid, epk_jwk, iv, ciphertext}.
const [jwkJson, kid, provider, apiKey, iat] = process.argv.slice(2);
const { subtle } = globalThis.crypto;
const enc = new TextEncoder();
const b64url = (bytes) => Buffer.from(bytes).toString("base64url");

const server = await subtle.importKey(
  "jwk",
  { kty: "EC", crv: "P-256", x: JSON.parse(jwkJson).x, y: JSON.parse(jwkJson).y },
  { name: "ECDH", namedCurve: "P-256" },
  false,
  [],
);
const ephemeral = await subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, [
  "deriveBits",
]);
const shared = await subtle.deriveBits({ name: "ECDH", public: server }, ephemeral.privateKey, 256);
const hkdfKey = await subtle.importKey("raw", shared, "HKDF", false, ["deriveKey"]);
const aesKey = await subtle.deriveKey(
  {
    name: "HKDF",
    hash: "SHA-256",
    salt: enc.encode("juris-ai/llm-api-key-transport/content"),
    info: enc.encode("juris-ai/llm-api-key-transport/v1/a256gcm"),
  },
  hkdfKey,
  { name: "AES-GCM", length: 256 },
  false,
  ["encrypt"],
);
const iv = globalThis.crypto.getRandomValues(new Uint8Array(12));
const plaintext = enc.encode(JSON.stringify({ provider, api_key: apiKey, iat: Number(iat) }));
const ciphertext = await subtle.encrypt(
  { name: "AES-GCM", iv, additionalData: enc.encode(kid) },
  aesKey,
  plaintext,
);
const epk = await subtle.exportKey("jwk", ephemeral.publicKey);
console.log(
  JSON.stringify({
    kid,
    epk_jwk: { kty: "EC", crv: "P-256", x: epk.x, y: epk.y },
    iv: b64url(iv),
    ciphertext: b64url(new Uint8Array(ciphertext)),
  }),
);

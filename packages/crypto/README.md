# juris-crypto

The cryptography behind Juris-AI's audit records, used by the MCP gateway
(`services/mcp-gateway`) and the API (`services/juris-api`). It imports
neither, and does no I/O beyond reading a key file. The primitives are
`cryptography`'s AES-256-GCM and Python's HMAC-SHA256; this package only
decides what they are applied to.

| Module | What it does |
|---|---|
| `keyring.py` | the keys of one purpose, by ID, the first one active |
| `envelope.py` | one data key per record, wrapped by a key-encryption key |
| `hashing.py` | keyed hashes, to find equal values without storing them; the hash that ties an approval to its arguments |
| `chain.py` | the MAC that ties each record to the one before |
| `encoding.py` | the bytes all of them authenticate |

## Keys

A key file has one key per line, `<key id> <base64 of 32 random bytes>`. The
first is active, the others only read what they wrote. `make crypto-new-key
KEY_ID=<name>` prints a new line.

- One key per purpose. `require_distinct()` refuses a key used for two.
- No default keys. A missing, short or non-random key is refused, and errors
  name the line, never its content.

## Rotation

| Key | New records | Old records | When the old key can go |
|---|---|---|---|
| Key-encryption key | wrapped with the new key at once | `rewrap()` each data key; no ciphertext changes | nothing is wrapped with it any more |
| Hash key | hashed with the new key at once | searches cover every loaded key; hash again from the text | no hash made with it is left |
| Chain key | the next record's MAC, which covers the old key's last MAC | stay as they are | never, while its records are to be verified |

## What it doesn't do

- Records cut off at the end leave a valid, shorter chain. Compare the last
  MAC with one kept somewhere else.
- Someone with the chain key and write access to the records can build a
  valid chain.
- Deleting a wrapped key makes a record unreadable, but not in a backup that
  still has the key.

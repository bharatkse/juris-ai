"""`python -m juris_crypto <key id>`: a line for a key file, with a new random key."""

from __future__ import annotations

import sys

from juris_crypto.errors import KeyConfigurationError
from juris_crypto.keyring import new_key_line


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        print("Usage: python -m juris_crypto <key id>", file=sys.stderr)
        return 2
    try:
        print(new_key_line(arguments[0]))
    except KeyConfigurationError as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

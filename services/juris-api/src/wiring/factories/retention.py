"""
The API's two retention keys, and what is built from them: the hasher of the
compliance log and the chained record of purges.

Without them the API runs, but hashes are left out of the compliance log and
nothing is purged: a purge that can't be recorded isn't made. Each problem is
logged as an error at startup, by setting, never by value.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from juris_crypto import KeyConfigurationError, KeyRing, load_keyring, require_distinct

from adapters.observability.logger import get_logger
from application.services.compliance_hash import ComplianceHasher
from application.services.retention_log import RetentionLog
from config.settings import Settings, get_settings
from core.enums import EnvironmentEnum

logger = get_logger(__name__)

_VARIABLES_ALLOWED = (EnvironmentEnum.DEVELOPMENT, EnvironmentEnum.TESTING)


@dataclass(frozen=True, slots=True)
class RetentionKeys:
    # Hashes texts for the compliance log.
    hashes: KeyRing | None = None
    # Ties the retention records together.
    chain: KeyRing | None = None


def load_retention_keys(settings: Settings) -> RetentionKeys:
    keys = RetentionKeys(
        hashes=_ring(settings, "COMPLIANCE_HASH_KEYS", purpose="compliance hash"),
        chain=_ring(settings, "PURGE_CHAIN_KEYS", purpose="purge chain"),
    )
    if keys.hashes is not None and keys.chain is not None:
        try:
            require_distinct(keys.hashes, keys.chain)
        except KeyConfigurationError as exc:
            _report("COMPLIANCE_HASH_KEYS and PURGE_CHAIN_KEYS", str(exc))
            return RetentionKeys()
    return keys


@lru_cache(maxsize=1)
def get_retention_keys() -> RetentionKeys:
    return load_retention_keys(get_settings())


def create_compliance_hasher() -> ComplianceHasher:
    return ComplianceHasher(get_retention_keys().hashes)


def create_retention_log() -> RetentionLog | None:
    """None unless both keys are loaded: nothing is purged then."""

    keys = get_retention_keys()
    if keys.chain is None or keys.hashes is None:
        return None
    return RetentionLog(chain=keys.chain)


def _ring(settings: Settings, name: str, *, purpose: str) -> KeyRing | None:
    file = getattr(settings.compliance, f"{name}_FILE")
    secret = getattr(settings.compliance, name)
    value = secret.get_secret_value() if secret else None
    # The compose file always names a file; without one, the variable counts.
    if file is not None and not file.exists():
        file = None
    if value and settings.app.ENVIRONMENT not in _VARIABLES_ALLOWED:
        _report(name, f"a variable is for development only; use {name}_FILE")
        return None
    try:
        ring = load_keyring(purpose=purpose, file=file, value=value)
    except KeyConfigurationError as exc:
        _report(name, str(exc))
        return None
    if ring is None:
        _report(name, "not set, and no key file is there (make retention-keys-setup)")
    return ring


def _report(name: str, problem: str) -> None:
    logger.error(
        "%s: %s. Hashes are left out of the compliance log if its key is missing, and "
        "deleted chats are not purged.",
        name,
        problem,
        extra={"operation": "load_retention_keys", "setting": name},
    )

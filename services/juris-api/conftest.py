"""
Top-level pytest configuration.

Settings isolation runs first, at import, before pytest_plugins below import
any app code (settings are read once, and the engines are built from them).
Unless TEST_READS_DOTENV=1 (the Makefile's database suites: smoke and e2e,
which still take the DB credentials from .env), the .env file
is not read at all (SETTINGS_ENV_FILE empty), every required setting gets a
dummy test value, and no provider API key is set: a test that needs one sets
it itself. So the unit suite gives the same result with or without a
developer's .env, and with CI's secrets in the environment. The variables:
docs/testing.md.

pytest_plugins must be declared here, not in tests/unit/conftest.py --
pytest 8.4+ hard-errors on 'pytest_plugins' in a non-top-level conftest
(previously a warning under 8.3.x, which is why this wasn't caught
until dependencies were freshly resolved against the ^8.3.0 pin).
"""

from __future__ import annotations

import base64
import hashlib
import os
import shutil

# Dummy values for every setting the app requires; never a real secret.
TEST_SETTINGS_ENV = {
    "SETTINGS_ENV_FILE": "",
    "ENVIRONMENT": "testing",
    "SECRET_KEY": "test-secret-key-not-a-real-secret",
    "JWT_SECRET_KEY": "test-jwt-secret-key-not-a-real-secret",
    "DB_HOST": "localhost",
    "DB_PORT": "5432",
    "DB_NAME": "juris_ai_unit_test",
    "DB_USER": "juris_ai_test_admin",
    "DB_PASSWORD": "test-db-password",
    "APP_DB_USER": "juris_ai_test_app",
    "APP_DB_PASSWORD": "test-app-db-password",
    "REDIS_HOST": "localhost",
    "SEARXNG_BASE_URL": "http://localhost:8080",
    "LANGSMITH_TRACING": "false",
}
# Never inherited from the shell or CI: a test that needs one sets it.
TEST_UNSET_ENV = (
    "GROQ_API_KEY",
    "XAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GROQ_BASE_URL",
    "XAI_BASE_URL",
    "ANTHROPIC_BASE_URL",
    "GEMINI_BASE_URL",
    "BRAVE_API_KEY",
    "LANGSMITH_API_KEY",
)

# In every suite, whatever .env has: fixed keys, so that hashes can be compared.
# And a limit on everyone's sends that the shared test database can't reach.
os.environ.update(
    {
        "SEND_LIMIT_GLOBAL_PER_DAY": "1000000",
        "COMPLIANCE_HASH_KEYS_FILE": "",
        "PURGE_CHAIN_KEYS_FILE": "",
        **{
            name: f"test-1 {base64.b64encode(hashlib.sha256(name.encode()).digest()).decode()}"
            for name in ("COMPLIANCE_HASH_KEYS", "PURGE_CHAIN_KEYS")
        },
    }
)

if os.environ.get("TEST_READS_DOTENV") != "1":
    os.environ.update(TEST_SETTINGS_ENV)
    for _name in TEST_UNSET_ENV:
        os.environ.pop(_name, None)

from config.settings import get_settings  # noqa: E402
from tests.unit.fixtures.temp_database import make_temp_database  # noqa: E402

# A settings object built before the env above must not keep its values.
get_settings.cache_clear()

# Each pytest process gets its own SQLite database for the unit tests, in a
# temp directory removed at the end of the run, instead of one shared
# ./pytests.db: two runs at once (the Stop hook's and a manual one, or two
# checkouts) used to create and drop each other's tables. Set before
# pytest_plugins load, since the fixture modules import application code
# that reads settings (TEST_DATABASE_URL, config/database.py). setdefault so
# an explicit TEST_DATABASE_URL still wins.
if "TEST_DATABASE_URL" not in os.environ:
    os.environ["TEST_DATABASE_URL"], _TEST_DATABASE_DIR = make_temp_database()
else:
    _TEST_DATABASE_DIR = None


def pytest_unconfigure() -> None:
    if _TEST_DATABASE_DIR is not None:
        shutil.rmtree(_TEST_DATABASE_DIR, ignore_errors=True)


pytest_plugins = [
    "tests.unit.fixtures.environment",
    "tests.unit.fixtures.faker",
    "tests.unit.fixtures.adapters.database",
    "tests.unit.fixtures.adapters.repositories",
    "tests.unit.fixtures.adapters.clients.storage",
    "tests.unit.fixtures.adapters.clients.llm",
    "tests.unit.fixtures.adapters.security",
    "tests.unit.fixtures.factories.config",
    "tests.unit.fixtures.factories.conversation",
    "tests.unit.fixtures.api.client",
    "tests.unit.fixtures.application.services",
    "tests.unit.fixtures.application.authorization",
    "tests.unit.fixtures.agentic.orchestrator",
    "tests.unit.fixtures.agentic.planning",
    "tests.unit.fixtures.agentic.execution",
    "tests.unit.fixtures.agentic.agents",
]

"""Tests for the Settings class.

Config is code. It has branches, invariants and failure modes, so it gets
tests like anything else. These are true UNIT tests: no app, no HTTP, no
network — just a class and its rules.
"""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def make_settings(**overrides: object) -> Settings:
    """Build a Settings instance in TOTAL ISOLATION.

    `_env_file=None` tells pydantic-settings to skip the .env file entirely.

    Why this matters — a real bug we hit:
      test_docs_are_hidden_in_production() constructed
      Settings(ENVIRONMENT="production", DEBUG=False) and passed for weeks.
      Then DB_ECHO=true was added to a developer's .env, the new
      _forbid_sql_echo_in_production validator picked it up, and the test
      failed — with no change to the code under test.

    A unit test must exercise ONLY the values it declares. Anything it does
    not name should be the class default, never ambient machine state.

    conftest.py already pins OS env vars for the session; this belt-and-braces
    approach means these tests hold even if that fixture is ever removed.
    """
    return Settings(_env_file=None, **overrides)


# --- Cross-field invariants -------------------------------------------------


def test_debug_is_forbidden_in_production() -> None:
    """The dangerous combination must be impossible to boot."""
    with pytest.raises(ValidationError, match="DEBUG must be false"):
        make_settings(ENVIRONMENT="production", DEBUG=True)


def test_sql_echo_is_forbidden_in_production() -> None:
    """DB_ECHO logs query parameters, which contain user data."""
    with pytest.raises(ValidationError, match="DB_ECHO must be false"):
        make_settings(ENVIRONMENT="production", DB_ECHO=True)


def test_debug_is_allowed_outside_production() -> None:
    """The rule must not be over-broad — local debugging still works."""
    assert make_settings(ENVIRONMENT="local", DEBUG=True).DEBUG is True


def test_sql_echo_is_allowed_outside_production() -> None:
    assert make_settings(ENVIRONMENT="local", DB_ECHO=True).DB_ECHO is True


# --- Field-level validation -------------------------------------------------


def test_unknown_environment_is_rejected() -> None:
    """Literal[...] catches typos like 'prod' instead of 'production'."""
    with pytest.raises(ValidationError):
        make_settings(ENVIRONMENT="prod")


def test_non_boolean_debug_is_rejected() -> None:
    """'maybe' is not a bool. Fail at construction, not at runtime."""
    with pytest.raises(ValidationError):
        make_settings(DEBUG="maybe")


# --- Derived properties -----------------------------------------------------


def test_docs_are_hidden_in_production() -> None:
    """docs_url is None in prod, which disables the /docs UI in FastAPI."""
    assert make_settings(ENVIRONMENT="production").docs_url is None


def test_docs_are_visible_outside_production() -> None:
    assert make_settings(ENVIRONMENT="staging").docs_url == "/docs"


# --- DSN construction -------------------------------------------------------


def test_database_uri_percent_encodes_the_password() -> None:
    """A password containing URL-structural characters must be escaped.

    Without quote_plus the '@' below would be parsed as the user/host
    separator, producing a baffling "unknown host" error at connect time.
    Real passwords from a password manager contain exactly these characters.
    """
    uri = make_settings(POSTGRES_PASSWORD="p@ss/word:1").sqlalchemy_database_uri

    assert "p%40ss%2Fword%3A1" in uri
    assert "p@ss/word:1" not in uri


def test_explicit_database_url_overrides_the_parts() -> None:
    """Managed platforms hand you one string; it must win."""
    url = "postgresql+asyncpg://u:p@managed-host:5432/prod"

    assert make_settings(DATABASE_URL=url).sqlalchemy_database_uri == url


def test_safe_database_uri_masks_the_password() -> None:
    """This is the variant that is allowed near a log statement."""
    settings = make_settings(POSTGRES_PASSWORD="super-secret-value")

    assert "super-secret-value" not in settings.safe_database_uri
    assert "***" in settings.safe_database_uri


def test_password_is_not_exposed_by_repr() -> None:
    """SecretStr must hide the value from print(), repr() and tracebacks.

    This is the guard rail against a credential reaching Sentry or a log
    aggregator via an innocent-looking debug statement.
    """
    settings = make_settings(POSTGRES_PASSWORD="super-secret-value")

    assert "super-secret-value" not in repr(settings)
    assert "super-secret-value" not in str(settings.POSTGRES_PASSWORD)
    # The real value is still reachable — but only deliberately.
    assert settings.POSTGRES_PASSWORD.get_secret_value() == "super-secret-value"

"""Tests for the Settings class.

Config is code. It has branches, invariants and failure modes, so it gets
tests like anything else. These are true UNIT tests: no app, no HTTP, no
network — just a class and its rules.
"""

import pytest
from pydantic import ValidationError

from app.core.config import Settings

# NOTE: values passed directly to Settings(...) have the HIGHEST precedence
# in pydantic-settings — above OS env vars, above the .env file. That is
# what makes these tests independent of whatever is in your local .env.


def test_debug_is_forbidden_in_production() -> None:
    """The dangerous combination must be impossible to boot."""
    with pytest.raises(ValidationError, match="DEBUG must be false"):
        Settings(ENVIRONMENT="production", DEBUG=True)


def test_debug_is_allowed_outside_production() -> None:
    """The rule must not be over-broad — local debugging still works."""
    assert Settings(ENVIRONMENT="local", DEBUG=True).DEBUG is True


def test_unknown_environment_is_rejected() -> None:
    """Literal[...] catches typos like 'prod' instead of 'production'."""
    with pytest.raises(ValidationError):
        Settings(ENVIRONMENT="prod")


def test_non_boolean_debug_is_rejected() -> None:
    """'maybe' is not a bool. Fail at construction, not at runtime."""
    with pytest.raises(ValidationError):
        Settings(DEBUG="maybe")


def test_docs_are_hidden_in_production() -> None:
    """docs_url is None in prod, which disables the /docs UI in FastAPI."""
    assert Settings(ENVIRONMENT="production", DEBUG=False).docs_url is None


def test_docs_are_visible_outside_production() -> None:
    assert Settings(ENVIRONMENT="staging").docs_url == "/docs"

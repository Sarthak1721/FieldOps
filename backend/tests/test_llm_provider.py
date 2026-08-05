"""Tests for provider selection — no keys, no network.

THIS FILE EXISTS BECAUSE ADDING A SECOND PROVIDER SHOULD NOT BE ABLE TO BREAK
THE FIRST, or the "no provider" path that keeps the rest of the app running.
"""

import pytest

from app.core.config import Settings
from app.services.llm import LLMUnavailableError, build_llm_client


def make_settings(**overrides: object) -> Settings:
    return Settings(
        _env_file=None, **{"JWT_SECRET_KEY": "unit-test-secret", **overrides}
    )


def test_no_provider_is_the_default() -> None:
    """The app must run with no LLM at all. That is a supported state, not a
    misconfiguration."""
    assert make_settings().LLM_PROVIDER == "none"
    assert make_settings().llm_enabled is False


def test_a_provider_without_a_key_is_not_enabled() -> None:
    """Half-configured is not configured.

    Returning 503 beats building a client that fails on its first real
    request — the error arrives at startup-shaped time rather than in front
    of a user.
    """
    assert make_settings(LLM_PROVIDER="anthropic").llm_enabled is False
    assert make_settings(LLM_PROVIDER="gemini").llm_enabled is False


def test_a_key_without_a_provider_is_not_enabled() -> None:
    """The other half of the same rule. Leaving a key in .env while switching
    LLM_PROVIDER to none must genuinely disable the feature."""
    assert make_settings(GEMINI_API_KEY="x").llm_enabled is False
    assert make_settings(ANTHROPIC_API_KEY="x").llm_enabled is False


def test_each_provider_enables_with_its_own_key() -> None:
    assert make_settings(LLM_PROVIDER="gemini", GEMINI_API_KEY="x").llm_enabled
    assert make_settings(
        LLM_PROVIDER="anthropic", ANTHROPIC_API_KEY="x"
    ).llm_enabled


def test_the_wrong_key_does_not_enable_a_provider() -> None:
    """An Anthropic key does not make Gemini work. Obvious, and exactly the
    kind of thing that breaks silently when config grows."""
    assert make_settings(
        LLM_PROVIDER="gemini", ANTHROPIC_API_KEY="x"
    ).llm_enabled is False


def test_an_unknown_provider_is_rejected_at_startup() -> None:
    """Literal[...] means a typo fails with a clear message at construction,
    not with a confusing one on the first question."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        make_settings(LLM_PROVIDER="gemeni")


def test_llm_model_follows_the_selected_provider() -> None:
    """One property, so no caller has to branch on provider to log or report
    which model answered."""
    assert (
        make_settings(LLM_PROVIDER="gemini", GEMINI_MODEL="gemini-2.5-flash").llm_model
        == "gemini-2.5-flash"
    )
    assert (
        make_settings(
            LLM_PROVIDER="anthropic", ANTHROPIC_MODEL="claude-sonnet-5"
        ).llm_model
        == "claude-sonnet-5"
    )


def test_building_a_client_with_no_provider_raises() -> None:
    """Raises rather than returning a do-nothing client.

    A null-object LLM would return empty answers that are INDISTINGUISHABLE
    from the real refusal path — the worst possible failure for this feature,
    because it would look like the system working correctly.
    """
    with pytest.raises(LLMUnavailableError, match="No LLM provider"):
        build_llm_client(make_settings())


def test_building_a_client_without_a_key_raises() -> None:
    with pytest.raises(LLMUnavailableError, match="GEMINI_API_KEY"):
        build_llm_client(make_settings(LLM_PROVIDER="gemini"))

    with pytest.raises(LLMUnavailableError, match="ANTHROPIC_API_KEY"):
        build_llm_client(make_settings(LLM_PROVIDER="anthropic"))

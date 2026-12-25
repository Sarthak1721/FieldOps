"""What the provider adapters actually send, and what happens when it fails.

test_llm_provider.py covers CHOOSING a provider. Nothing covered CALLING one,
and that gap hid two bugs at once: a temperature the default Claude model
rejects on every request, and a timeout setting that never reached Gemini.

Neither is visible through a fake client, because both live in what the SDK is
told to do. So these run the REAL SDKs against a local HTTP server. No keys,
no internet.
"""

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.core.config import Settings
from app.services.llm import LLMUnavailableError, build_llm_client

PROVIDERS = ["anthropic", "gemini"]

ANTHROPIC_REPLY = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "test-model",
    "content": [{"type": "text", "text": "The limit is 85C [1]."}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {"input_tokens": 10, "output_tokens": 5},
}
GEMINI_REPLY = {
    "candidates": [
        {
            "content": {"role": "model", "parts": [{"text": "The limit is 85C [1]."}]},
            "finishReason": "STOP",
        }
    ],
    "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
}


class LocalProvider:
    """Stands in for both providers. Tests set `status` and `delay`."""

    def __init__(self) -> None:
        self.bodies: list[dict] = []
        self.status = 200
        self.delay = 0.0
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - name set by the base class
                length = int(self.headers.get("content-length", 0))
                provider.bodies.append(json.loads(self.rfile.read(length)))
                time.sleep(provider.delay)

                is_gemini = "generateContent" in self.path
                reply = GEMINI_REPLY if is_gemini else ANTHROPIC_REPLY
                if provider.status != 200:
                    reply = {"error": {"message": "nope", "status": "FAILED"}}
                payload = json.dumps(reply).encode()
                try:
                    self.send_response(provider.status)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except OSError:
                    pass  # the client gave up first, which is what we test

            def log_message(self, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> Iterator[LocalProvider]:
    server = LocalProvider()
    # Both SDKs read their base URL from the environment, so the clients are
    # built exactly as they are in production.
    monkeypatch.setenv("ANTHROPIC_BASE_URL", server.url)
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", server.url)
    yield server
    server.stop()


def make_settings(name: str, **overrides: object) -> Settings:
    return Settings(
        _env_file=None,
        **{
            "JWT_SECRET_KEY": "unit-test-secret",
            "LLM_PROVIDER": name,
            "ANTHROPIC_API_KEY": "x",
            "GEMINI_API_KEY": "x",
            **overrides,
        },
    )


async def ask(settings: Settings):
    return await build_llm_client(settings).complete(
        system="Rules.",
        user="Why is it hot?",
        max_tokens=settings.LLM_MAX_TOKENS,
        temperature=settings.LLM_TEMPERATURE,
    )


def sampling_options(name: str, body: dict) -> dict:
    """Anthropic puts these at the top level, Gemini nests them."""
    return body if name == "anthropic" else body["generationConfig"]


@pytest.mark.parametrize("name", PROVIDERS)
async def test_a_reply_is_normalised(name: str, provider: LocalProvider) -> None:
    """The baseline. If this fails, nothing below means anything."""
    response = await ask(make_settings(name))

    assert response.text == "The limit is 85C [1]."
    assert (response.input_tokens, response.output_tokens) == (10, 5)
    assert response.was_truncated is False


@pytest.mark.parametrize("name", PROVIDERS)
async def test_no_temperature_is_sent_by_default(
    name: str, provider: LocalProvider
) -> None:
    """THE BUG: `temperature: 0.0` on every request. Claude Sonnet 5 answers
    that with a 400, so /ask returned 503 for every question ever asked."""
    await ask(make_settings(name))

    assert "temperature" not in sampling_options(name, provider.bodies[0])


@pytest.mark.parametrize("name", PROVIDERS)
async def test_a_configured_temperature_is_still_sent(
    name: str, provider: LocalProvider
) -> None:
    """Older models accept one, and a setting that silently does nothing is
    how the Gemini timeout bug stayed hidden."""
    await ask(make_settings(name, LLM_TEMPERATURE=0.2))

    assert sampling_options(name, provider.bodies[0])["temperature"] == 0.2


# --- Failures must be 503s, and must be bounded -----------------------------


@pytest.mark.slow
@pytest.mark.parametrize("name", PROVIDERS)
async def test_a_hung_provider_gives_up(name: str, provider: LocalProvider) -> None:
    """THE BUG: LLM_TIMEOUT_SECONDS was never passed to the Gemini client, so
    a stalled call held the request and its database connection forever."""
    provider.delay = 20.0

    started = time.monotonic()
    with pytest.raises(LLMUnavailableError):
        await ask(make_settings(name, LLM_TIMEOUT_SECONDS=0.2))

    # Three short attempts plus backoff. Generous, because the claim is
    # "bounded", not "fast".
    assert time.monotonic() - started < 15


@pytest.mark.slow
@pytest.mark.parametrize("name", PROVIDERS)
async def test_an_unreachable_provider_is_unavailable(
    name: str, provider: LocalProvider
) -> None:
    """THE BUG: Gemini's SDK raises a raw httpx error when it cannot connect,
    which skipped the handler and surfaced as a 500."""
    provider.stop()

    with pytest.raises(LLMUnavailableError):
        await ask(make_settings(name))


@pytest.mark.slow
@pytest.mark.parametrize("name", PROVIDERS)
async def test_retries_are_capped_at_three_attempts(
    name: str, provider: LocalProvider
) -> None:
    """Both providers behave the same, so switching one for the other does not
    quietly change how an outage plays out."""
    provider.status = 503

    with pytest.raises(LLMUnavailableError):
        await ask(make_settings(name))

    assert len(provider.bodies) == 3

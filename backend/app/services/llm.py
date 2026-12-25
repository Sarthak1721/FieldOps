"""The LLM client — a thin, replaceable boundary around Anthropic's API.

WHY A PROTOCOL AND NOT A DIRECT SDK CALL

Two reasons, and the second matters more than it looks:

  1. TESTS. Every test that exercises the answer pipeline would otherwise
     need a live API key, cost money, and return different text each run.
     A Protocol lets a fake satisfy the same contract.
  2. REPLACEABILITY. Providers change. Prices change. A model gets
     deprecated. Confining the SDK to one small module means swapping it is
     a new class, not an archaeology expedition.

This is the same instinct as the repository layer: isolate the thing you do
not control behind an interface you do.
"""

import logging
from dataclasses import dataclass
from typing import Protocol

from app.core.config import Settings
from app.core.exceptions import ServiceUnavailableError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LLMResponse:
    """What a completion returns, plus what it cost.

    TOKEN COUNTS ARE NOT DECORATION. They are how you attribute spend,
    detect a prompt that has quietly grown, and alert before a bill does.
    An LLM feature with no usage logging is a feature you cannot reason
    about financially.
    """

    text: str
    input_tokens: int
    output_tokens: int
    stop_reason: str | None = None

    @property
    def was_truncated(self) -> bool:
        """Did the model stop because it hit max_tokens?

        Worth surfacing: a truncated answer is often still plausible-looking,
        so it can be mistaken for a complete one. Silently returning half an
        instruction to a technician is a real hazard.
        """
        return self.stop_reason == "max_tokens"


class LLMUnavailableError(ServiceUnavailableError):
    """The provider could not be reached, or no key is configured.

    SUBCLASSES ServiceUnavailableError, and that inheritance is the whole
    fix for a real bug.

    Previously this derived from Exception, and only ONE call site converted
    it: the dependency that CONSTRUCTS the client. So a missing key produced
    a clean 503, but a provider outage, a quota exhaustion, a timeout or a
    retired model name — every runtime failure — was raised AFTER the
    dependency had already resolved, reached the catch-all handler, and came
    back as 500.

    The message said "The answer service is temporarily unavailable" while
    the status code said "we are broken". Precisely backwards for the cases
    where retrying WOULD work, and 500 is what pages an engineer at 3am.

    Deriving from the domain exception means the registered 503 handler
    catches it wherever it is raised. The layering still holds: services may
    depend on the core domain vocabulary; it is the reverse that would be
    wrong.
    """


class LLMClient(Protocol):
    """The contract every provider — and every fake — satisfies.

    A Protocol rather than an abstract base class: structural typing means a
    test double does not have to inherit from anything, only to have the
    right method. Less ceremony, same static checking.
    """

    async def complete(
        self,
        *,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float | None,
    ) -> LLMResponse: ...


class AnthropicClient:
    """Anthropic implementation of LLMClient."""

    def __init__(self, settings: Settings) -> None:
        if settings.ANTHROPIC_API_KEY is None:
            raise LLMUnavailableError("ANTHROPIC_API_KEY is not configured.")

        # Imported here, not at module scope, so the application still starts
        # and every non-LLM test still runs when the SDK is absent.
        from anthropic import AsyncAnthropic

        self._settings = settings
        self._client = AsyncAnthropic(
            api_key=settings.ANTHROPIC_API_KEY.get_secret_value(),
            # A timeout is not optional. Without one a hung provider holds
            # this request — and the database connection it borrowed from the
            # pool — until something else gives up first.
            timeout=settings.LLM_TIMEOUT_SECONDS,
            # The SDK retries transient failures (429, 5xx) with exponential
            # backoff. Two is a reasonable ceiling: more turns a slow incident
            # into a slower one, and every retry costs a full timeout.
            max_retries=2,
        )

    async def complete(
        self,
        *,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float | None,
    ) -> LLMResponse:
        """Send one non-streaming completion.

        NOTE THE SYSTEM/USER SPLIT, which is a security boundary and not a
        formatting convention. Instructions go in `system`. Retrieved
        document text and the user's question go in `user`. Concatenating
        them into one blob is how prompt injection gets a foothold — see
        build_prompt in services/rag.py.
        """
        from anthropic import APIError

        # Left out entirely when unset, not sent as null. Current models
        # answer a custom temperature with a 400 — see LLM_TEMPERATURE.
        sampling = {} if temperature is None else {"temperature": temperature}

        try:
            message = await self._client.messages.create(
                model=self._settings.ANTHROPIC_MODEL,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                **sampling,
            )
        except APIError as exc:
            # Log the detail, raise something the API layer can turn into a
            # 503 without leaking a provider error — which can contain
            # request ids, account hints and quota details.
            logger.exception("Anthropic request failed")
            raise LLMUnavailableError(
                "The answer service is temporarily unavailable."
            ) from exc

        text = "".join(
            block.text for block in message.content if block.type == "text"
        )

        logger.info(
            "LLM call: model=%s in=%s out=%s stop=%s",
            self._settings.ANTHROPIC_MODEL,
            message.usage.input_tokens,
            message.usage.output_tokens,
            message.stop_reason,
        )

        return LLMResponse(
            text=text,
            input_tokens=message.usage.input_tokens,
            output_tokens=message.usage.output_tokens,
            stop_reason=message.stop_reason,
        )


class GeminiClient:
    """Google Gemini (AI Studio) implementation of LLMClient.

    THIS CLASS IS THE PAYOFF FOR THE PROTOCOL.

    Adding a second provider touched exactly this file plus configuration.
    Not rag.py, not the route, not a single test of the RAG logic — because
    none of them ever knew which provider existed. That is what "isolate what
    you do not control behind an interface you do" buys, stated in Phase 6B
    and now demonstrated rather than asserted.

    Note the SHAPES DIFFER and the adapter absorbs it:

        Anthropic   system=...            usage.input_tokens
        Gemini      config.system_instruction   usage_metadata.prompt_token_count

    Both become the same LLMResponse. Everything upstream is unaffected — which
    is precisely the job of an adapter.
    """

    def __init__(self, settings: Settings) -> None:
        if settings.GEMINI_API_KEY is None:
            raise LLMUnavailableError("GEMINI_API_KEY is not configured.")

        from google import genai
        from google.genai import types

        self._settings = settings
        self._genai = genai
        self._client = genai.Client(
            api_key=settings.GEMINI_API_KEY.get_secret_value(),
            # BOTH OF THESE ARE OFF BY DEFAULT IN THIS SDK, unlike Anthropic's.
            # Without them LLM_TIMEOUT_SECONDS silently did nothing here: a
            # hung provider held the request, and its database connection, for
            # as long as it liked.
            http_options=types.HttpOptions(
                # MILLISECONDS, where Anthropic takes seconds.
                timeout=int(settings.LLM_TIMEOUT_SECONDS * 1000),
                # Three attempts in total, the same as max_retries=2 above.
                # Covers 408, 429, 5xx, timeouts and refused connections.
                retry_options=types.HttpRetryOptions(attempts=3, max_delay=8.0),
            ),
        )

    async def complete(
        self,
        *,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float | None,
    ) -> LLMResponse:
        """Send one non-streaming completion.

        `system_instruction` is Gemini's equivalent of Anthropic's `system`
        parameter, and using it rather than prepending the rules to the user
        text preserves the SECURITY BOUNDARY: instructions stay in a channel
        the retrieved document text cannot reach.

        That separation is the whole reason a provider swap is safe here. Had
        we concatenated everything into one string — as the simplest possible
        implementation would — Gemini would have needed its own injection
        story, and the two providers would behave differently under attack.
        """
        import httpx
        from google.genai import types
        from google.genai.errors import APIError

        try:
            response = await self._client.aio.models.generate_content(
                model=self._settings.GEMINI_MODEL,
                contents=user,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    max_output_tokens=max_tokens,
                    # The SDK drops None, so unset means not sent.
                    temperature=temperature,
                ),
            )
        # TWO FAMILIES, because this SDK's APIError only covers a response with
        # an error status. Never reaching Google at all — DNS, a refused
        # connection, a timeout — surfaces as a raw httpx error, which used to
        # skip this handler and come back as a 500.
        except (APIError, httpx.HTTPError) as exc:
            logger.exception("Gemini request failed")
            raise LLMUnavailableError(
                "The answer service is temporarily unavailable."
            ) from exc

        # `.text` can be None when the model returns no candidate — a safety
        # filter, or a response truncated before any text was emitted. Falling
        # back to "" keeps the contract (always a string) rather than pushing
        # a None into the citation parser three layers up.
        text = response.text or ""

        usage = response.usage_metadata
        input_tokens = getattr(usage, "prompt_token_count", 0) or 0
        output_tokens = getattr(usage, "candidates_token_count", 0) or 0

        # Gemini reports MAX_TOKENS where Anthropic reports max_tokens.
        # Normalising here means `was_truncated` works identically for both,
        # and no caller has to know which provider answered.
        finish = None
        if response.candidates:
            raw = getattr(response.candidates[0], "finish_reason", None)
            finish = str(getattr(raw, "name", raw) or "").lower() or None

        logger.info(
            "LLM call: model=%s in=%s out=%s stop=%s",
            self._settings.GEMINI_MODEL,
            input_tokens,
            output_tokens,
            finish,
        )

        return LLMResponse(
            text=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            stop_reason=finish,
        )


def build_llm_client(settings: Settings) -> LLMClient:
    """Construct the configured provider.

    A FACTORY, not a conditional scattered across the codebase. One place
    knows which providers exist; everywhere else sees only LLMClient.

    The `none` branch raises rather than returning a null object, because a
    silently-doing-nothing LLM would produce empty answers that look like
    refusals — indistinguishable from the real refusal path, and therefore
    the worst possible failure mode for this particular feature.
    """
    if settings.LLM_PROVIDER == "anthropic":
        return AnthropicClient(settings)
    if settings.LLM_PROVIDER == "gemini":
        return GeminiClient(settings)
    raise LLMUnavailableError(
        "No LLM provider is configured. Set LLM_PROVIDER to 'anthropic' or "
        "'gemini' and supply the matching API key."
    )

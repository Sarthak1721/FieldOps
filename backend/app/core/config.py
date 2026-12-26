"""Application configuration.

Single source of truth for every value that changes between environments
(local laptop, CI, staging, production). Nothing in this project may read
os.environ directly — everything goes through the Settings object below.
"""

from functools import lru_cache
from typing import Literal
from urllib.parse import quote_plus

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: The well-known development placeholder. Deliberately a module constant so
#: the validator below and the tests can both refer to the same literal —
#: duplicating it as a string in two places is how such a check quietly stops
#: matching after someone edits one of them.
DEFAULT_JWT_SECRET = "dev-only-insecure-change-me"


class Settings(BaseSettings):
    """Typed, validated view of our environment variables.

    BaseSettings comes from pydantic-settings. On instantiation it:
      1. reads the `.env` file,
      2. overlays any real OS environment variables (they win),
      3. coerces every value to the annotated Python type,
      4. runs our custom validators,
      5. raises ValidationError immediately if anything is wrong.

    Steps 4-5 are the whole point: the app refuses to start with bad config
    instead of exploding at 3am on the one code path that reads it.
    """

    model_config = SettingsConfigDict(
        env_file=".env",          # where to look for local overrides
        env_file_encoding="utf-8",
        case_sensitive=False,     # DEBUG / debug / Debug all match
        extra="ignore",           # unknown vars in .env don't crash us
    )

    # === Identity ===========================================================
    PROJECT_NAME: str = "FieldOps AI"
    APP_VERSION: str = "0.1.0"
    API_V1_PREFIX: str = "/api/v1"

    # === Runtime behaviour ==================================================
    # Literal[...] means pydantic rejects any value outside this set.
    # A typo like ENVIRONMENT=prod fails at boot, not in production.
    ENVIRONMENT: Literal["local", "test", "staging", "production"] = "local"
    DEBUG: bool = False
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # === Database ===========================================================
    POSTGRES_USER: str = "fieldops"
    # SecretStr wraps the value so that printing it, logging it, or dumping
    # the Settings object shows "**********" instead of the password.
    # You get the real value only via .get_secret_value() — an explicit,
    # greppable act. This is how you stop credentials leaking into logs,
    # tracebacks and error-reporting tools like Sentry.
    POSTGRES_PASSWORD: SecretStr = SecretStr("fieldops_dev_password")
    # 127.0.0.1, deliberately NOT "localhost".
    #
    # On Windows, "localhost" resolves to BOTH ::1 and 127.0.0.1, and the
    # driver tries them in sequence. Worse, Windows takes ~2s to refuse a
    # connection to a closed loopback port (Linux refuses in microseconds),
    # so a down database costs ~4s to detect instead of ~0s. That eats most
    # of the health-check timeout budget for no reason.
    #
    # Pinning the literal address removes the resolution step and halves the
    # failure latency. Measured on this project: 4.19s -> ~2.0s.
    POSTGRES_HOST: str = "127.0.0.1"
    POSTGRES_PORT: int = 5433
    POSTGRES_DB: str = "fieldops"

    # Managed platforms hand you one connection string instead of parts.
    # When present it overrides the five fields above.
    DATABASE_URL: str | None = None

    # === Connection pool ====================================================
    DB_ECHO: bool = False
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_TIMEOUT: int = 30
    DB_POOL_RECYCLE: int = 1800

    # Hard ceiling on the readiness probe's database check. Must be well
    # under whatever timeout your load balancer or Kubernetes readinessProbe
    # uses, otherwise a hanging database makes the PROBE hang, and the
    # orchestrator can no longer tell "slow" from "dead".
    DB_HEALTHCHECK_TIMEOUT_SECONDS: float = 5.0

    # === Security ===========================================================
    # The key that signs every JWT. If this leaks, an attacker can mint a
    # token for ANY user with ANY role — it is the single most sensitive value
    # in the application. SecretStr keeps it out of logs and tracebacks.
    #
    # The default below is a well-known placeholder, deliberately obvious. A
    # validator refuses to start in staging or production while it is in use,
    # because "we forgot to set the secret" is a real and catastrophic
    # deployment mistake. Generate a real one with:
    #
    #     python -c "import secrets; print(secrets.token_urlsafe(64))"
    JWT_SECRET_KEY: SecretStr = SecretStr(DEFAULT_JWT_SECRET)

    # HS256 = HMAC with SHA-256. SYMMETRIC: the same key signs and verifies,
    # so every service that validates tokens must hold the signing key. That
    # is fine for a single application and wrong for a fleet — there you want
    # RS256, where services get a public key that can verify but not mint.
    #
    # Pinned, and never read from the token itself. Trusting the token's own
    # `alg` header is the classic JWT vulnerability: an attacker sets
    # alg="none", strips the signature, and a naive library accepts it.
    JWT_ALGORITHM: Literal["HS256", "HS384", "HS512"] = "HS256"

    # SHORT. An access token cannot be revoked before it expires, so its
    # lifetime IS your worst-case exposure window after a token is stolen.
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15

    # Long, because the refresh token is the thing that stops users having to
    # log in every 15 minutes. It is stored more carefully and used rarely.
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # bcrypt cost factor. Each +1 DOUBLES the time to hash. 12 is roughly
    # 250ms on modern hardware — slow enough to make offline brute-forcing
    # expensive, fast enough that login feels instant.
    #
    # This is the rare setting you want to be SLOW. Tests override it to 4,
    # because 250ms per user fixture makes a test suite unusable.
    BCRYPT_ROUNDS: int = 12

    # === Retrieval / embeddings =============================================
    # BAAI/bge-small-en-v1.5 via fastembed: 384 dimensions, ~67MB, ONNX
    # Runtime. Chosen over sentence-transformers, which pulls ~2GB of PyTorch
    # to produce the same 384 numbers. Small models are not a compromise for
    # retrieval — they are the norm.
    EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"

    # Goes in front of every question, and never in front of a guide. The
    # authors of this model suggest it for searching with a short text among
    # longer ones. IT BELONGS TO THE MODEL: another one needs another
    # instruction, or none at all.
    EMBEDDING_QUERY_PREFIX: str = (
        "Represent this sentence for searching relevant passages: "
    )

    # MUST match the model. The database column is vector(384) and Postgres
    # rejects a mismatched insert, so getting this wrong fails loudly at
    # write time rather than silently degrading search quality.
    #
    # Changing the model means changing this number AND re-embedding every
    # chunk in a migration. Vectors from different models are not comparable
    # — the numbers are in different spaces, and cosine distance between them
    # is meaningless rather than merely inaccurate.
    EMBEDDING_DIMENSIONS: int = 384

    # Longest chunk in CHARACTERS, not tokens. Roughly 4 chars per token,
    # so ~1000 chars is ~250 tokens — comfortably inside the model's window
    # and small enough that a retrieved chunk is mostly signal. A Markdown
    # guide is cut at its headings, so most of its chunks are far shorter.
    CHUNK_SIZE: int = 1000

    # Overlap between consecutive chunks of a PDF. Without it, a sentence split
    # across a boundary is unfindable: neither half contains the whole idea, so
    # neither embeds close to a question about it. 15-20% is the usual range.
    # Markdown needs none: it is cut where the writer ended a thought.
    CHUNK_OVERLAP: int = 150

    # Hard ceiling on uploads, in bytes. An unbounded file upload is a
    # trivial denial of service: the request is cheap to send and expensive
    # to receive, parse and embed.
    MAX_UPLOAD_BYTES: int = 20 * 1024 * 1024   # 20 MB

    # Where uploaded guides are stored. Local disk here; object storage (S3)
    # in Phase 8, because container filesystems are ephemeral and several
    # replicas cannot share one.
    UPLOAD_DIR: str = "storage/guides"

    # === CORS ===============================================================
    # Which browser origins may call this API.
    #
    # THIS IS A BROWSER-ONLY CONTROL and worth being precise about, because
    # it is widely misunderstood. CORS does not protect the API — curl, a
    # script and a mobile app all ignore it entirely, which is exactly why
    # 245 backend tests passed without it. It exists to stop a page on
    # evil.com reading responses from THIS origin using a visitor's
    # credentials.
    #
    # An EXPLICIT LIST, never "*". A wildcard cannot be combined with
    # credentials, and even without them it lets any site on the internet
    # read every response this API returns.
    CORS_ORIGINS: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # === LLM ================================================================
    # WHICH PROVIDER, chosen by configuration rather than by code.
    #
    # "none" is the default and is not a placeholder: the application must run
    # with no LLM at all, and /ask degrades to 503 while everything else works
    # normally. A missing optional integration is a degraded feature, never a
    # dead process.
    #
    # A Literal, so a typo like "gemeni" fails at startup with a clear message
    # rather than at the first question with a confusing one.
    LLM_PROVIDER: Literal["none", "anthropic", "gemini"] = "none"

    # --- Anthropic ---
    ANTHROPIC_API_KEY: SecretStr | None = None
    ANTHROPIC_MODEL: str = "claude-sonnet-5"

    # --- Google Gemini (AI Studio) ---
    GEMINI_API_KEY: SecretStr | None = None

    # An ALIAS, not a pinned version, and the reasoning is worth stating
    # because it contradicts this project's usual practice.
    #
    # We pin everything else. But a pinned MODEL is not like a pinned
    # library: providers RETIRE models, and a retired name returns 404 to new
    # API keys while continuing to work for existing ones. That is exactly
    # what happened to gemini-2.5-flash, which this file used to name — the
    # default worked for anyone who had used it before and 404'd for every
    # new developer. A pinned library version never stops existing; a pinned
    # model does.
    #
    # So the default is an alias that cannot rot. For PRODUCTION, pin a
    # specific version, or answers drift under you when the alias moves. That
    # is a deliberate choice made per deployment, with a calendar reminder to
    # revisit it — not a default.
    #
    # Flash, not Pro: Google's free tier covers Flash and Flash-Lite only.
    # models.list() is NOT authoritative about usability — a retired model
    # still appears there and still 404s on use.
    GEMINI_MODEL: str = "gemini-flash-latest"

    # Hard ceiling on the OUTPUT, not the prompt. Bounds cost per request and
    # stops a pathological generation running for minutes.
    #
    # Current models think before they answer, and that hidden thinking counts
    # against this number. At 1024 a hard question could spend the whole budget
    # thinking and return a cut-off answer, or none. Unused tokens cost nothing.
    LLM_MAX_TOKENS: int = 4096

    # None = do not send a temperature at all, which is what current models
    # need. Claude Sonnet 5 answers any non-default value with a 400, and
    # Gemini's newer Flash models ignore it and are due to reject it too.
    #
    # This used to be 0.0, for repeatable answers. With the default Claude
    # model that made EVERY question fail, and the 503 blamed an outage.
    # Set a number only when pinning an older model that still accepts one.
    LLM_TEMPERATURE: float | None = None

    # Seconds. An LLM call is the slowest thing this application does, and
    # without a timeout a provider that hangs keeps whoever asked waiting
    # forever.
    LLM_TIMEOUT_SECONDS: float = 30.0

    # How many guides an answer is built from.
    #
    # Five is where more stops helping. A right guide is among the best three
    # for 63 of the 85 questions in evaluation/, among the best five for 71, and
    # among the best ten for 72.
    #
    # More guides cost little, because most are short: with the ones in
    # sample_guides/ an answer reads 4,500 characters on average, about 1,100
    # tokens, and with three guides it was 2,900. But the model has to work out
    # which of them to ignore, and every one more is a chance to get that wrong.
    RAG_CONTEXT_GUIDES: int = Field(default=5, ge=1)

    # A guide of up to this many characters goes into the prompt whole, because
    # the fix is often in the section below the one that matched. 5000 are
    # about two printed pages.
    RAG_WHOLE_GUIDE_CHARS: int = Field(default=5000, ge=0)

    # Of a longer guide, this many of the best matching chunks.
    RAG_CONTEXT_CHUNKS: int = Field(default=5, ge=1)

    # How similar a passage must be before it counts as evidence. When nothing
    # reaches this, the LLM is never called and the user gets a refusal. A
    # question that never reaches the LLM cannot be answered with a guess.
    #
    # A SERVER SETTING, NOT A REQUEST FIELD. POST /ask used to accept it from
    # the client, so anyone signed in could send 0 and switch the rule off.
    #
    # It belongs to the embedding model, so change the model and choose it
    # again. For this one, going by the questions in evaluation/: 0.6 refuses 2
    # of the 85 that the guides answer, and 17 of the 30 that they do not. The
    # other 13 reach the LLM, which then has to refuse by itself. 0.65 would
    # leave only 6 of those, but only 63 of the good questions would still find
    # a right guide, instead of 71.
    RAG_MIN_SIMILARITY: float = Field(default=0.6, ge=0.0, le=1.0)

    # How many questions one person may ask. Each is a paid LLM call, so with
    # no limit one account, or one stuck script, can run up the whole bill.
    #
    # Two windows because they stop different things: the minute limit stops a
    # loop, the day limit caps what a single account can cost you.
    ASK_LIMIT_PER_MINUTE: int = Field(default=10, ge=1)
    ASK_LIMIT_PER_DAY: int = Field(default=200, ge=1)

    @property
    def llm_enabled(self) -> bool:
        """Is a provider selected AND does it have a key?

        Both halves matter. Setting LLM_PROVIDER without a key, or a key
        without a provider, is a half-finished configuration — and returning
        503 is far better than constructing a client that fails on its first
        real request.
        """
        if self.LLM_PROVIDER == "anthropic":
            return self.ANTHROPIC_API_KEY is not None
        if self.LLM_PROVIDER == "gemini":
            return self.GEMINI_API_KEY is not None
        return False

    @property
    def llm_model(self) -> str:
        """The model name for the selected provider."""
        if self.LLM_PROVIDER == "anthropic":
            return self.ANTHROPIC_MODEL
        if self.LLM_PROVIDER == "gemini":
            return self.GEMINI_MODEL
        return "none"

    # === Derived values =====================================================
    @property
    def is_production(self) -> bool:
        """Read as `settings.is_production` — computed, never stored.

        Derived state should be computed, not duplicated in the .env file.
        Two sources of truth eventually disagree.
        """
        return self.ENVIRONMENT == "production"

    @property
    def docs_url(self) -> str | None:
        """Hide interactive API docs in production.

        /docs publishes your entire attack surface: every route, every
        field name, every validation rule. Fine internally, not on the
        public internet.
        """
        return None if self.is_production else "/docs"

    @property
    def sqlalchemy_database_uri(self) -> str:
        """The DSN (Data Source Name) SQLAlchemy connects with.

        Shape:  postgresql+asyncpg://user:password@host:port/database
                ^^^^^^^^^^ ^^^^^^^
                dialect    driver

        The dialect is the SQL flavour SQLAlchemy generates (Postgres vs
        MySQL vs SQLite). The driver is the library that actually speaks
        the wire protocol. Swapping `asyncpg` for `psycopg` changes the
        driver without changing a single query.

        quote_plus() percent-encodes the password. A password containing
        `@`, `/`, `#` or `:` would otherwise be parsed as URL structure —
        an extremely common and extremely confusing production bug.
        """
        if self.DATABASE_URL:
            return self.DATABASE_URL

        password = quote_plus(self.POSTGRES_PASSWORD.get_secret_value())
        return (
            f"postgresql+asyncpg://{self.POSTGRES_USER}:{password}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    @property
    def safe_database_uri(self) -> str:
        """The same DSN with the password masked — SAFE TO LOG.

        Never log `sqlalchemy_database_uri`. Connection strings end up in
        startup logs, crash reports and support tickets, and they contain
        a live credential. Having a deliberately safe variant means the
        correct choice is also the convenient one.
        """
        if self.DATABASE_URL:
            return "<from DATABASE_URL>"
        return (
            f"postgresql+asyncpg://{self.POSTGRES_USER}:***"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    # === Cross-field validation =============================================
    @model_validator(mode="after")
    def _forbid_debug_in_production(self) -> "Settings":
        """Refuse to start a production process with DEBUG enabled.

        mode="after" means this runs once every individual field has already
        been parsed and type-coerced, so `self.DEBUG` is a real bool and
        `self.ENVIRONMENT` is a validated literal. mode="before" would hand
        us the raw, unparsed input dict — where DEBUG is still the string
        "true" and ENVIRONMENT could be anything.

        Why here and not with an `if` inside create_app()?
          * Config invariants belong with the config, not with the caller.
          * Every entrypoint gets the check for free: the API, the Alembic
            migration runner, the CLI, the Celery worker. An `if` in
            create_app() only protects create_app().
          * It is trivially unit-testable without booting an app.
        """
        if self.is_production and self.DEBUG:
            raise ValueError(
                "DEBUG must be false when ENVIRONMENT=production. "
                "Debug mode leaks stack traces containing credentials."
            )
        return self

    @model_validator(mode="after")
    def _forbid_default_secret_outside_local(self) -> "Settings":
        """Refuse to run anywhere real with the placeholder signing key.

        A leaked or guessable JWT secret is total authentication bypass: an
        attacker mints a token claiming any user id and any role, and every
        signature check passes because it really is a valid signature.

        Checking `staging` too, not just production. Staging usually holds a
        copy of real data and is usually less carefully firewalled, which
        makes it the softer target of the two.
        """
        if self.ENVIRONMENT in ("staging", "production"):
            if self.JWT_SECRET_KEY.get_secret_value() == DEFAULT_JWT_SECRET:
                raise ValueError(
                    "JWT_SECRET_KEY is still the development placeholder. "
                    "Generate one with: "
                    'python -c "import secrets; print(secrets.token_urlsafe(64))"'
                )
        return self

    @model_validator(mode="after")
    def _require_strong_bcrypt_cost_in_production(self) -> "Settings":
        """Stop a test-speed work factor reaching production.

        Tests set BCRYPT_ROUNDS=4 so fixtures are fast. If that value ever
        escaped into a real environment, every password in the database would
        be cheap to brute-force offline — and you would not notice, because
        nothing would break.
        """
        if self.is_production and self.BCRYPT_ROUNDS < 12:
            raise ValueError(
                f"BCRYPT_ROUNDS={self.BCRYPT_ROUNDS} is too low for "
                "production. Use 12 or more."
            )
        return self

    @model_validator(mode="after")
    def _forbid_sql_echo_in_production(self) -> "Settings":
        """DB_ECHO writes every SQL statement — including parameter values.

        In production that means customer data, and eventually credentials,
        streaming into your log aggregator in plaintext. It is also a
        serious performance drag under load.
        """
        if self.is_production and self.DB_ECHO:
            raise ValueError(
                "DB_ECHO must be false when ENVIRONMENT=production. "
                "SQL echo logs query parameters, which contain user data."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return the one and only Settings instance.

    Why a function instead of a module-level `settings = Settings()`?
      * @lru_cache makes it a lazy singleton — the file is parsed once,
        on first call, not at import time. Imports stay side-effect free.
      * It is a callable, so FastAPI can use it as a dependency and tests
        can override it via `app.dependency_overrides[get_settings]`.
      * Tests can reset it with `get_settings.cache_clear()`.
    """
    return Settings()

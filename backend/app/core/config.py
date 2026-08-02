"""Application configuration.

Single source of truth for every value that changes between environments
(local laptop, CI, staging, production). Nothing in this project may read
os.environ directly — everything goes through the Settings object below.
"""

from functools import lru_cache
from typing import Literal
from urllib.parse import quote_plus

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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

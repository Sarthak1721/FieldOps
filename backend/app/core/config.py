"""Application configuration.

Single source of truth for every value that changes between environments
(local laptop, CI, staging, production). Nothing in this project may read
os.environ directly — everything goes through the Settings object below.
"""

from functools import lru_cache
from typing import Literal

from pydantic import model_validator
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

    # --- Identity -----------------------------------------------------------
    PROJECT_NAME: str = "FieldOps AI"
    APP_VERSION: str = "0.1.0"
    API_V1_PREFIX: str = "/api/v1"

    # --- Runtime behaviour --------------------------------------------------
    # Literal[...] means pydantic rejects any value outside this set.
    # A typo like ENVIRONMENT=prod fails at boot, not in production.
    ENVIRONMENT: Literal["local", "test", "staging", "production"] = "local"
    DEBUG: bool = False
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # --- Derived values -----------------------------------------------------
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

    # --- Cross-field validation ---------------------------------------------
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

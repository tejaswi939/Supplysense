"""Settings come from the environment or an env file kept outside the repository. No secret has a default."""
import os
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(os.environ.get("SUPPLYSENSE_ENV_FILE", Path.home() / ".supplysense" / "backend.env"))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_prefix="SUPPLYSENSE_", extra="ignore")

    database_url: SecretStr
    test_database_url: SecretStr | None = None
    jwt_secret: SecretStr
    environment: str = "development"
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    allow_registration: bool = True
    cookie_secure: bool = True          # browsers treat http://localhost as secure
    alert_minutes: int = 60             # look for new risks this often; 0: only on request
    osrm_url: str | None = None         # road distances for delivery routes; without it they are estimates
    cors_origins: list[str] = []        # empty: the frontend is served from the same origin

    @field_validator("jwt_secret")
    @classmethod
    def long_enough(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 32:
            raise ValueError("jwt_secret must have at least 32 characters")
        return v


settings = Settings()

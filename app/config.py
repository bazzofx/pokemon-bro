from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # Startup validation errors are printed; they must not echo a token.
        hide_input_in_errors=True,
    )

    app_env: str = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    data_dir: Path = Path("./data")
    pricecharting_api_token: SecretStr | None = None
    pricecharting_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    telegram_bot_token: SecretStr | None = None
    # Comma-separated in the environment, so pydantic must not expect JSON.
    telegram_allowed_user_ids: Annotated[frozenset[int], NoDecode] = frozenset()
    openrouter_api_key: SecretStr | None = None
    openrouter_model: str = "deepseek/deepseek-v4.1-flash-1214"
    obscura_path: str = "obscura"
    obscura_timeout_seconds: int = Field(default=30, ge=5, le=120)
    # Where /csv uploads photos. Empty means your own server, if its settings are filled in.
    photo_host: Literal["", "basepic", "server"] = ""
    basepic_api_key: SecretStr | None = None
    # All four are needed for your own server.
    photo_ssh_target: str = ""
    photo_ssh_key: str = ""
    photo_remote_folder: str = ""
    photo_base_url: str = Field(default="", pattern=r"^(https://.+)?$")
    # Sandbox only: see app/integrations/ebay.py.
    ebay_sandbox_client_id: str = ""
    ebay_sandbox_client_secret: SecretStr | None = None
    ebay_sandbox_runame: str = ""
    usd_to_gbp_rate: Decimal | None = Field(default=None, gt=0, lt=10)
    competitive_multiplier: Decimal = Field(default=Decimal("0.95"), gt=0, le=3)
    premium_multiplier: Decimal = Field(default=Decimal("1.05"), gt=0, le=3)

    @field_validator("log_level", mode="before")
    @classmethod
    def _uppercase_level(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("photo_host", mode="before")
    @classmethod
    def _lowercase_host(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("telegram_allowed_user_ids", mode="before")
    @classmethod
    def _split_user_ids(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("usd_to_gbp_rate", mode="before")
    @classmethod
    def _blank_rate_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("ebay_sandbox_client_id", "ebay_sandbox_runame")
    @classmethod
    def _trim(cls, value: str) -> str:
        return value.strip()

    @field_validator(
        "pricecharting_api_token",
        "telegram_bot_token",
        "openrouter_api_key",
        "basepic_api_key",
        "ebay_sandbox_client_secret",
    )
    @classmethod
    def _blank_token_is_none(cls, value: SecretStr | None) -> SecretStr | None:
        token = value.get_secret_value().strip() if value else ""
        return SecretStr(token) if token else None

    def secret_values(self) -> list[str]:
        """Every configured secret, so new SecretStr settings are redacted automatically."""
        values = (getattr(self, name) for name in type(self).model_fields)
        return [v.get_secret_value() for v in values if isinstance(v, SecretStr)]

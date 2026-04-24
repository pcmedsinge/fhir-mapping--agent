"""Application configuration via environment variables."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # App
    app_env: str = Field(default="local")
    log_level: str = Field(default="INFO")

    # LLM providers
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None

    # Observability
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str = "https://cloud.langfuse.com"

    # External services
    hapi_validator_url: str = "http://localhost:8081"
    terminology_url: str = "https://tx.fhir.org/r4"


settings = Settings()

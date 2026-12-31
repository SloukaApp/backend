import logging
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import ClassVar, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    PostgresDsn,
    RedisDsn,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent
ENV_FILE = BASE_DIR / ".env"

API_V1_PREFIX = "/api/v1"

ACCESS_TOKEN_TTL_MINUTES = 30
REFRESH_TOKEN_TTL_DAYS = 30
MIN_ACTIVE_DEVICES = 5
MIN_CACHE_TTL_DAYS = 30


class Environment(StrEnum):
    DEVELOPMENT = "development"
    SANDBOX = "sandbox"
    PRODUCTION = "production"


class AppConfig(BaseModel):
    env: Environment = Environment.DEVELOPMENT
    base_url: str = "http://localhost:8000"
    allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:8000"])
    trusted_proxies: list[str] = Field(default_factory=list)


class PostgresConfig(BaseModel):
    dsn: PostgresDsn
    echo: bool = False
    echo_pool: bool = False
    pool_size: int = Field(default=10, ge=1)
    max_overflow: int = Field(default=5, ge=0)
    pool_pre_ping: bool = True
    pool_timeout: int = Field(default=30, ge=1)

    @property
    def url(self) -> str:
        return self.dsn.unicode_string()


class RedisConfig(BaseModel):
    dsn: RedisDsn
    key_prefix: str = "slouka"
    max_connections: int = Field(default=10, ge=1)
    pool_wait_timeout: float = Field(default=0.1, gt=0, allow_inf_nan=False)
    socket_timeout: float = Field(default=5.0, gt=0)

    @property
    def url(self) -> str:
        return self.dsn.unicode_string()


class AuthConfig(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(hide_input_in_errors=True)

    jwt_secret: SecretStr = Field(min_length=32)
    confirmation_secret: SecretStr = Field(min_length=32)
    confirmation_ttl_seconds: int = Field(default=900, gt=0)
    confirmation_resend_cooldown_seconds: int = Field(default=60, ge=0)
    password_reset_ttl_seconds: int = Field(default=900, gt=0)
    password_reset_cooldown_seconds: int = Field(default=60, ge=0)
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = ACCESS_TOKEN_TTL_MINUTES
    refresh_token_ttl_days: int = REFRESH_TOKEN_TTL_DAYS
    max_active_devices: int = Field(default=MIN_ACTIVE_DEVICES, ge=MIN_ACTIVE_DEVICES)

    @model_validator(mode="after")
    def distinct_secrets(self) -> Self:
        if self.jwt_secret == self.confirmation_secret:
            raise ValueError("JWT and confirmation secrets must be different")
        return self

    @field_validator("jwt_algorithm")
    @classmethod
    def supported_algorithm(cls, value: str) -> str:
        if value != "HS256":
            raise ValueError("only HS256 is supported")
        return value

    @field_validator("access_token_ttl_minutes")
    @classmethod
    def access_ttl_is_not_configurable(cls, value: int) -> int:
        if value != ACCESS_TOKEN_TTL_MINUTES:
            raise ValueError(f"access token TTL is fixed at {ACCESS_TOKEN_TTL_MINUTES} minutes")
        return value

    @field_validator("refresh_token_ttl_days")
    @classmethod
    def refresh_ttl_is_not_configurable(cls, value: int) -> int:
        if value != REFRESH_TOKEN_TTL_DAYS:
            raise ValueError(f"refresh token TTL is fixed at {REFRESH_TOKEN_TTL_DAYS} days")
        return value


class SmtpConfig(BaseModel):
    host: str
    port: int = Field(default=1025, ge=1, le=65535)
    from_email: str
    user: str | None = None
    password: SecretStr | None = None
    use_tls: bool = False
    start_tls: bool = False
    timeout_seconds: float = Field(default=10.0, gt=0)
    max_retries: int = Field(default=2, ge=0, le=5)


class HttpClientConfig(BaseModel):
    timeout_seconds: float = Field(default=10.0, gt=0)
    max_retries: int = Field(default=3, ge=0)


class CacheConfig(BaseModel):
    ttl_days: int = Field(default=MIN_CACHE_TTL_DAYS, ge=MIN_CACHE_TTL_DAYS)


class VerbumConfig(BaseModel):
    url: HttpUrl = HttpUrl("https://verbum.by/api/search")
    dictionary_ids: tuple[str, ...] = ("rbs10",)
    connect_timeout_seconds: float = Field(default=5.0, gt=0)
    read_timeout_seconds: float = Field(default=10.0, gt=0)
    max_retries: int = Field(default=2, ge=0, le=3)

    @field_validator("url")
    @classmethod
    def secure_url(cls, value: HttpUrl) -> HttpUrl:
        if value.scheme != "https" or value.username or value.password:
            raise ValueError("Verbum requires HTTPS without credentials")
        return value

    @field_validator("dictionary_ids")
    @classmethod
    def supported_dictionaries(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        allowed = ("tsblm2022", "tsbm", "klyshka", "rbs10")
        if not value or len(value) != len(set(value)) or any(item not in allowed for item in value):
            raise ValueError("Choose a nonempty unique subset of supported dictionaries")
        return value


class RateLimitConfig(BaseModel):
    api_ip_window_seconds: int = Field(default=60, ge=1)
    api_ip_max_requests: int = Field(default=60, ge=1)
    search_ip_window_seconds: int = Field(default=60, ge=1)
    search_ip_max_requests: int = Field(default=60, ge=1)
    search_account_window_seconds: int = Field(default=60, ge=1)
    search_account_max_requests: int = Field(default=30, ge=1)
    login_window_seconds: int = Field(default=900, ge=1)
    login_max_attempts: int = Field(default=10, ge=1)
    login_ip_window_seconds: int = Field(default=60, ge=1)
    login_ip_max_attempts: int = Field(default=10, ge=1)
    confirmation_email_window_seconds: int = Field(default=900, ge=1)
    confirmation_email_max_attempts: int = Field(default=5, ge=1)
    confirmation_ip_window_seconds: int = Field(default=900, ge=1)
    confirmation_ip_max_attempts: int = Field(default=20, ge=1)
    password_reset_email_window_seconds: int = Field(default=900, ge=1)
    password_reset_email_max_attempts: int = Field(default=5, ge=1)
    password_reset_ip_window_seconds: int = Field(default=900, ge=1)
    password_reset_ip_max_attempts: int = Field(default=20, ge=1)


class LoggingConfig(BaseModel):
    level: str = "INFO"

    @field_validator("level")
    @classmethod
    def level_is_known(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in logging.getLevelNamesMapping():
            raise ValueError(f"unknown logging level: {value}")
        return normalized


class DictionarySmokeSettings(BaseSettings):
    """Read the operator's access token only from the invoking process environment."""

    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(
        env_prefix="SMOKE_", hide_input_in_errors=True
    )
    access_token: SecretStr = Field(min_length=1)


class DatabaseSettings(BaseSettings):
    db: PostgresConfig

    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        extra="ignore",
    )


class ProcessSettings(DatabaseSettings):
    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(hide_input_in_errors=True)

    redis: RedisConfig
    auth: AuthConfig
    logging: LoggingConfig = Field(default_factory=LoggingConfig)


class LogfireConfig(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(hide_input_in_errors=True)
    enabled: bool = False
    token: SecretStr | None = None
    sample_ratio: float = Field(default=1.0, ge=0, le=1)
    detail_sample_ratio: float = Field(default=1.0, ge=0, le=1)
    version: str = Field(default="local", min_length=1)

    @model_validator(mode="after")
    def validate_export_token(self) -> Self:
        if not self.enabled:
            return self
        token = self.token.get_secret_value() if self.token else ""
        # Logfire splits comma-separated tokens and forwards each as an HTTP header.
        if not token or "," in token or not all("!" <= char <= "~" for char in token):
            raise ValueError("Logfire export requires a single valid token")
        return self


class Settings(ProcessSettings):
    logfire: LogfireConfig = Field(default_factory=LogfireConfig)
    app: AppConfig = Field(default_factory=AppConfig)
    http: HttpClientConfig = Field(default_factory=HttpClientConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    verbum: VerbumConfig = Field(default_factory=VerbumConfig)
    rate_limit: RateLimitConfig = Field(default_factory=RateLimitConfig)


class WorkerSettings(ProcessSettings):
    smtp: SmtpConfig


@lru_cache
def get_settings() -> Settings:
    return Settings()  # pyright: ignore[reportCallIssue]


@lru_cache
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()  # pyright: ignore[reportCallIssue]

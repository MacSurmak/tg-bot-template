"""Strict Pydantic v2 configuration loader separating YAML settings from .env secrets.

Responsibility:
    Loads non-secret runtime parameters from `config.yaml` and secret credentials /
    connection DSNs strictly from environment variables, validating every field
    fail-fast before any service starts.

Invariants:
    - Secrets (`BOT_TOKEN`, `DB_DSN` / `POSTGRES_*`, `REDIS_URL`, optional
      `ENCRYPTION_KEY` and `WEBHOOK_SECRET`) MUST come exclusively from environment
      variables; never stored in `config.yaml`.
    - Single Source of Truth for DB credentials: either set `DB_DSN` (external PG 18
      or SQLite) OR set `POSTGRES_USER`/`POSTGRES_PASSWORD`/`POSTGRES_DB` (local
      compose Postgres) — never duplicate the password in two places.
    - Zero fallback defaults for required secrets (`NO-ENV-FALLBACK`).
    - Zero side effects on module import; `load_settings()` is invoked explicitly by main.
    - All settings models are frozen (`ConfigDict(frozen=True, extra="forbid")`).

Dependencies:
    pydantic, pyyaml, urllib.parse, zoneinfo, bot_core.domain.enums,
    bot_core.domain.exceptions.

Extension Point:
    Add new nested frozen Pydantic models (e.g. `LlmSettings`, `WeatherSettings`)
    to `Settings` and declare matching sections in `config.example.yaml`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Final
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

from bot_core.domain.enums import AuthMode
from bot_core.domain.exceptions import StartupValidationError

_DEFAULT_CONFIG_FILENAME: Final[str] = "config.yaml"
_DEFAULT_POSTGRES_HOST: Final[str] = "postgres"
_DEFAULT_POSTGRES_PORT: Final[str] = "5432"
_VALID_LOG_LEVELS: Final[frozenset[str]] = frozenset(
    {"TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"}
)


class _StrictModel(BaseModel):
    """Base frozen Pydantic model rejecting unknown keys."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class AppSettings(_StrictModel):
    """Application identity, default timezone, and logging configuration."""

    name: str = Field(min_length=1)
    timezone: str = Field(min_length=1)
    log_level: str
    log_file: str

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            msg = f"Invalid IANA timezone: '{value}'"
            raise ValueError(msg) from exc
        return value

    @field_validator("log_level")
    @classmethod
    def _validate_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in _VALID_LOG_LEVELS:
            msg = f"Unsupported log_level: '{value}'"
            raise ValueError(msg)
        return normalized


class TelegramSettings(_StrictModel):
    """Telegram access policy, admin list, localization, and optional Local Bot API URL."""

    admin_ids: tuple[int, ...] = Field(min_length=1)
    default_language: str = Field(min_length=2, max_length=10)
    supported_languages: tuple[str, ...] = Field(min_length=1)
    auth_mode: AuthMode
    local_api_url: str

    @field_validator("admin_ids")
    @classmethod
    def _validate_admin_ids(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        for admin_id in value:
            if admin_id <= 0:
                msg = f"Admin Telegram ID must be positive, got {admin_id}"
                raise ValueError(msg)
        return value

    @field_validator("local_api_url")
    @classmethod
    def _validate_local_api_url(cls, value: str) -> str:
        cleaned = value.strip()
        if cleaned and not cleaned.startswith(("http://", "https://")):
            msg = "telegram.local_api_url must start with 'http://' or 'https://' when set"
            raise ValueError(msg)
        return cleaned

    @model_validator(mode="after")
    def _validate_default_in_supported(self) -> TelegramSettings:
        if self.default_language not in self.supported_languages:
            msg = (
                f"default_language '{self.default_language}' must be present in "
                f"supported_languages {self.supported_languages}"
            )
            raise ValueError(msg)
        return self


class ThrottlingSettings(_StrictModel):
    """Rate-limiting thresholds for callback double-clicks and message flooding."""

    callback_lock_ms: int = Field(ge=100, le=10000)
    message_window_sec: int = Field(ge=1, le=60)
    message_ban_sec: int = Field(ge=1, le=300)
    message_warn_cooldown_sec: int = Field(ge=1, le=300)


class RedisSettings(_StrictModel):
    """TTL policies for internal Redis namespaces."""

    fsm_state_ttl_sec: int = Field(ge=60)
    fsm_data_ttl_sec: int = Field(ge=60)
    last_seen_debounce_sec: int = Field(ge=10)
    error_alert_debounce_sec: int = Field(ge=5)


class DatabaseSettings(_StrictModel):
    """SQLAlchemy async connection pool tuning parameters."""

    pool_size: int = Field(ge=1, le=100)
    max_overflow: int = Field(ge=0, le=100)
    pool_timeout_sec: int = Field(ge=1, le=120)
    pool_recycle_sec: int = Field(ge=30, le=3600)
    echo_sql: bool


class WebhookSettings(_StrictModel):
    """Optional webhook HTTP server parameters (secret token lives in .env)."""

    enabled: bool
    base_url: str
    path: str
    host: str
    port: int = Field(ge=1, le=65535)

    @model_validator(mode="after")
    def _validate_webhook_url(self) -> WebhookSettings:
        if self.enabled and not self.base_url.startswith("https://"):
            msg = "webhook.base_url must start with 'https://' when webhook.enabled is true"
            raise ValueError(msg)
        return self


class HealthSettings(_StrictModel):
    """Internal HTTP healthcheck server settings (/health/live and /health/ready)."""

    enabled: bool
    host: str
    port: int = Field(ge=1, le=65535)


class SchedulerSettings(_StrictModel):
    """APScheduler execution mode configuration."""

    enabled: bool
    standalone_mode: bool


class SecretsSettings(_StrictModel):
    """Strictly environment-sourced secrets and connection strings."""

    bot_token: SecretStr
    db_dsn: SecretStr
    redis_url: SecretStr
    encryption_key: SecretStr | None = None
    webhook_secret: SecretStr | None = None


class _YamlRootSettings(_StrictModel):
    """Schema matching the top-level structure of config.yaml."""

    app: AppSettings
    telegram: TelegramSettings
    throttling: ThrottlingSettings
    redis: RedisSettings
    database: DatabaseSettings
    webhook: WebhookSettings
    health: HealthSettings
    scheduler: SchedulerSettings


class Settings(_StrictModel):
    """Unified immutable runtime configuration root."""

    app: AppSettings
    telegram: TelegramSettings
    throttling: ThrottlingSettings
    redis: RedisSettings
    database: DatabaseSettings
    webhook: WebhookSettings
    health: HealthSettings
    scheduler: SchedulerSettings
    secrets: SecretsSettings

    @property
    def tz(self) -> ZoneInfo:
        """Returns the validated ZoneInfo instance for the configured default timezone."""
        return ZoneInfo(self.app.timezone)


def _require_env(env: Mapping[str, str], key: str) -> str:
    """Extracts a mandatory non-empty environment variable or fails fast."""
    if key not in env:
        msg = f"Missing required environment variable: '{key}'"
        raise StartupValidationError(msg)
    value = env[key].strip()
    if not value:
        msg = f"Environment variable '{key}' must not be empty"
        raise StartupValidationError(msg)
    return value


def _optional_env(env: Mapping[str, str], key: str) -> SecretStr | None:
    """Extracts an optional SecretStr environment variable (returns None if unset or blank)."""
    if key not in env:
        return None
    value = env[key].strip()
    return SecretStr(value) if value else None


def resolve_db_dsn(env: Mapping[str, str]) -> str:
    """Resolves the async database DSN from either `DB_DSN` or `POSTGRES_*` variables.

    Priority:
        1. Explicit `DB_DSN` (for external homelab PG 18 or SQLite).
        2. Auto-assembled `postgresql+asyncpg://...` from `POSTGRES_USER`,
           `POSTGRES_PASSWORD`, and `POSTGRES_DB` (single password source for
           local Docker Compose Postgres).

    Raises:
        StartupValidationError: If neither `DB_DSN` nor complete `POSTGRES_*` vars are set.
    """
    explicit = env.get("DB_DSN", "").strip()
    if explicit:
        return explicit

    pg_user = env.get("POSTGRES_USER", "").strip()
    pg_password = env.get("POSTGRES_PASSWORD", "").strip()
    pg_db = env.get("POSTGRES_DB", "").strip()
    if pg_user and pg_password and pg_db:
        pg_host = env.get("POSTGRES_HOST", "").strip() or _DEFAULT_POSTGRES_HOST
        pg_port = env.get("POSTGRES_PORT", "").strip() or _DEFAULT_POSTGRES_PORT
        return (
            f"postgresql+asyncpg://{quote_plus(pg_user)}:{quote_plus(pg_password)}"
            f"@{pg_host}:{pg_port}/{quote_plus(pg_db)}"
        )

    msg = (
        "Missing database configuration: set either 'DB_DSN' (external DB / SQLite) "
        "or 'POSTGRES_USER', 'POSTGRES_PASSWORD', and 'POSTGRES_DB' (local Postgres)"
    )
    raise StartupValidationError(msg)


def load_settings(
    *,
    config_path: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Settings:
    """Loads and validates config.yaml and required environment secrets.

    Args:
        config_path: Explicit path to YAML file. When None, reads CONFIG_PATH env
            variable if present, otherwise defaults to `./config.yaml`.
        env: Optional environment mapping for deterministic testing; defaults to os.environ.

    Returns:
        Validated immutable Settings instance.

    Raises:
        StartupValidationError: If YAML is missing/malformed or required env vars fail validation.
    """
    source_env: Mapping[str, str] = os.environ if env is None else env
    if config_path is not None:
        resolved_path = config_path
    elif "CONFIG_PATH" in source_env and source_env["CONFIG_PATH"].strip():
        resolved_path = Path(source_env["CONFIG_PATH"].strip())
    else:
        resolved_path = Path(_DEFAULT_CONFIG_FILENAME)

    if not resolved_path.is_file():
        msg = f"Configuration YAML file not found: '{resolved_path}'"
        raise StartupValidationError(msg)

    raw_yaml = yaml.safe_load(resolved_path.read_text(encoding="utf-8"))
    if not isinstance(raw_yaml, dict):
        msg = f"Configuration file '{resolved_path}' must contain a YAML mapping"
        raise StartupValidationError(msg)

    try:
        yaml_cfg = _YamlRootSettings.model_validate(raw_yaml)
        secrets = SecretsSettings(
            bot_token=SecretStr(_require_env(source_env, "BOT_TOKEN")),
            db_dsn=SecretStr(resolve_db_dsn(source_env)),
            redis_url=SecretStr(_require_env(source_env, "REDIS_URL")),
            encryption_key=_optional_env(source_env, "ENCRYPTION_KEY"),
            webhook_secret=_optional_env(source_env, "WEBHOOK_SECRET"),
        )
    except ValidationError as exc:
        msg = f"Configuration validation failed: {exc}"
        raise StartupValidationError(msg) from exc

    return Settings(
        app=yaml_cfg.app,
        telegram=yaml_cfg.telegram,
        throttling=yaml_cfg.throttling,
        redis=yaml_cfg.redis,
        database=yaml_cfg.database,
        webhook=yaml_cfg.webhook,
        health=yaml_cfg.health,
        scheduler=yaml_cfg.scheduler,
        secrets=secrets,
    )

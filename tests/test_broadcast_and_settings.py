"""Adversarial tests for BroadcastService resilience and Settings fail-fast validation.

Responsibility:
    Verifies:
    1. `BroadcastService` handles mixed delivery outcomes in a single run:
       clean delivery, `TelegramRetryAfter` backoff retry, `TelegramForbiddenError`
       marking `user.is_active = False` in PostgreSQL, and `TelegramAPIError`
       counted as failed without aborting remaining recipients.
    2. `load_settings` fails fast with `StartupValidationError` on missing secrets,
       invalid `local_api_url`, or invalid `app.timezone`, and accepts optional
       `ENCRYPTION_KEY` and `WEBHOOK_SECRET` strictly from env.
    3. `resolve_db_dsn` enforces single-source-of-truth DB credentials: builds a
       URL-escaped asyncpg DSN from `POSTGRES_*` when `DB_DSN` is omitted, prefers
       explicit `DB_DSN` when present, and fails fast if neither is configured.

Invariants:
    - Zero real network calls; uses in-memory SQLite and mocked Bot.

Dependencies:
    pathlib, unittest.mock, cryptography.fernet, pytest, aiogram, bot_core.*.

Extension Point:
    Add tests for new config sections whenever `Settings` is extended.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.methods import SendMessage
from cryptography.fernet import Fernet

from bot_core.application.broadcast import BroadcastService
from bot_core.config.settings import load_settings, resolve_db_dsn
from bot_core.domain.enums import UserRole
from bot_core.domain.exceptions import StartupValidationError
from bot_core.infrastructure.db.engine import DatabaseManager
from bot_core.infrastructure.db.repos.user_repo import UserRepository

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_broadcast_service_handles_mixed_outcomes(
    db_manager: DatabaseManager,
) -> None:
    """Handles ok, RetryAfter retry, Forbidden deactivation, and API errors in one run."""
    async with db_manager.session() as session:
        repo = UserRepository(session)
        for uid in (11, 12, 13, 14):
            await repo.create(
                telegram_id=uid,
                username=f"u{uid}",
                full_name=f"User {uid}",
                role=UserRole.USER,
                lang="ru",
                is_authorized=True,
            )
        await session.commit()

    retried_once = False

    async def fake_send(*, chat_id: int, text: str) -> object:
        nonlocal retried_once
        _ = text
        if chat_id == 11:
            return object()
        if chat_id == 12:
            if not retried_once:
                retried_once = True
                raise TelegramRetryAfter(
                    method=SendMessage(chat_id=12, text="msg"),
                    message="Too Many Requests",
                    retry_after=0,
                )
            return object()
        if chat_id == 13:
            raise TelegramForbiddenError(
                method=SendMessage(chat_id=13, text="msg"),
                message="Forbidden: bot was blocked by the user",
            )
        raise TelegramAPIError(
            method=SendMessage(chat_id=14, text="msg"),
            message="Internal Server Error",
        )

    mock_bot = MagicMock(spec=Bot)
    mock_bot.send_message = AsyncMock(side_effect=fake_send)

    service = BroadcastService(
        bot=mock_bot,
        session_factory=db_manager.session_factory,
    )
    report = await service.run("Announcement!")

    assert report.sent == 2  # uid 11 + uid 12 after retry
    assert report.blocked == 1  # uid 13
    assert report.failed == 1  # uid 14

    async with db_manager.session() as session:
        blocked_user = await UserRepository(session).get_by_telegram_id(13)
        ok_user = await UserRepository(session).get_by_telegram_id(11)
        assert blocked_user is not None
        assert blocked_user.is_active is False
        assert ok_user is not None
        assert ok_user.is_active is True


def test_load_settings_fails_fast_on_missing_token_and_bad_urls(tmp_path: Path) -> None:
    """Missing BOT_TOKEN or non-HTTP local_api_url raises StartupValidationError."""
    base_env = {
        "DB_DSN": "sqlite+aiosqlite:///:memory:",
        "REDIS_URL": "redis://localhost:6379/0",
    }
    with pytest.raises(StartupValidationError):
        load_settings(config_path=PROJECT_ROOT / "config.example.yaml", env=base_env)

    bad_cfg = tmp_path / "bad_config.yaml"
    bad_cfg.write_text(
        (PROJECT_ROOT / "config.example.yaml")
        .read_text(encoding="utf-8")
        .replace('local_api_url: ""', 'local_api_url: "ftp://invalid.host"'),
        encoding="utf-8",
    )
    with pytest.raises(StartupValidationError):
        load_settings(
            config_path=bad_cfg,
            env={**base_env, "BOT_TOKEN": "123:ABC"},
        )


def test_load_settings_accepts_optional_encryption_key_and_webhook_secret() -> None:
    """ENCRYPTION_KEY and WEBHOOK_SECRET are None when omitted and SecretStr when set."""
    base_env = {
        "BOT_TOKEN": "123:ABC",
        "DB_DSN": "sqlite+aiosqlite:///:memory:",
        "REDIS_URL": "redis://localhost:6379/0",
    }
    without_optional = load_settings(
        config_path=PROJECT_ROOT / "config.example.yaml",
        env=base_env,
    )
    assert without_optional.secrets.encryption_key is None
    assert without_optional.secrets.webhook_secret is None

    valid_key = Fernet.generate_key().decode("ascii")
    with_optional = load_settings(
        config_path=PROJECT_ROOT / "config.example.yaml",
        env={
            **base_env,
            "ENCRYPTION_KEY": valid_key,
            "WEBHOOK_SECRET": "super-secret-webhook-token",
        },
    )
    assert with_optional.secrets.encryption_key is not None
    assert with_optional.secrets.encryption_key.get_secret_value() == valid_key
    assert with_optional.secrets.webhook_secret is not None
    assert with_optional.secrets.webhook_secret.get_secret_value() == "super-secret-webhook-token"


def test_resolve_db_dsn_single_source_of_truth() -> None:
    """Auto-builds URL-escaped DSN from POSTGRES_*, prefers explicit DB_DSN, fails if empty."""
    built = resolve_db_dsn(
        {
            "POSTGRES_USER": "bot_user",
            "POSTGRES_PASSWORD": "p@ss:w/rd#1",
            "POSTGRES_DB": "bot_db",
        }
    )
    assert built == "postgresql+asyncpg://bot_user:p%40ss%3Aw%2Frd%231@postgres:5432/bot_db"

    overridden = resolve_db_dsn(
        {
            "DB_DSN": "sqlite+aiosqlite:///data/bot.db",
            "POSTGRES_USER": "ignored",
            "POSTGRES_PASSWORD": "ignored",
            "POSTGRES_DB": "ignored",
        }
    )
    assert overridden == "sqlite+aiosqlite:///data/bot.db"

    with pytest.raises(StartupValidationError):
        resolve_db_dsn({})

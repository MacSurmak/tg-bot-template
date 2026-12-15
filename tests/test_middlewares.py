"""Tests for AuthMiddleware, ThrottlingMiddleware, and InviteRepository.

Responsibility:
    Verifies:
    1. `AuthMiddleware` blocks unauthorized users in `invite_only` mode while
       allowing `/start inv_<token>` through for redemption.
    2. `ThrottlingMiddleware` enforces atomic CallbackQuery double-click locking
       and 3-step Message flood escalation (while bypassing admins).
    3. `InviteRepository` strictly enforces single-use redemption.

Invariants:
    - Uses isolated fakeredis and in-memory SQLite fixtures.

Dependencies:
    unittest.mock, pytest, aiogram, redis.asyncio, bot_core.*.

Extension Point:
    Add middleware regression tests whenever new access policies are introduced.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.types import CallbackQuery, Chat, Message
from redis.asyncio import Redis

from bot_core.config.settings import Settings
from bot_core.domain.enums import AuthMode, UserRole
from bot_core.domain.models import User
from bot_core.infrastructure.db.engine import DatabaseManager
from bot_core.infrastructure.db.repos.invite_repo import InviteRepository
from bot_core.infrastructure.db.repos.user_repo import UserRepository
from bot_core.presentation.middlewares.auth import AuthMiddleware
from bot_core.presentation.middlewares.db import MiddlewareData
from bot_core.presentation.middlewares.throttling import ThrottlingMiddleware


def _make_message(user_id: int, text: str) -> Message:
    """Builds a minimal incoming Message object for middleware tests."""
    return Message(
        message_id=1,
        date=1700000000,
        chat=Chat(id=user_id, type="private"),
        text=text,
    )


@pytest.mark.asyncio
async def test_auth_middleware_blocks_unauth_and_allows_invite_start(
    test_settings: Settings,
) -> None:
    """In invite_only mode, normal messages are blocked while `/start inv_...` passes."""
    invite_settings = test_settings.model_copy(
        update={
            "telegram": test_settings.telegram.model_copy(
                update={"auth_mode": AuthMode.INVITE_ONLY}
            )
        }
    )
    mw = AuthMiddleware(invite_settings)
    unauth_user = User(
        id=1,
        telegram_id=5001,
        username="guest",
        full_name="Guest",
        role=UserRole.USER.value,
        lang="ru",
        is_active=True,
        is_authorized=False,
    )

    next_handler = AsyncMock(return_value="handled")
    data: MiddlewareData = {"user": unauth_user}

    blocked = await mw(next_handler, _make_message(5001, "hello"), data)
    assert blocked is None
    next_handler.assert_not_awaited()

    allowed = await mw(next_handler, _make_message(5001, "/start inv_abc123"), data)
    assert allowed == "handled"
    next_handler.assert_awaited_once()


@pytest.mark.asyncio
async def test_throttling_middleware_callback_lock_and_message_escalation(
    test_settings: Settings,
    fake_redis: Redis,
) -> None:
    """Blocks rapid double-clicks on CallbackQuery and escalates rapid Messages."""
    mw = ThrottlingMiddleware(
        redis_client=fake_redis,
        throttling_settings=test_settings.throttling,
    )
    regular_user = User(
        id=2,
        telegram_id=6001,
        username="user1",
        full_name="User One",
        role=UserRole.USER.value,
        lang="ru",
        is_active=True,
        is_authorized=True,
    )
    next_handler = AsyncMock(return_value="ok")
    data: MiddlewareData = {"user": regular_user}

    # Callback double-click lock
    cb = MagicMock(spec=CallbackQuery)
    cb.answer = AsyncMock()
    assert await mw(next_handler, cb, data) == "ok"
    assert await mw(next_handler, cb, data) is None

    # Message 3-step flood escalation: 1st & 2nd pass, 3rd is dropped
    msg = _make_message(6001, "spam")
    assert await mw(next_handler, msg, data) == "ok"
    assert await mw(next_handler, msg, data) == "ok"
    assert await mw(next_handler, msg, data) is None


@pytest.mark.asyncio
async def test_invite_repository_single_use(db_manager: DatabaseManager) -> None:
    """An invite token can be redeemed exactly once."""
    async with db_manager.session() as session:
        user = await UserRepository(session).create(
            telegram_id=7001,
            username="invited",
            full_name="Invited User",
            role=UserRole.USER,
            lang="ru",
            is_authorized=False,
        )
        inv_repo = InviteRepository(session)
        invite = await inv_repo.create(created_by=123456789)
        await session.commit()

        assert await inv_repo.redeem(token=invite.token, user_id=user.id) is True
        await session.commit()
        assert await inv_repo.redeem(token=invite.token, user_id=user.id) is False

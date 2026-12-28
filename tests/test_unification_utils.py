"""Unit tests for unified template utilities: IsAdminFilter, paginator SSOT, Markdown-to-HTML, typing.

Responsibility:
    Verifies edge cases, fail-fast guards, and invariants for:
    - `IsAdminFilter` and router-level enforcement on `admin.router`.
    - `compute_page_bounds` and `paginate_sequence` clamping and validation.
    - `markdown_to_telegram_html` XSS escaping and Markdown rendering.
    - `typing_indicator` async context manager lifecycle.

Invariants:
    - Zero network calls; mocks only `ChatActionSender.typing` for typing action test.

Dependencies:
    collections.abc, contextlib, datetime, unittest.mock, pytest, aiogram, bot_core.*.

Extension Point:
    Add regression cases whenever shared presentation/domain utilities evolve.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Final
from unittest.mock import MagicMock, patch

import pytest
from aiogram import Bot
from aiogram.types import CallbackQuery, Chat, Message
from aiogram.types import User as TgUser

from bot_core.domain.enums import UserRole
from bot_core.domain.formatting import markdown_to_telegram_html
from bot_core.domain.models import User
from bot_core.presentation.filters import IsAdminFilter
from bot_core.presentation.handlers import admin as admin_handlers
from bot_core.presentation.keyboards.paginator import (
    PageSlice,
    compute_page_bounds,
    paginate_sequence,
)
from bot_core.presentation.messaging.typing import typing_indicator


def _make_user(*, role: UserRole) -> User:
    """Constructs an in-memory domain `User` with the requested role."""
    return User(
        id=1,
        telegram_id=1001,
        username="tester",
        full_name="Tester",
        role=role.value,
        lang="ru",
        timezone="UTC",
        is_active=True,
        is_authorized=True,
        is_banned=False,
    )


def _sample_message() -> Message:
    """Constructs a minimal aiogram `Message` for filter invocation."""
    return Message(
        message_id=1,
        date=datetime(2026, 12, 27, 12, 0, tzinfo=UTC),
        chat=Chat(id=1001, type="private"),
        text="/admin",
    )


def _sample_callback() -> CallbackQuery:
    """Constructs a minimal aiogram `CallbackQuery` for filter invocation."""
    return CallbackQuery(
        id="cb_1",
        from_user=TgUser(id=1001, is_bot=False, first_name="Tester"),
        chat_instance="ci_1",
        data="adm:panel:0:1",
    )


@pytest.mark.asyncio
async def test_is_admin_filter_allows_only_admins_and_is_attached_to_admin_router() -> None:
    """`IsAdminFilter` allows admins, blocks regular users and `None`, and guards `admin.router`."""
    flt = IsAdminFilter()
    admin_user = _make_user(role=UserRole.ADMIN)
    regular_user = _make_user(role=UserRole.USER)
    msg = _sample_message()
    cb = _sample_callback()

    assert await flt(msg, user=admin_user) is True
    assert await flt(cb, user=admin_user) is True
    assert await flt(msg, user=regular_user) is False
    assert await flt(cb, user=regular_user) is False
    assert await flt(msg, user=None) is False

    msg_admin_ok, _ = await admin_handlers.router.message.check_root_filters(
        msg,
        user=admin_user,
    )
    msg_user_ok, _ = await admin_handlers.router.message.check_root_filters(
        msg,
        user=regular_user,
    )
    cb_admin_ok, _ = await admin_handlers.router.callback_query.check_root_filters(
        cb,
        user=admin_user,
    )
    cb_user_ok, _ = await admin_handlers.router.callback_query.check_root_filters(
        cb,
        user=regular_user,
    )
    assert msg_admin_ok is True
    assert msg_user_ok is False
    assert cb_admin_ok is True
    assert cb_user_ok is False


@pytest.mark.parametrize(
    ("total_items", "page", "page_size", "expected"),
    [
        (0, 1, 6, (1, 1, 0)),
        (0, 5, 6, (1, 1, 0)),
        (6, 1, 6, (1, 1, 0)),
        (7, 2, 6, (2, 2, 6)),
        (13, 99, 6, (3, 3, 12)),
        (13, -3, 6, (1, 3, 0)),
        (-5, 2, 6, (1, 1, 0)),
    ],
)
def test_compute_page_bounds_clamps_correctly(
    total_items: int,
    page: int,
    page_size: int,
    expected: tuple[int, int, int],
) -> None:
    """`compute_page_bounds` clamps pages into `[1, total_pages]` and computes exact offsets."""
    assert compute_page_bounds(total_items, page=page, page_size=page_size) == expected


@pytest.mark.parametrize("bad_page_size", [0, -1, -10])
def test_compute_page_bounds_rejects_non_positive_page_size(bad_page_size: int) -> None:
    """`compute_page_bounds` fails fast with `ValueError` on `page_size <= 0`."""
    with pytest.raises(ValueError, match="page_size must be positive"):
        compute_page_bounds(10, page=1, page_size=bad_page_size)


def test_paginate_sequence_returns_clamped_slice() -> None:
    """`paginate_sequence` slices in-memory sequences cleanly and clamps out-of-range pages."""
    items = ["a", "b", "c", "d", "e"]
    second = paginate_sequence(items, page=2, page_size=2)
    assert second == PageSlice(items=("c", "d"), page=2, total_pages=3, total_items=5)

    overflow = paginate_sequence(items, page=99, page_size=2)
    assert overflow == PageSlice(items=("e",), page=3, total_pages=3, total_items=5)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "Hello <script>alert(1)</script> & **world**",
            "Hello &lt;script&gt;alert(1)&lt;/script&gt; &amp; <b>world</b>",
        ),
        (
            "## Title\n- item *one*\n* item __two__",
            "<b>Title</b>\n• item <i>one</i>\n• item <b>two</b>",
        ),
        (
            "Use `foo_bar *not_italic* <tag>` inside text",
            "Use <code>foo_bar *not_italic* &lt;tag&gt;</code> inside text",
        ),
        (
            "```python\nx = a * b\n```",
            "<pre>x = a * b</pre>",
        ),
        (
            "snake_case_identifier stays plain",
            "snake_case_identifier stays plain",
        ),
    ],
)
def test_markdown_to_telegram_html(raw: str, expected: str) -> None:
    """`markdown_to_telegram_html` escapes raw HTML, preserves code spans, and formats Markdown."""
    assert markdown_to_telegram_html(raw) == expected


@pytest.mark.asyncio
async def test_typing_indicator_enters_and_exits_chat_action() -> None:
    """`typing_indicator` delegates to `ChatActionSender.typing` and cleans up on exit."""
    fake_bot = MagicMock(spec=Bot)
    events: list[str] = []

    expected_chat_id: Final[int] = 42

    @asynccontextmanager
    async def _fake_typing(*, bot: Bot, chat_id: int) -> AsyncGenerator[None]:
        assert bot is fake_bot
        assert chat_id == expected_chat_id
        events.append("enter")
        try:
            yield
        finally:
            events.append("exit")

    with patch(
        "bot_core.presentation.messaging.typing.ChatActionSender.typing",
        side_effect=_fake_typing,
    ):
        async with typing_indicator(bot=fake_bot, chat_id=expected_chat_id):
            assert events == ["enter"]

    assert events == ["enter", "exit"]

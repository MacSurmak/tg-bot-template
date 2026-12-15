"""Tests for ScreenManager single-active-screen invariant and HTML-safe splitter.

Responsibility:
    Verifies all core UI guarantees:
    1. Persisting `active_screen_msg_id` across calls/restarts.
    2. Deleting old screen and sending a new one at bottom on `Message` / `force_new`.
    3. Falling back to `edit_message_reply_markup(None)` when deletion fails (>48h).
    4. Editing in place on `CallbackQuery` without flicker.
    5. Splitting >4096 HTML payloads without breaking nested formatting tags.

Invariants:
    - Uses lightweight async mock Bot calls; zero real Telegram network calls.

Dependencies:
    unittest.mock, pytest, aiogram, bot_core.domain.enums,
    bot_core.infrastructure.db.*, bot_core.lexicon.loader,
    bot_core.presentation.messaging.*.

Extension Point:
    Add tests for media screens once extended in `ScreenManager`.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import DeleteMessage
from aiogram.types import CallbackQuery, Chat, Message

from bot_core.domain.enums import UserRole
from bot_core.infrastructure.db.engine import DatabaseManager
from bot_core.infrastructure.db.repos.user_repo import UserRepository
from bot_core.lexicon.loader import LexiconRegistry
from bot_core.presentation.messaging.screen_manager import ScreenManager
from bot_core.presentation.messaging.splitter import split_html_text


def _make_sent_message(chat_id: int, message_id: int) -> Message:
    """Constructs a minimal aiogram Message instance for mock Bot returns."""
    return Message(
        message_id=message_id,
        date=1700000000,
        chat=Chat(id=chat_id, type="private"),
        text="ok",
    )


@pytest.mark.asyncio
async def test_screen_manager_deletes_previous_and_persists_new_id(
    db_manager: DatabaseManager,
    test_lexicon: LexiconRegistry,
) -> None:
    """Sending a new screen retires the previous screen and updates DB active_screen_msg_id."""
    async with db_manager.session() as session:
        repo = UserRepository(session)
        await repo.create(
            telegram_id=1001,
            username="alice",
            full_name="Alice",
            role=UserRole.USER,
            lang="ru",
            is_authorized=True,
        )
        await session.commit()

    mock_bot = MagicMock(spec=Bot)
    mock_bot.send_message = AsyncMock(
        side_effect=[_make_sent_message(1001, 10), _make_sent_message(1001, 20)]
    )
    mock_bot.delete_message = AsyncMock(return_value=True)

    sm = ScreenManager(
        bot=mock_bot,
        session_factory=db_manager.session_factory,
        lexicon=test_lexicon,
    )

    first = await sm.show_screen(chat_id=1001, text="Screen 1", force_new=True)
    assert first is not None
    assert first.message_id == 10
    mock_bot.delete_message.assert_not_awaited()

    second = await sm.show_screen(chat_id=1001, text="Screen 2", force_new=True)
    assert second is not None
    assert second.message_id == 20
    mock_bot.delete_message.assert_awaited_once_with(chat_id=1001, message_id=10)

    async with db_manager.session() as session:
        user = await UserRepository(session).get_by_telegram_id(1001)
        assert user is not None
        assert user.active_screen_msg_id == 20


@pytest.mark.asyncio
async def test_screen_manager_strips_markup_when_older_than_48h(
    db_manager: DatabaseManager,
    test_lexicon: LexiconRegistry,
) -> None:
    """Falls back to removing inline keyboard when Telegram refuses deletion (>48h)."""
    async with db_manager.session() as session:
        repo = UserRepository(session)
        await repo.create(
            telegram_id=1002,
            username="bob",
            full_name="Bob",
            role=UserRole.USER,
            lang="ru",
            is_authorized=True,
        )
        await repo.set_active_screen_msg_id(1002, 55)
        await session.commit()

    mock_bot = MagicMock(spec=Bot)
    mock_bot.delete_message = AsyncMock(
        side_effect=TelegramBadRequest(
            method=DeleteMessage(chat_id=1002, message_id=55),
            message="Bad Request: message can't be deleted for everyone",
        )
    )
    mock_bot.edit_message_reply_markup = AsyncMock(return_value=True)
    mock_bot.send_message = AsyncMock(return_value=_make_sent_message(1002, 77))

    sm = ScreenManager(
        bot=mock_bot,
        session_factory=db_manager.session_factory,
        lexicon=test_lexicon,
    )

    sent = await sm.show_screen(chat_id=1002, text="Fresh screen", force_new=True)
    assert sent is not None
    assert sent.message_id == 77
    mock_bot.edit_message_reply_markup.assert_awaited_once_with(
        chat_id=1002,
        message_id=55,
        reply_markup=None,
    )


@pytest.mark.asyncio
async def test_screen_manager_edits_in_place_on_callback(
    db_manager: DatabaseManager,
    test_lexicon: LexiconRegistry,
) -> None:
    """CallbackQuery on the active screen edits in place without deleting or resending."""
    async with db_manager.session() as session:
        repo = UserRepository(session)
        await repo.create(
            telegram_id=1003,
            username="eve",
            full_name="Eve",
            role=UserRole.USER,
            lang="ru",
            is_authorized=True,
        )
        await repo.set_active_screen_msg_id(1003, 99)
        await session.commit()

    mock_bot = MagicMock(spec=Bot)
    mock_bot.edit_message_text = AsyncMock(return_value=True)
    mock_bot.send_message = AsyncMock()
    mock_bot.delete_message = AsyncMock()

    cb = MagicMock(spec=CallbackQuery)
    cb.message = _make_sent_message(1003, 99)

    sm = ScreenManager(
        bot=mock_bot,
        session_factory=db_manager.session_factory,
        lexicon=test_lexicon,
    )

    result = await sm.show_screen(
        chat_id=1003,
        text="Updated in place",
        source_callback=cb,
        known_screen_msg_id=99,
    )
    assert result is None
    mock_bot.edit_message_text.assert_awaited_once()
    mock_bot.delete_message.assert_not_awaited()
    mock_bot.send_message.assert_not_awaited()


def test_split_html_text_preserves_open_tags() -> None:
    """Splitting long HTML text closes and reopens active formatting tags cleanly."""
    payload = "<b>" + ("hello world " * 40) + "</b>"
    chunks = split_html_text(payload, max_len=120)
    assert len(chunks) > 2
    for chunk in chunks:
        assert len(chunk) <= 130
        assert chunk.startswith("<b>")
        assert chunk.endswith("</b>")


@pytest.mark.asyncio
async def test_screen_manager_retires_both_active_and_stale_callback_screen(
    db_manager: DatabaseManager,
    test_lexicon: LexiconRegistry,
) -> None:
    """Clicking a stale inline message retires both the active screen and the stale clicked one."""
    async with db_manager.session() as session:
        repo = UserRepository(session)
        await repo.create(
            telegram_id=1004,
            username="dave",
            full_name="Dave",
            role=UserRole.USER,
            lang="ru",
            is_authorized=True,
        )
        await repo.set_active_screen_msg_id(1004, 200)
        await session.commit()

    mock_bot = MagicMock(spec=Bot)
    mock_bot.delete_message = AsyncMock(return_value=True)
    mock_bot.send_message = AsyncMock(return_value=_make_sent_message(1004, 300))

    stale_cb = MagicMock(spec=CallbackQuery)
    stale_cb.message = _make_sent_message(1004, 150)

    sm = ScreenManager(
        bot=mock_bot,
        session_factory=db_manager.session_factory,
        lexicon=test_lexicon,
    )

    sent = await sm.show_screen(
        chat_id=1004,
        text="Clean fresh screen",
        source_callback=stale_cb,
        known_screen_msg_id=200,
    )
    assert sent is not None
    assert sent.message_id == 300
    assert mock_bot.delete_message.await_count == 2

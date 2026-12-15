"""Single-Active-Screen UI engine (`ScreenManager`) and per-update `Responder`.

Responsibility:
    Enforces the template's core UX invariant across ALL scenarios and restarts:
    - Strictly ONE active interactive message with inline buttons exists per chat.
    - The active interactive message is ALWAYS at the bottom of the screen.
    - On `CallbackQuery`, edits the active screen in place (zero flicker).
    - On any user `Message` or background push screen, deletes the previous screen
      (falling back to `edit_reply_markup(None)` if older than Telegram's 48h delete
      window) and sends the new screen below, persisting `active_screen_msg_id` in DB.

Invariants:
    - Per-chat `asyncio.Lock` serializes concurrent updates for the same chat so two
      screens are never emitted simultaneously.
    - Handles `TelegramRetryAfter` (single backoff retry), `TelegramBadRequest`
      ("message is not modified", >48h deletion), and `TelegramForbiddenError`
      (automatically sets `user.is_active = False`).
    - Supports explicit `lang` override when notifying another user or admin.

Dependencies:
    asyncio, aiogram, loguru, sqlalchemy, bot_core.infrastructure.db.repos.user_repo,
    bot_core.lexicon.loader, bot_core.presentation.messaging.splitter.

Extension Point:
    Inject `responder: Responder` into any handler and call `await responder.show_screen(...)`.
    For cron/background pushes, call `await screen_manager.push_screen(chat_id=..., ...)`.
"""

from __future__ import annotations

import asyncio
from typing import Final

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot_core.infrastructure.db.repos.user_repo import UserRepository
from bot_core.lexicon.loader import LexiconRegistry
from bot_core.lexicon.schema import LexiconSchema
from bot_core.presentation.messaging.splitter import split_html_text

_NOT_MODIFIED_MARKER: Final[str] = "message is not modified"
_MESSAGE_NOT_FOUND_MARKERS: Final[tuple[str, ...]] = (
    "message to delete not found",
    "message to edit not found",
)


class ScreenManager:
    """Process-wide coordinator guaranteeing one active bottom screen per chat."""

    def __init__(
        self,
        *,
        bot: Bot,
        session_factory: async_sessionmaker[AsyncSession],
        lexicon: LexiconRegistry,
    ) -> None:
        """Initializes ScreenManager with Bot, DB session factory, and LexiconRegistry."""
        self._bot = bot
        self._session_factory = session_factory
        self._lexicon = lexicon
        self._chat_locks: dict[int, asyncio.Lock] = {}

    def _get_lock(self, chat_id: int) -> asyncio.Lock:
        """Returns or creates the per-chat asyncio.Lock."""
        if chat_id not in self._chat_locks:
            self._chat_locks[chat_id] = asyncio.Lock()
        return self._chat_locks[chat_id]

    async def _mark_inactive(self, telegram_id: int) -> None:
        """Marks a user inactive when Telegram returns Forbidden (bot blocked)."""
        async with self._session_factory() as session:
            repo = UserRepository(session)
            await repo.set_active(telegram_id, is_active=False)
            await session.commit()

    async def _load_screen_msg_id(self, telegram_id: int) -> int | None:
        """Reads the persisted `active_screen_msg_id` from DB."""
        async with self._session_factory() as session:
            repo = UserRepository(session)
            user = await repo.get_by_telegram_id(telegram_id)
            return None if user is None else user.active_screen_msg_id

    async def _save_screen_msg_id(self, telegram_id: int, msg_id: int | None) -> None:
        """Persists `active_screen_msg_id` in DB so it survives restarts."""
        async with self._session_factory() as session:
            repo = UserRepository(session)
            await repo.set_active_screen_msg_id(telegram_id, msg_id)
            await session.commit()

    async def _retire_previous(self, chat_id: int, previous_msg_id: int | None) -> None:
        """Deletes the previous screen message; strips buttons if older than 48h."""
        if previous_msg_id is None:
            return
        try:
            await self._bot.delete_message(chat_id=chat_id, message_id=previous_msg_id)
            return
        except TelegramBadRequest as exc:
            err_lower = str(exc).lower()
            if any(marker in err_lower for marker in _MESSAGE_NOT_FOUND_MARKERS):
                return
            logger.debug(
                "Could not delete screen {} in chat {}, stripping markup: {}",
                previous_msg_id,
                chat_id,
                exc,
            )
        except TelegramForbiddenError:
            await self._mark_inactive(chat_id)
            return
        except TelegramAPIError as exc:
            logger.warning("Unexpected error deleting screen {}: {}", previous_msg_id, exc)
            return

        # Fallback for messages older than Telegram's 48h deletion window: remove stale buttons
        try:
            await self._bot.edit_message_reply_markup(
                chat_id=chat_id,
                message_id=previous_msg_id,
                reply_markup=None,
            )
        except TelegramAPIError as exc:
            logger.debug("Fallback markup strip skipped for {}: {}", previous_msg_id, exc)

    async def _safe_send(
        self,
        *,
        chat_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None,
    ) -> Message | None:
        """Sends a message with HTML-safe splitting and RetryAfter / Forbidden handling."""
        chunks = split_html_text(text)
        last_sent: Message | None = None
        for idx, chunk in enumerate(chunks):
            chunk_markup = reply_markup if idx == len(chunks) - 1 else None
            last_sent = await self._send_chunk(
                chat_id=chat_id,
                text=chunk,
                reply_markup=chunk_markup,
            )
            if last_sent is None:
                return None
        return last_sent

    async def _send_chunk(
        self,
        *,
        chat_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None,
    ) -> Message | None:
        """Sends a single chunk with one RetryAfter backoff attempt."""
        try:
            return await self._bot.send_message(
                chat_id=chat_id,
                text=text,
                reply_markup=reply_markup,
            )
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            return await self._bot.send_message(
                chat_id=chat_id,
                text=text,
                reply_markup=reply_markup,
            )
        except TelegramForbiddenError:
            await self._mark_inactive(chat_id)
            return None

    async def _try_edit_in_place(
        self,
        *,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None,
    ) -> bool:
        """Attempts to edit an existing screen in place; returns True on success."""
        if len(split_html_text(text)) > 1:
            return False
        try:
            await self._bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                reply_markup=reply_markup,
            )
        except TelegramBadRequest as exc:
            if _NOT_MODIFIED_MARKER in str(exc).lower():
                return True
            logger.debug("In-place edit failed for {} ({}), will recreate", message_id, exc)
            return False
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            await self._bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                reply_markup=reply_markup,
            )
            return True
        except TelegramForbiddenError:
            await self._mark_inactive(chat_id)
            return True
        return True

    async def show_screen(
        self,
        *,
        chat_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
        source_callback: CallbackQuery | None = None,
        force_new: bool = False,
        known_screen_msg_id: int | None = None,
    ) -> Message | None:
        """Renders the single active interactive screen for `chat_id`.

        Args:
            chat_id: Target Telegram chat/user ID.
            text: Rendered HTML message text.
            reply_markup: Optional inline keyboard attached to the screen.
            source_callback: Present when triggered by an inline button press; enables
                flicker-free in-place editing when the pressed message is the active screen.
            force_new: Forces deleting the previous screen and sending a fresh one at bottom.
            known_screen_msg_id: Preloaded `user.active_screen_msg_id` to skip a DB read.

        Returns:
            The active Message if sent anew, or None if edited in place / blocked.
        """
        async with self._get_lock(chat_id):
            prev_id = (
                known_screen_msg_id
                if known_screen_msg_id is not None
                else await self._load_screen_msg_id(chat_id)
            )

            can_edit = (
                not force_new
                and source_callback is not None
                and isinstance(source_callback.message, Message)
                and (prev_id is None or source_callback.message.message_id == prev_id)
            )

            if can_edit and source_callback is not None and isinstance(source_callback.message, Message):
                target_msg_id = source_callback.message.message_id
                edited = await self._try_edit_in_place(
                    chat_id=chat_id,
                    message_id=target_msg_id,
                    text=text,
                    reply_markup=reply_markup,
                )
                if edited:
                    if prev_id != target_msg_id:
                        await self._save_screen_msg_id(chat_id, target_msg_id)
                    return None

            await self._retire_previous(chat_id, prev_id)
            if (
                source_callback is not None
                and isinstance(source_callback.message, Message)
                and source_callback.message.message_id != prev_id
            ):
                await self._retire_previous(chat_id, source_callback.message.message_id)
            sent = await self._safe_send(
                chat_id=chat_id,
                text=text,
                reply_markup=reply_markup,
            )
            if sent is not None:
                await self._save_screen_msg_id(chat_id, sent.message_id)
            return sent

    async def push_screen(
        self,
        *,
        chat_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> Message | None:
        """Pushes a background/cron interactive screen, retiring any prior active screen."""
        return await self.show_screen(
            chat_id=chat_id,
            text=text,
            reply_markup=reply_markup,
            force_new=True,
        )

    async def send_notice(
        self,
        *,
        chat_id: int,
        text: str,
    ) -> Message | None:
        """Sends a standalone non-interactive notification (no buttons, does not alter active screen)."""
        return await self._safe_send(chat_id=chat_id, text=text, reply_markup=None)

    def lexicon_for(self, lang: str | None) -> LexiconSchema:
        """Returns the typed LexiconSchema for an explicit language code."""
        return self._lexicon.get(lang)


class Responder:
    """Per-update presentation helper bound to the current user, language, and event."""

    def __init__(
        self,
        *,
        screen_manager: ScreenManager,
        chat_id: int,
        lang: str,
        known_screen_msg_id: int | None = None,
        source_callback: CallbackQuery | None = None,
    ) -> None:
        """Creates a Responder scoped to a single incoming Telegram update."""
        self._screen_manager = screen_manager
        self._chat_id = chat_id
        self._lang = lang
        self._known_screen_msg_id = known_screen_msg_id
        self._source_callback = source_callback

    @property
    def lang(self) -> str:
        """Returns the resolved language code for the current user."""
        return self._lang

    @property
    def l10n(self) -> LexiconSchema:
        """Returns the typed LexiconSchema for the current user's language."""
        return self._screen_manager.lexicon_for(self._lang)

    def l10n_for(self, lang: str) -> LexiconSchema:
        """Returns the typed LexiconSchema for an explicitly overridden language."""
        return self._screen_manager.lexicon_for(lang)

    async def show_screen(
        self,
        text: str,
        *,
        reply_markup: InlineKeyboardMarkup | None = None,
        force_new: bool = False,
    ) -> Message | None:
        """Renders the active bottom screen for the current chat."""
        sent = await self._screen_manager.show_screen(
            chat_id=self._chat_id,
            text=text,
            reply_markup=reply_markup,
            source_callback=self._source_callback,
            force_new=force_new,
            known_screen_msg_id=self._known_screen_msg_id,
        )
        if sent is not None:
            self._known_screen_msg_id = sent.message_id
        return sent

    async def send_to(
        self,
        *,
        chat_id: int,
        text: str,
    ) -> Message | None:
        """Sends a non-interactive notice to another chat (e.g. admin alert or peer notification)."""
        return await self._screen_manager.send_notice(chat_id=chat_id, text=text)

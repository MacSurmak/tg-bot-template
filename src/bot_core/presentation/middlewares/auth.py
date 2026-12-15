"""Outer authorization middleware enforcing open, whitelist, or invite_only policy.

Responsibility:
    Checks `data["user"]` hydrated by `UserContextMiddleware` against the configured
    `AuthMode`. Allows `/start inv_<token>` messages through so `common.py` can
    redeem single-use invite links, and rejects unauthorized updates loudly with
    localized error messages.

Invariants:
    - Zero database writes on authorized requests (unlike anti-pattern UPSERTs).
    - Runs strictly as `outer_middleware` BEFORE any router filters or handlers.

Dependencies:
    aiogram, loguru, bot_core.config.settings, bot_core.domain.enums,
    bot_core.domain.models, bot_core.presentation.messaging.screen_manager.

Extension Point:
    Extend `_is_invite_start` if additional public deep-link prefixes should bypass auth.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Final

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject, Update
from loguru import logger

from bot_core.config.settings import Settings
from bot_core.domain.enums import AuthMode
from bot_core.domain.models import User
from bot_core.presentation.messaging.screen_manager import Responder
from bot_core.presentation.middlewares.db import HandlerResult, MiddlewareData

INVITE_PAYLOAD_PREFIX: Final[str] = "inv_"
_DEEP_LINK_PARTS: Final[int] = 2


def _extract_inner_event(event: TelegramObject) -> Message | CallbackQuery | None:
    """Extracts the concrete Message or CallbackQuery from an Update."""
    if isinstance(event, Update):
        if isinstance(event.message, Message):
            return event.message
        if isinstance(event.callback_query, CallbackQuery):
            return event.callback_query
        return None
    if isinstance(event, Message):
        return event
    if isinstance(event, CallbackQuery):
        return event
    return None


def _is_invite_start(inner: Message | CallbackQuery | None) -> bool:
    """Returns True when the event is a `/start inv_<token>` activation command."""
    if not isinstance(inner, Message):
        return False
    text = inner.text
    if text is None:
        return False
    parts = text.strip().split(maxsplit=1)
    return (
        len(parts) == _DEEP_LINK_PARTS
        and parts[0].startswith("/start")
        and parts[1].startswith(INVITE_PAYLOAD_PREFIX)
    )


class AuthMiddleware(BaseMiddleware):
    """Enforces bot-wide access control policy (`open` | `whitelist` | `invite_only`)."""

    def __init__(self, settings: Settings) -> None:
        """Initializes middleware with validated Settings."""
        super().__init__()
        self._auth_mode = settings.telegram.auth_mode

    async def __call__(
        self,
        handler: Callable[[TelegramObject, MiddlewareData], Awaitable[HandlerResult]],
        event: TelegramObject,
        data: MiddlewareData,
    ) -> HandlerResult:
        """Permits authorized users and invite activations; blocks unauthorized traffic."""
        if self._auth_mode == AuthMode.OPEN:
            return await handler(event, data)

        raw_user = data.get("user")
        if not isinstance(raw_user, User):
            return await handler(event, data)

        if raw_user.is_admin or raw_user.is_authorized:
            return await handler(event, data)

        inner = _extract_inner_event(event)
        if self._auth_mode == AuthMode.INVITE_ONLY and _is_invite_start(inner):
            return await handler(event, data)

        logger.warning(
            "Unauthorized access blocked: telegram_id={}, username={}",
            raw_user.telegram_id,
            raw_user.username,
        )

        raw_responder = data.get("responder")
        if isinstance(raw_responder, Responder):
            if isinstance(inner, CallbackQuery):
                await inner.answer(
                    raw_responder.l10n.errors.access_denied_alert,
                    show_alert=True,
                )
            elif isinstance(inner, Message):
                await raw_responder.send_to(
                    chat_id=raw_user.telegram_id,
                    text=raw_responder.l10n.errors.access_denied,
                )
        return None

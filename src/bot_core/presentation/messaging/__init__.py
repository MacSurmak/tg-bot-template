"""Messaging primitives: ScreenManager, Responder, HTML-safe splitter, typing, and UTC time formatter.

Responsibility:
    Exposes the single canonical messaging gateway enforcing the single-active-screen
    UI invariant, Telegram API resilience, native typing indicator, and user-timezone
    display formatting.

Invariants:
    - All interactive bot screens must be rendered through `ScreenManager` / `Responder`.

Dependencies:
    bot_core.presentation.messaging.screen_manager, splitter, timefmt, typing.

Extension Point:
    Extend `ScreenManager` with media screen helpers (`show_photo_screen`) as needed.
"""

from __future__ import annotations

from typing import Final

from bot_core.presentation.messaging.screen_manager import Responder, ScreenManager
from bot_core.presentation.messaging.splitter import split_html_text
from bot_core.presentation.messaging.timefmt import format_user_dt
from bot_core.presentation.messaging.typing import typing_indicator

__all__: Final[tuple[str, ...]] = (
    "Responder",
    "ScreenManager",
    "format_user_dt",
    "split_html_text",
    "typing_indicator",
)

"""Messaging primitives: ScreenManager, Responder, and HTML-safe splitter.

Responsibility:
    Exposes the single canonical messaging gateway enforcing the single-active-screen
    UI invariant and Telegram API resilience.

Invariants:
    - All interactive bot screens must be rendered through `ScreenManager` / `Responder`.

Dependencies:
    bot_core.presentation.messaging.screen_manager, splitter.

Extension Point:
    Extend `ScreenManager` with media screen helpers (`show_photo_screen`) as needed.
"""

from bot_core.presentation.messaging.screen_manager import Responder, ScreenManager
from bot_core.presentation.messaging.splitter import split_html_text

__all__ = ["Responder", "ScreenManager", "split_html_text"]

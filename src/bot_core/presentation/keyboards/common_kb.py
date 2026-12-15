"""Core user navigation inline keyboard builders.

Responsibility:
    Builds the main menu, language selector, timezone selector, and back-to-main
    inline keyboards strictly from `LexiconSchema` and typed `CallbackData`.

Invariants:
    - Zero raw strings; every label is sourced from `LexiconSchema.common`
      (except standardized IANA timezone identifiers).

Dependencies:
    typing, aiogram.types, bot_core.lexicon.schema, bot_core.presentation.callbacks.

Extension Point:
    Add project-specific top-level feature buttons to `main_menu_kb`.
"""

from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot_core.lexicon.schema import LexiconSchema
from bot_core.presentation.callbacks import AdminCb, LangCb, MenuCb, TzCb

PRESET_TIMEZONES: Final[tuple[tuple[str, str], ...]] = (
    ("UTC", "Europe/Moscow"),
    ("Europe/London", "Europe/Berlin"),
    ("America/New_York", "America/Los_Angeles"),
    ("Asia/Dubai", "Asia/Tokyo"),
)


def main_menu_kb(l10n: LexiconSchema, *, is_admin: bool) -> InlineKeyboardMarkup:
    """Builds the main menu inline keyboard, optionally showing the admin button."""
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=l10n.common.btn_help,
                callback_data=MenuCb(action="help").pack(),
            ),
            InlineKeyboardButton(
                text=l10n.common.btn_lang,
                callback_data=MenuCb(action="lang").pack(),
            ),
        ],
        [
            InlineKeyboardButton(
                text=l10n.common.btn_tz,
                callback_data=MenuCb(action="tz").pack(),
            ),
        ],
    ]
    if is_admin:
        rows.append(
            [
                InlineKeyboardButton(
                    text=l10n.common.btn_admin,
                    callback_data=AdminCb(action="panel").pack(),
                ),
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def language_kb(l10n: LexiconSchema) -> InlineKeyboardMarkup:
    """Builds the RU/EN language selector keyboard with Back button."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=l10n.common.btn_lang_ru,
                    callback_data=LangCb(code="ru").pack(),
                ),
                InlineKeyboardButton(
                    text=l10n.common.btn_lang_en,
                    callback_data=LangCb(code="en").pack(),
                ),
            ],
            [
                InlineKeyboardButton(
                    text=l10n.common.btn_back_main,
                    callback_data=MenuCb(action="main").pack(),
                ),
            ],
        ]
    )


def timezone_kb(l10n: LexiconSchema) -> InlineKeyboardMarkup:
    """Builds preset IANA timezone buttons plus manual entry and Back button."""
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text=left, callback_data=TzCb(name=left).pack()),
            InlineKeyboardButton(text=right, callback_data=TzCb(name=right).pack()),
        ]
        for left, right in PRESET_TIMEZONES
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text=l10n.common.btn_tz_custom,
                callback_data=MenuCb(action="tz_custom").pack(),
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text=l10n.common.btn_back_main,
                callback_data=MenuCb(action="main").pack(),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def back_to_main_kb(l10n: LexiconSchema) -> InlineKeyboardMarkup:
    """Builds a single-button return keyboard to the main menu."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=l10n.common.btn_back_main,
                    callback_data=MenuCb(action="main").pack(),
                ),
            ]
        ]
    )

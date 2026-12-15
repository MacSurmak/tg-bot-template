"""Admin panel inline keyboard builders with integrated pagination.

Responsibility:
    Builds keyboards for the admin dashboard, paginated user management list,
    and two-step broadcast confirmation flow.

Invariants:
    - Uses `AdminCb` and `build_pagination_row` exclusively.

Dependencies:
    aiogram.types, bot_core.domain.models, bot_core.lexicon.schema,
    bot_core.presentation.callbacks, bot_core.presentation.keyboards.paginator.

Extension Point:
    Add domain admin actions (e.g. "Daily Hint", "Force Cron Run") to `admin_panel_kb`.
"""

from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot_core.domain.models import User
from bot_core.lexicon.schema import LexiconSchema
from bot_core.presentation.callbacks import AdminCb, MenuCb
from bot_core.presentation.keyboards.paginator import build_pagination_row

ADMIN_USERS_PAGE_SCOPE: Final[str] = "admin_users"


def admin_panel_kb(l10n: LexiconSchema) -> InlineKeyboardMarkup:
    """Builds the main admin dashboard inline keyboard."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=l10n.admin.btn_users,
                    callback_data=AdminCb(action="users", page=1).pack(),
                ),
                InlineKeyboardButton(
                    text=l10n.admin.btn_invite,
                    callback_data=AdminCb(action="invite").pack(),
                ),
            ],
            [
                InlineKeyboardButton(
                    text=l10n.admin.btn_broadcast,
                    callback_data=AdminCb(action="broadcast").pack(),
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


def admin_users_kb(
    l10n: LexiconSchema,
    *,
    users: list[User],
    page: int,
    total_pages: int,
) -> InlineKeyboardMarkup:
    """Builds the paginated user list allowing 1-click authorization toggle."""
    rows: list[list[InlineKeyboardButton]] = []
    for item in users:
        marker = "✅" if item.is_authorized else "⛔"
        label = f"{marker} {item.full_name} ({item.telegram_id})"
        rows.append(
            [
                InlineKeyboardButton(
                    text=label,
                    callback_data=AdminCb(
                        action="toggle_user",
                        page=page,
                        target_id=item.telegram_id,
                    ).pack(),
                )
            ]
        )

    nav_row = build_pagination_row(
        scope=ADMIN_USERS_PAGE_SCOPE,
        page=page,
        total_pages=total_pages,
    )
    if nav_row:
        rows.append(nav_row)

    rows.append(
        [
            InlineKeyboardButton(
                text=l10n.admin.btn_back_admin,
                callback_data=AdminCb(action="panel").pack(),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_cancel_kb(l10n: LexiconSchema) -> InlineKeyboardMarkup:
    """Builds a single Cancel button returning to the admin panel."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=l10n.common.btn_cancel,
                    callback_data=MenuCb(action="cancel").pack(),
                )
            ]
        ]
    )


def admin_broadcast_confirm_kb(l10n: LexiconSchema) -> InlineKeyboardMarkup:
    """Builds the Send / Cancel confirmation keyboard for broadcasts."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=l10n.admin.btn_confirm_send,
                    callback_data=AdminCb(action="broadcast_confirm").pack(),
                ),
                InlineKeyboardButton(
                    text=l10n.common.btn_cancel,
                    callback_data=MenuCb(action="cancel").pack(),
                ),
            ]
        ]
    )

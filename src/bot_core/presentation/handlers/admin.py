"""Administrator panel handlers: stats, paginated users, invites, and safe broadcast.

Responsibility:
    Provides an out-of-the-box admin dashboard guarded by `user.is_admin` (zero extra
    DB queries for auth check) with user access toggling, single-use invite link
    creation, and two-step confirmed broadcasts via `BroadcastService`.

Invariants:
    - Every entry point checks `user.is_admin` explicitly before executing.
    - All screens pass through `responder.show_screen(...)`.

Dependencies:
    html, math, aiogram, sqlalchemy, bot_core.application.broadcast,
    bot_core.config.settings, bot_core.domain.models,
    bot_core.infrastructure.db.repos, bot_core.presentation.*.

Extension Point:
    Add domain-specific admin tools (e.g. `/hint` for tomorrow's LLM context) here.
"""

from __future__ import annotations

import html
import math
from typing import Final

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot_core.application.broadcast import BroadcastService
from bot_core.config.settings import Settings
from bot_core.domain.models import User
from bot_core.infrastructure.db.repos.invite_repo import InviteRepository
from bot_core.infrastructure.db.repos.user_repo import UserRepository
from bot_core.presentation.callbacks import AdminCb, PageCb
from bot_core.presentation.keyboards.admin_kb import (
    ADMIN_USERS_PAGE_SCOPE,
    admin_broadcast_confirm_kb,
    admin_cancel_kb,
    admin_panel_kb,
    admin_users_kb,
)
from bot_core.presentation.messaging.screen_manager import Responder
from bot_core.presentation.middlewares.auth import INVITE_PAYLOAD_PREFIX
from bot_core.presentation.states import AdminBroadcastState

router: Final[Router] = Router(name="admin")
_USERS_PAGE_SIZE: Final[int] = 6


async def _render_admin_panel(
    *,
    session: AsyncSession,
    settings: Settings,
    responder: Responder,
    force_new: bool = False,
) -> None:
    """Loads aggregate user stats and renders the admin dashboard screen."""
    repo = UserRepository(session)
    stats = await repo.get_stats()
    text = responder.l10n.admin.panel_title.format(
        active_users=stats.active_users,
        total_users=stats.total_users,
        auth_mode=settings.telegram.auth_mode.value,
    )
    await responder.show_screen(
        text,
        reply_markup=admin_panel_kb(responder.l10n),
        force_new=force_new,
    )


async def _render_users_page(
    *,
    session: AsyncSession,
    responder: Responder,
    page: int,
    notice: str = "",
) -> None:
    """Renders a paginated page of registered users."""
    repo = UserRepository(session)
    users, total = await repo.list_page(page=page, page_size=_USERS_PAGE_SIZE)
    if total == 0:
        await responder.show_screen(
            responder.l10n.admin.users_empty,
            reply_markup=admin_panel_kb(responder.l10n),
        )
        return

    total_pages = max(1, math.ceil(total / _USERS_PAGE_SIZE))
    safe_page = min(max(1, page), total_pages)
    header = responder.l10n.admin.users_title.format(
        page=safe_page,
        total_pages=total_pages,
    )
    body = f"{notice}\n\n{header}" if notice else header
    await responder.show_screen(
        body,
        reply_markup=admin_users_kb(
            responder.l10n,
            users=users,
            page=safe_page,
            total_pages=total_pages,
        ),
    )


@router.message(Command("admin"))
async def cmd_admin(
    message: Message,
    *,
    session: AsyncSession,
    settings: Settings,
    user: User,
    responder: Responder,
    state: FSMContext,
) -> None:
    """Opens the admin dashboard if the caller is an administrator."""
    _ = message
    if not user.is_admin:
        await responder.send_to(
            chat_id=user.telegram_id,
            text=responder.l10n.errors.admin_only,
        )
        return
    await state.clear()
    await _render_admin_panel(
        session=session,
        settings=settings,
        responder=responder,
        force_new=True,
    )


@router.callback_query(AdminCb.filter(F.action == "panel"))
async def cb_admin_panel(
    callback: CallbackQuery,
    *,
    session: AsyncSession,
    settings: Settings,
    user: User,
    responder: Responder,
    state: FSMContext,
) -> None:
    """Opens or refreshes the admin dashboard in place."""
    if not user.is_admin:
        await callback.answer(responder.l10n.errors.admin_only, show_alert=True)
        return
    await state.clear()
    await _render_admin_panel(session=session, settings=settings, responder=responder)


@router.callback_query(AdminCb.filter(F.action == "users"))
async def cb_admin_users(
    callback: CallbackQuery,
    callback_data: AdminCb,
    session: AsyncSession,
    user: User,
    responder: Responder,
) -> None:
    """Displays the first/requested page of users."""
    if not user.is_admin:
        await callback.answer(responder.l10n.errors.admin_only, show_alert=True)
        return
    await _render_users_page(session=session, responder=responder, page=callback_data.page)


@router.callback_query(PageCb.filter(F.scope == ADMIN_USERS_PAGE_SCOPE))
async def cb_admin_users_page(
    callback: CallbackQuery,
    callback_data: PageCb,
    session: AsyncSession,
    user: User,
    responder: Responder,
) -> None:
    """Handles Paginator arrows for the admin users list."""
    if not user.is_admin:
        await callback.answer(responder.l10n.errors.admin_only, show_alert=True)
        return
    await _render_users_page(session=session, responder=responder, page=callback_data.page)


@router.callback_query(AdminCb.filter(F.action == "toggle_user"))
async def cb_toggle_user(
    callback: CallbackQuery,
    callback_data: AdminCb,
    session: AsyncSession,
    user: User,
    responder: Responder,
) -> None:
    """Toggles `is_authorized` for the selected user and refreshes the page."""
    if not user.is_admin:
        await callback.answer(responder.l10n.errors.admin_only, show_alert=True)
        return
    repo = UserRepository(session)
    target = await repo.get_by_telegram_id(callback_data.target_id)
    if target is None or target.is_admin:
        await _render_users_page(session=session, responder=responder, page=callback_data.page)
        return

    new_status = not target.is_authorized
    await repo.set_authorized(target.telegram_id, is_authorized=new_status)
    await session.commit()
    status_label = (
        responder.l10n.admin.status_active
        if new_status
        else responder.l10n.admin.status_blocked
    )
    notice = responder.l10n.admin.user_toggled.format(
        target_id=target.telegram_id,
        status=status_label,
    )
    await _render_users_page(
        session=session,
        responder=responder,
        page=callback_data.page,
        notice=notice,
    )


@router.callback_query(AdminCb.filter(F.action == "invite"))
async def cb_create_invite(
    callback: CallbackQuery,
    bot: Bot,
    session: AsyncSession,
    user: User,
    responder: Responder,
) -> None:
    """Generates a single-use deep-link invitation URL."""
    if not user.is_admin:
        await callback.answer(responder.l10n.errors.admin_only, show_alert=True)
        return
    invite_repo = InviteRepository(session)
    invite = await invite_repo.create(created_by=user.telegram_id)
    await session.commit()

    me = await bot.get_me()
    bot_username = me.username if me.username is not None else "bot"
    invite_url = f"https://t.me/{bot_username}?start={INVITE_PAYLOAD_PREFIX}{invite.token}"
    text = responder.l10n.admin.invite_created.format(invite_url=invite_url)
    await responder.show_screen(text, reply_markup=admin_panel_kb(responder.l10n))


@router.callback_query(AdminCb.filter(F.action == "broadcast"))
async def cb_start_broadcast(
    callback: CallbackQuery,
    user: User,
    responder: Responder,
    state: FSMContext,
) -> None:
    """Starts the two-step broadcast FSM flow."""
    if not user.is_admin:
        await callback.answer(responder.l10n.errors.admin_only, show_alert=True)
        return
    await state.set_state(AdminBroadcastState.waiting_text)
    await responder.show_screen(
        responder.l10n.admin.broadcast_prompt,
        reply_markup=admin_cancel_kb(responder.l10n),
    )


@router.message(AdminBroadcastState.waiting_text)
async def msg_broadcast_text(
    message: Message,
    session: AsyncSession,
    user: User,
    responder: Responder,
    state: FSMContext,
) -> None:
    """Captures broadcast text and shows a confirmation preview at the bottom."""
    if not user.is_admin:
        return
    if message.text is None:
        await responder.show_screen(
            responder.l10n.admin.broadcast_prompt,
            reply_markup=admin_cancel_kb(responder.l10n),
            force_new=True,
        )
        return
    await state.update_data(broadcast_text=message.text)
    await state.set_state(AdminBroadcastState.confirm)

    repo = UserRepository(session)
    stats = await repo.get_stats()
    preview = html.escape(message.text)
    text = responder.l10n.admin.broadcast_confirm.format(
        count=stats.active_users,
        preview=preview,
    )
    await responder.show_screen(
        text,
        reply_markup=admin_broadcast_confirm_kb(responder.l10n),
        force_new=True,
    )


@router.callback_query(
    AdminBroadcastState.confirm,
    AdminCb.filter(F.action == "broadcast_confirm"),
)
async def cb_confirm_broadcast(
    callback: CallbackQuery,
    user: User,
    responder: Responder,
    state: FSMContext,
    broadcast_service: BroadcastService,
) -> None:
    """Executes the confirmed broadcast via BroadcastService and shows summary."""
    if not user.is_admin:
        await callback.answer(responder.l10n.errors.admin_only, show_alert=True)
        return
    data = await state.get_data()
    raw_text = data.get("broadcast_text")
    await state.clear()
    if not isinstance(raw_text, str) or not raw_text:
        return

    report = await broadcast_service.run(raw_text)
    text = responder.l10n.admin.broadcast_done.format(
        sent=report.sent,
        blocked=report.blocked,
        failed=report.failed,
    )
    await responder.show_screen(text, reply_markup=admin_panel_kb(responder.l10n))

"""Outer middleware injecting one transactional AsyncSession per update.

Responsibility:
    Opens a single SQLAlchemy `AsyncSession` for the lifetime of an incoming
    Telegram update and injects it into `data["session"]`.

Invariants:
    - Registered FIRST in the `dp.update.outer_middleware` chain.
    - Guarantees session cleanup when the update completes or raises.

Dependencies:
    aiogram, sqlalchemy.

Extension Point:
    Do not embed business queries here; downstream middlewares and handlers
    reuse `data["session"]`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TypeAlias

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

MiddlewareData: TypeAlias = dict[str, object]


class DbSessionMiddleware(BaseMiddleware):
    """Provides a single AsyncSession per incoming update via `data['session']`."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Initializes the middleware with the application's async_sessionmaker."""
        super().__init__()
        self._session_factory = session_factory

    async def __call__(
        self,
        handler: Callable[[TelegramObject, MiddlewareData], Awaitable[object]],
        event: TelegramObject,
        data: MiddlewareData,
    ) -> object:
        """Opens an AsyncSession, injects it into `data`, and delegates to the next step."""
        async with self._session_factory() as session:
            data["session"] = session
            return await handler(event, data)

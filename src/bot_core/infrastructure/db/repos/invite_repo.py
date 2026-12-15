"""Repository for single-use deep-link invitation tokens.

Responsibility:
    Creates cryptographically random invite tokens and atomically redeems them
    when an invited user launches `/start inv_<token>`.

Invariants:
    - Tokens are generated using `secrets.token_urlsafe(16)`.
    - Redemption checks `is_used IS FALSE` inside the active transaction to prevent
      double redemption.

Dependencies:
    secrets, datetime, sqlalchemy, bot_core.domain.models.

Extension Point:
    Extend with expiration timestamps or role-scoped invites if needed.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot_core.domain.models import Invite


class InviteRepository:
    """SQLAlchemy async repository for the `invites` table."""

    def __init__(self, session: AsyncSession) -> None:
        """Binds the repository to an active AsyncSession."""
        self._session = session

    async def create(self, *, created_by: int) -> Invite:
        """Generates and persists a new single-use invitation token."""
        invite = Invite(
            token=secrets.token_urlsafe(16),
            created_by=created_by,
            is_used=False,
        )
        self._session.add(invite)
        await self._session.flush()
        return invite

    async def redeem(self, *, token: str, user_id: int) -> bool:
        """Marks an unused invite as redeemed by `user_id`.

        Returns:
            True if the token existed and was unused; False otherwise.
        """
        stmt = select(Invite).where(
            Invite.token == token,
            Invite.is_used.is_(False),
        )
        invite = await self._session.scalar(stmt)
        if invite is None:
            return False
        invite.is_used = True
        invite.used_by_user_id = user_id
        invite.used_at = datetime.now(tz=UTC)
        await self._session.flush()
        return True

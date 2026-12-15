"""Timezone-aware SQLAlchemy TypeDecorator (UTC in DB, target timezone in Python).

Responsibility:
    Guarantees that all timestamps persisted via AwareDateTime are normalized to UTC
    in storage and returned as timezone-aware datetimes in the configured timezone.

Invariants:
    - Rejects silent timezone drift: naive datetimes are explicitly attached to the
      configured local timezone before UTC conversion.
    - Works identically on PostgreSQL (TIMESTAMPTZ) and SQLite.

Dependencies:
    sqlalchemy, zoneinfo.

Extension Point:
    Use `AwareDateTime(target_tz="Europe/Moscow")` on any schedule or event column.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import DateTime, Dialect, TypeDecorator


class AwareDateTime(TypeDecorator[datetime]):
    """Stores timezone-aware datetimes in UTC and hydrates them in `target_tz`."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def __init__(self, *, target_tz: str = "UTC") -> None:
        """Initializes the type decorator with the target Python timezone."""
        super().__init__()
        self._target_tz = ZoneInfo(target_tz)

    def process_bind_param(
        self,
        value: datetime | None,
        dialect: Dialect,
    ) -> datetime | None:
        """Normalizes Python datetime to UTC before writing to the database."""
        if value is None:
            return None
        localized = value.replace(tzinfo=self._target_tz) if value.tzinfo is None else value
        return localized.astimezone(UTC)

    def process_result_value(
        self,
        value: datetime | None,
        dialect: Dialect,
    ) -> datetime | None:
        """Converts UTC database timestamp to `target_tz` upon hydration."""
        if value is None:
            return None
        utc_dt = value.replace(tzinfo=UTC) if value.tzinfo is None else value
        return utc_dt.astimezone(self._target_tz)

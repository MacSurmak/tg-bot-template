"""Database infrastructure exports.

Responsibility:
    Exposes DeclarativeBase, AwareDateTime, DatabaseManager, and core repositories.

Invariants:
    - All database access is strictly asynchronous via SQLAlchemy 2.x AsyncSession.

Dependencies:
    sqlalchemy, bot_core.infrastructure.db.*.

Extension Point:
    Export new repository classes here as domain tables grow.
"""

from bot_core.domain.base import Base, TimestampMixin
from bot_core.infrastructure.db.engine import DatabaseManager
from bot_core.infrastructure.db.types import AwareDateTime

__all__ = ["AwareDateTime", "Base", "DatabaseManager", "TimestampMixin"]

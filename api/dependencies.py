from datetime import datetime, timezone
from functools import lru_cache

from core.effectiveness_repository import (
    EffectivenessSnapshot,
    SQLiteEffectivenessRepository,
)
from core.repository import RepositorySnapshot, SQLiteRepository

from api.config import settings


@lru_cache
def get_repository() -> SQLiteRepository:
    return SQLiteRepository(settings.db_path)


def get_snapshot() -> RepositorySnapshot:
    """Свежий снимок на каждый запрос — единый snapshot для всех метрик."""
    return get_repository().read_snapshot(
        calculated_at=datetime.now(timezone.utc)
    )


@lru_cache
def get_effectiveness_repository() -> SQLiteEffectivenessRepository:
    return SQLiteEffectivenessRepository(settings.db_path)


def get_effectiveness_snapshot() -> EffectivenessSnapshot:
    return get_effectiveness_repository().read_snapshot()


def get_settings():
    return settings
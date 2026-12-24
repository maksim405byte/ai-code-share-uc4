from datetime import datetime, timezone
from functools import lru_cache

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


def get_settings():
    return settings
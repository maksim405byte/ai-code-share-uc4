"""Версия контракта, пути по умолчанию и допустимые статусы FR-4."""

from pathlib import Path

CONTRACT_VERSION = "1.1.0"

# Служебный актор для MR без автора или с автором, которого нет в users (бизнес-правило 5)
UNKNOWN_AUTHOR_ID = 0
UNKNOWN_AUTHOR_USERNAME = "unknown-author"
UNKNOWN_AUTHOR_NAME = "Автор не указан"

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = ROOT / "data" / "raw" / "dataset_case_effectiveness_2.json"
DEFAULT_DB = ROOT / "data" / "ai_share.db"
DEFAULT_DQ_REPORT = ROOT / "data" / "dq_report.json"

# Допустимые статусы pipeline (FR-4, E6–E8).
# TODO(У1/У2, matvey08): не согласовано, как running, pending, skipped, canceled и
# unknown преобразуются для расчётного ядра (E6–E8). ETL пока сохраняет статус как
# есть и не относит эти значения ни к success, ни к failed.
PIPELINE_STATUSES = frozenset(
    {"success", "failed", "canceled", "skipped", "running", "pending", "manual", "unknown"}
)

# Допустимые статусы проверки (lint/tests/sast). not_configured и missing —
# это отсутствие результата, а не failed (см. контракт, раздел FR-4).
CHECK_STATUSES = frozenset(
    {
        "success",
        "failed",
        "not_configured",
        "missing",
        "skipped",
        "canceled",
        "running",
        "pending",
        "unknown",
    }
)

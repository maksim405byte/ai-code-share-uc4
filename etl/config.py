"""Версия контракта, пути по умолчанию и допустимые статусы FR-4."""

from pathlib import Path

CONTRACT_VERSION = "1.1.0"

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = ROOT / "data" / "raw" / "dataset_case_effectiveness_2.json"
DEFAULT_DB = ROOT / "data" / "ai_share.db"
DEFAULT_DQ_REPORT = ROOT / "data" / "dq_report.json"

# Допустимые статусы pipeline (FR-4, E6–E8).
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

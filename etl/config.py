"""Версия контракта и пути по умолчанию."""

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

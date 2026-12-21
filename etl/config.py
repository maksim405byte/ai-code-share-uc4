"""Версия контракта и пути по умолчанию."""

from pathlib import Path

CONTRACT_VERSION = "1.0.0"

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = ROOT / "data" / "raw" / "dataset_case_effectiveness_2.json"
DEFAULT_DB = ROOT / "data" / "ai_share.db"
DEFAULT_DQ_REPORT = ROOT / "data" / "dq_report.json"

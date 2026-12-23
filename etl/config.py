from __future__ import annotations

import os
from pathlib import Path

CONTRACT_VERSION = "1.1.0"

REPO_ROOT = Path(__file__).resolve().parent.parent
ETL_DIR = Path(__file__).resolve().parent

# data/raw/ is strictly read-only per repository rules.
DEFAULT_INPUT_PATH = Path(
    os.getenv(
        "UC4_INPUT_PATH",
        str(REPO_ROOT / "data" / "raw" / "dataset_case_effectiveness_2.json"),
    )
)
DEFAULT_DB_PATH = Path(
    os.getenv(
        "UC4_DB_PATH",
        str(REPO_ROOT / "data" / "processed" / "ai_code_share.sqlite"),
    )
)
SCHEMA_PATH = ETL_DIR / "schema.sql"

ALLOWED_ACTOR_TYPES = frozenset({"human", "ai_agent", "unknown"})
ALLOWED_MR_STATES = frozenset({"merged", "opened", "closed"})
ALLOWED_PIPELINE_STATUSES = frozenset(
    {"success", "failed", "canceled", "skipped", "running", "pending", "unknown"}
)
NO_RELEASE_LABELS = frozenset({"", "без релиза", "no release", "none", "null"})

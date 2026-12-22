"""Сквозной путь: JSON -> ETL -> SQLite -> core.repository -> модели ядра."""

import json
from pathlib import Path

from core.repository import SQLiteRepository
from etl.load import load


def read_models(db_path: Path):
    """Читает базу тем же кодом, что и продукт."""
    snapshot = SQLiteRepository(db_path).read_snapshot()
    return list(snapshot.mrs), list(snapshot.file_changes), list(snapshot.releases)


def run_pipeline(data: dict, workdir: Path, db_name: str = "uc4.db"):
    source = workdir / "source.json"
    source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    load(source, workdir / db_name, workdir / "dq.json")
    return read_models(workdir / db_name)

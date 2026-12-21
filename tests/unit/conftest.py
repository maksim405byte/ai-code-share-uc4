import json
from pathlib import Path

import pytest

from etl import db
from etl.load import load

MINI = Path(__file__).resolve().parents[1] / "fixtures" / "mini.json"


@pytest.fixture
def mini() -> dict:
    """Свежая копия мини-датасета, которую тест может менять."""
    return json.loads(MINI.read_text(encoding="utf-8"))


@pytest.fixture
def db_path(tmp_path) -> Path:
    return tmp_path / "test.db"


@pytest.fixture
def run_load(tmp_path, db_path):
    def run(data: dict, reload: bool = False) -> dict:
        source = tmp_path / "source.json"
        source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return load(source, db_path, tmp_path / "dq_report.json", reload=reload)

    return run


@pytest.fixture
def query(db_path):
    def run(sql: str, *params) -> list[tuple]:
        conn = db.connect(db_path)
        try:
            return [tuple(row) for row in conn.execute(sql, params)]
        finally:
            conn.close()

    return run


@pytest.fixture
def dump(query):
    """Содержимое таблиц для сравнения состояний БД."""

    def run(*tables: str) -> dict:
        tables = tables or (
            "actors",
            "projects",
            "releases",
            "merge_requests",
            "mr_changes",
            "actor_classification_log",
            "meta",
        )
        return {t: sorted(query(f"SELECT * FROM {t}"), key=repr) for t in tables}

    return run

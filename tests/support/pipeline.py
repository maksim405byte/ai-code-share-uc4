"""Сквозной путь: JSON -> ETL -> SQLite -> модели ядра.

ВРЕМЕННЫЙ адаптер: в репозитории пока нет кода, который читает БД и передаёт данные в core.
Когда У3 напишет его в api/, замените тело read_models на вызов настоящего загрузчика,
иначе тесты будут проверять этот файл, а не продукт.
"""

import json
from datetime import datetime
from pathlib import Path

from core.models import NormalizedFileChange, NormalizedMR, NormalizedRelease
from etl import db
from etl.load import load


def read_models(db_path: Path):
    conn = db.connect(db_path)
    try:
        mrs = [
            NormalizedMR(
                project_id=r["project_id"], iid=r["mr_iid"], mr_id=r["mr_id"], state=r["state"],
                added_lines=r["added_lines"], removed_lines=r["removed_lines"],
                actor_type=r["actor_type"], release_tag=r["release_tag"],
                group_path=r["group_path"], author_id=r["author_id"],
                author_name=r["author_name"], role=r["role"], title=r["title"],
                merged_at=datetime.fromisoformat(r["merged_at"]) if r["merged_at"] else None,
            )
            for r in conn.execute("SELECT * FROM v_mr_lines")
        ]
        changes = [
            NormalizedFileChange(
                project_id=r["project_id"], iid=r["mr_iid"], file_path=r["file_path"],
                added_lines=r["added_lines"], removed_lines=r["removed_lines"],
            )
            for r in conn.execute("SELECT * FROM v_file_changes")
        ]
        releases = [
            NormalizedRelease(r["tag"], datetime.fromisoformat(r["released_at"]))
            for r in conn.execute("SELECT * FROM releases")
        ]
    finally:
        conn.close()
    return mrs, changes, releases


def run_pipeline(data: dict, workdir: Path, db_name: str = "uc4.db"):
    source = workdir / "source.json"
    source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    load(source, workdir / db_name, workdir / "dq.json")
    return read_models(workdir / db_name)

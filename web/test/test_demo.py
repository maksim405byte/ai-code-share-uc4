"""Сверка демо с ядром на чистой базе из командного датасета."""

import json
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from core.metrics import compute_share
from core.reports import build_trend
from core.repository import SQLiteRepository
from core.scopes import ScopeParams
from etl.load import load

DEMO = Path(__file__).resolve().parents[1] / "public" / "demo"


def read(name):
    return json.loads((DEMO / f"{name}.json").read_text(encoding="utf-8"))


class DemoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.db"
            load(db_path=path, report_path=None)
            cls.source = SQLiteRepository(path).read_snapshot(
                calculated_at=datetime.now(timezone.utc)
            )
            with closing(sqlite3.connect(path)) as db:
                cls.projects = dict(db.execute("SELECT project_id, path FROM projects"))
                cls.users = dict(db.execute("SELECT author_id, author_username FROM v_mr_lines"))
                db.row_factory = sqlite3.Row
                cls.rows = [dict(row) for row in db.execute("""
                    SELECT project_id, mr_iid AS iid, actor_type, author_id, role,
                           file_path, file_ext AS extension, added_lines,
                           changed_lines AS churn_lines, state, release_tag
                    FROM v_file_changes
                """)]
        cls.mrs = {(m.project_id, m.iid): m for m in cls.source.mrs}
        cls.authors = {m.author_id: m for m in cls.source.mrs}

    def test_trend_and_sources(self):
        trend = build_trend(self.source.mrs, self.source.releases, context=self.source.context)
        self.assertEqual(read("trend"), trend["points"])
        fields = ("metric_version", "contract_version", "dataset_sha256")
        # TODO(У4, согласовать с У1/matvey08): демо-метаданные web/public/demo/meta.json
        # сняты с контрактом 1.0.0, а ETL отдаёт 1.1.0. Файл — артефакт У4, поэтому здесь
        # он не перезаписывается: нужно обновить demo/meta.json до contract_version 1.1.0.
        self.assertEqual(read("meta"), {k: trend["meta"][k] for k in fields})
        self.assertCountEqual(read("rows"), self.rows)

    def display_group(self, dimension, group):
        key = group["key"]
        fields = ("key", "churn_lines", "added_lines", "mr_count", "share_of_slice")
        result = {k: group[k] for k in fields}
        result["ai"] = group["categories"]["ai_agent"]["share"]
        if dimension == "project":
            result["label"] = self.projects[key]
        elif dimension == "author":
            author = self.authors[key]
            result.update(label=self.users[key], role=author.role, actor_type=author.actor_type)
        elif dimension == "mr":
            mr = self.mrs[key["project_id"], key["iid"]]
            result.update(label=mr.title, author=self.users[mr.author_id], actor_type=mr.actor_type)
        return result

    def test_slices(self):
        tags = ["all", "unreleased", *(r.tag for r in self.source.releases)]
        measures = {"M1": "churn", "M2": "added", "M3": "mr_count"}
        expected = {"trend", "rows", "meta"}
        for tag in tags:
            for coverage in (["merged", "all"] if tag == "all" else ["merged"]):
                scope = ScopeParams(
                    coverage=coverage, release_tags=None if tag == "all" else (tag,)
                )
                for metric, measure in measures.items():
                    name = f"{tag}-{coverage}-{measure}"
                    expected.add(name)
                    with self.subTest(snapshot=name):
                        self.check_slice(read(name), scope, metric)
        self.assertEqual({p.stem for p in DEMO.glob("*.json")}, expected)

    def check_slice(self, data, scope, metric):
        dimensions = ["project", "author", "role", "mr"]
        if metric != "M3":
            dimensions.extend(["file", "extension"])
        self.assertEqual(set(data), {"totals", *dimensions})
        for dimension in dimensions:
            report = compute_share(
                self.source.mrs, scope=scope, metric=metric, group_by=dimension,
                file_changes=self.source.file_changes,
            )
            self.assertEqual(data["totals"], report["totals"])
            groups = [self.display_group(dimension, g) for g in report["groups"]]
            self.assertEqual(data[dimension], groups, dimension)

"""Собирает tests/golden/expected_v1.json независимым эталоном (без etl/ и core/).

Запуск из корня репозитория: py -m tests.golden.build_expected
"""

import hashlib
import json
from collections import defaultdict
from pathlib import Path, PurePosixPath

from tests.support import reference as ref

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "data" / "raw" / "dataset_case_effectiveness_2.json"
TARGET = Path(__file__).with_name("expected_v1.json")


def cell(amounts):
    percent = ref.shares(amounts)
    return {
        "lines_or_mr": amounts,
        "share": {k: None if v is None else round(v, 4) for k, v in percent.items()},
    }


def groups(data, coverage, metric):
    """Разбивки по проектам, авторам и расширениям. Ключи записаны строками."""
    mrs = {m["iid"]: m for m in data["merge_requests"]
           if coverage == "all" or m["state"] == "merged"}
    types = {u["id"]: ref.actor_type(u) for u in data["users"]}
    result = {name: defaultdict(lambda: dict.fromkeys(ref.CATEGORIES, 0))
              for name in ("project", "author", "extension")}
    for diff in data["diffs"]:
        mr = mrs.get(diff["mr_iid"])
        if mr is None:
            continue
        keys = {
            "project": str(mr["project_id"]),
            "author": str(mr["author"]["id"]),
            "extension": PurePosixPath(diff["file_path"]).suffix[1:].lower(),
        }
        amount = diff["added_lines"] + (diff["removed_lines"] if metric == "M1" else 0)
        for name, key in keys.items():
            result[name][key][types[mr["author"]["id"]]] += amount
    return {name: {k: cell(v) for k, v in sorted(found.items())}
            for name, found in result.items()}


def files(data, coverage):
    """M4: сколько разных файлов затронула каждая категория."""
    types = {u["id"]: ref.actor_type(u) for u in data["users"]}
    owners = {m["iid"]: (m["project_id"], types[m["author"]["id"]])
              for m in data["merge_requests"] if coverage == "all" or m["state"] == "merged"}
    touched = defaultdict(set)
    for diff in data["diffs"]:
        if diff["mr_iid"] in owners and diff["added_lines"] + diff["removed_lines"] > 0:
            project, actor = owners[diff["mr_iid"]]
            touched[project, diff["file_path"]].add(actor)
    return {
        "total": len(touched),
        "mixed": sum(len(a) > 1 for a in touched.values()),
        **{c: sum(c in a for a in touched.values()) for c in ref.CATEGORIES},
    }


def build(source=SOURCE):
    raw = Path(source).read_bytes()
    data = json.loads(raw.decode("utf-8-sig"))
    rows = ref.mr_rows(data)
    result = {
        "version": 1,
        # Переносы строк нормализованы, чтобы хэш совпадал на Windows и Linux.
        "source_sha256_lf": hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest(),
        "coverage": {},
    }
    for coverage in ("merged", "all"):
        result["coverage"][coverage] = {
            "files": files(data, coverage),
            "metrics": {
                metric: {
                    "releases": {
                        release or "total": cell(ref.totals(rows, metric, release, coverage))
                        for release in ref.slices(data)
                    },
                    **({} if metric == "M3" else groups(data, coverage, metric)),
                }
                for metric in ("M1", "M2", "M3")
            },
        }
    return result


if __name__ == "__main__":
    TARGET.write_text(json.dumps(build(), ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8", newline="\n")
    print("Записано:", TARGET)

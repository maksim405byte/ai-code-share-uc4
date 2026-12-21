"""Проверки качества исходных данных с отчётом в JSON.

Проверки выполняются до записи в БД: так они видят дубли и отрицательные
значения, которые ограничения SQLite просто не пропустили бы.

Запуск: python -m etl.dq_checks [--source ...] [--report ...]
"""

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path

from pydantic import ValidationError

from etl.classify import classify
from etl.config import CONTRACT_VERSION, DEFAULT_DQ_REPORT, DEFAULT_SOURCE
from etl.models import Dataset, MergeRequest

MAX_LISTED = 50  # в отчёт попадают первые N нарушений, violation_count содержит все
# значения параметра «релиз» в расчётном ядре, тегом релиза быть не могут
RESERVED_TAGS = ("unreleased", "all")


def _mr(mr: MergeRequest) -> str:
    return f"MR project_id={mr.project_id} iid={mr.iid}"


def _duplicates(label: str, keys: Iterable[object]) -> list[str]:
    return [f"{label}={key!r}: {n} записи" for key, n in Counter(keys).items() if n > 1]


def _diff_paths(data: Dataset) -> dict[int, list[str]]:
    paths: dict[int, list[str]] = defaultdict(list)
    for diff in data.diffs:
        paths[diff.mr_iid].append(diff.file_path)
    return paths


def unique_reference_keys(data: Dataset) -> list[str]:
    return [
        *_duplicates("users.id", (u.id for u in data.users)),
        *_duplicates("users.username", (u.username for u in data.users)),
        *_duplicates("projects.id", (p.id for p in data.projects)),
        *_duplicates("releases.id", (r.id for r in data.releases)),
        *_duplicates("releases.tag", (r.tag for r in data.releases)),
        *_duplicates("merge_requests.id", (m.id for m in data.merge_requests)),
    ]


def mr_key_unique(data: Dataset) -> list[str]:
    return _duplicates("(project_id, iid)", ((m.project_id, m.iid) for m in data.merge_requests))


def mr_iid_unique(data: Dataset) -> list[str]:
    return _duplicates("iid", (m.iid for m in data.merge_requests))


def diff_mr_exists(data: Dataset) -> list[str]:
    known = {m.iid for m in data.merge_requests}
    return [f"diff mr_iid={d.mr_iid} {d.file_path}" for d in data.diffs if d.mr_iid not in known]


def mr_has_diff(data: Dataset) -> list[str]:
    paths = _diff_paths(data)
    return [_mr(m) for m in data.merge_requests if m.iid not in paths]


def diff_pair_unique(data: Dataset) -> list[str]:
    return _duplicates("(mr_iid, file_path)", ((d.mr_iid, d.file_path) for d in data.diffs))


def diff_lines_non_negative(data: Dataset) -> list[str]:
    return [
        f"diff mr_iid={d.mr_iid} {d.file_path}: +{d.added_lines} -{d.removed_lines}"
        for d in data.diffs
        if d.added_lines < 0 or d.removed_lines < 0
    ]


def mr_files_match_diffs(data: Dataset) -> list[str]:
    paths = _diff_paths(data)
    return [
        f"{_mr(m)}: files={sorted(m.files)}, diffs={sorted(paths.get(m.iid, []))}"
        for m in data.merge_requests
        if set(m.files) != set(paths.get(m.iid, []))
    ]


def mr_author_exists(data: Dataset) -> list[str]:
    known = {u.id for u in data.users}
    return [
        f"{_mr(m)}: author.id={m.author.id}"
        for m in data.merge_requests
        if m.author.id not in known
    ]


def project_refs_exist(data: Dataset) -> list[str]:
    known = {p.id for p in data.projects}
    return [
        *(
            f"{_mr(m)}: project_id={m.project_id}"
            for m in data.merge_requests
            if m.project_id not in known
        ),
        *(
            f"release {r.tag}: project_id={r.project_id}"
            for r in data.releases
            if r.project_id not in known
        ),
        *(
            f"project {p.id}: parent_id={p.parent_id}"
            for p in data.projects
            if p.parent_id is not None and p.parent_id not in known
        ),
    ]


def mr_release_exists(data: Dataset) -> list[str]:
    known = {r.tag for r in data.releases}
    return [
        f"{_mr(m)}: release_tag={m.release_tag}"
        for m in data.merge_requests
        if m.release_tag is not None and m.release_tag not in known
    ]


def release_tag_not_reserved(data: Dataset) -> list[str]:
    return [
        f"release id={r.id}: tag={r.tag!r} зарезервирован"
        for r in data.releases
        if r.tag.strip().casefold() in RESERVED_TAGS
    ]


def release_tag_only_merged(data: Dataset) -> list[str]:
    return [
        f"{_mr(m)}: state={m.state}, release_tag={m.release_tag}"
        for m in data.merge_requests
        if m.release_tag is not None and m.state != "merged"
    ]


def merged_at_matches_state(data: Dataset) -> list[str]:
    return [
        f"{_mr(m)}: state={m.state}, merged_at={m.merged_at}"
        for m in data.merge_requests
        if (m.state == "merged") != (m.merged_at is not None)
    ]


def merged_not_after_release(data: Dataset) -> list[str]:
    released = {r.tag: r.released_at for r in data.releases}
    return [
        f"{_mr(m)}: merged_at={m.merged_at} позже релиза {m.release_tag}"
        for m in data.merge_requests
        if m.merged_at and m.release_tag in released and m.merged_at > released[m.release_tag]
    ]


CHECKS: list[tuple[Callable[[Dataset], list[str]], str]] = [
    (unique_reference_keys, "Ключи справочников и id MR уникальны"),
    (mr_key_unique, "Пара (project_id, iid) уникальна"),
    (mr_iid_unique, "iid уникален (diffs связаны с MR только по mr_iid)"),
    (diff_mr_exists, "Каждый diff ссылается на существующий MR"),
    (mr_has_diff, "У каждого MR есть diff"),
    (diff_pair_unique, "Пары (mr_iid, file_path) без дублей"),
    (diff_lines_non_negative, "Число строк не отрицательное"),
    (mr_files_match_diffs, "Список files MR совпадает с путями в diff"),
    (mr_author_exists, "Автор каждого MR существует"),
    (project_refs_exist, "Ссылки на проекты существуют"),
    (mr_release_exists, "Релиз каждого MR существует"),
    (release_tag_not_reserved, "Тег релиза не равен unreleased или all"),
    (release_tag_only_merged, "MR с release_tag имеют статус merged"),
    (merged_at_matches_state, "merged_at заполнен только у merged"),
    (merged_not_after_release, "merged_at не позже released_at"),
]


def _result(check_id: str, description: str, violations: list[str]) -> dict:
    return {
        "id": check_id,
        "description": description,
        "status": "failed" if violations else "passed",
        "violation_count": len(violations),
        "violations": violations[:MAX_LISTED],
    }


def _info(data: Dataset) -> dict:
    """Справочные наблюдения, не являются ошибками."""
    merged = {m.iid for m in data.merge_requests if m.state == "merged"}
    return {
        "unknown_actors": sorted(
            u.username for u in data.users if classify(u.actor_type)[0] == "unknown"
        ),
        "merged_without_release": sum(
            1 for m in data.merge_requests if m.state == "merged" and m.release_tag is None
        ),
        "merged_changed_lines": sum(
            d.added_lines + d.removed_lines for d in data.diffs if d.mr_iid in merged
        ),
    }


def check_source(raw: bytes, source_name: str) -> tuple[Dataset | None, dict]:
    """Разобрать и проверить файл. Отчёт детерминирован: один вход даёт один отчёт."""
    data: Dataset | None = None
    schema_errors: list[str] = []
    try:
        data = Dataset.model_validate_json(raw)
    except ValidationError as error:
        schema_errors = [
            f"{'.'.join(map(str, item['loc'])) or '<файл>'}: {item['msg']}"
            for item in error.errors()
        ]

    checks = [_result("schema_valid", "Поля и типы соответствуют контракту", schema_errors)]
    if data is not None:
        checks += [_result(check.__name__, text, check(data)) for check, text in CHECKS]

    error_count = sum(check["violation_count"] for check in checks)
    report = {
        "contract_version": CONTRACT_VERSION,
        "source_file": source_name,
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "status": "failed" if error_count else "passed",
        "error_count": error_count,
    }
    if data is not None:
        report["records"] = {name: len(getattr(data, name)) for name in Dataset.model_fields}
        report["info"] = _info(data)
    report["checks"] = checks
    return data, report


def write_report(report: dict, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def format_failures(report: dict) -> str:
    lines = [f"Проверки качества не пройдены, нарушений: {report['error_count']}"]
    for check in report["checks"]:
        if check["violation_count"]:
            lines.append(f"  {check['id']} ({check['violation_count']}): {check['description']}")
            lines.extend(f"    - {violation}" for violation in check["violations"][:5])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Проверки качества данных")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--report", type=Path, default=DEFAULT_DQ_REPORT)
    args = parser.parse_args(argv)

    if not args.source.is_file():
        print(f"Нет файла с данными: {args.source}", file=sys.stderr)
        return 2

    _, report = check_source(args.source.read_bytes(), args.source.name)
    write_report(report, args.report)
    if report["status"] == "failed":
        print(format_failures(report), file=sys.stderr)
        return 1
    print(f"Проверки пройдены ({len(report['checks'])}), отчёт: {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

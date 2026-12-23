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
from etl.config import (
    CHECK_STATUSES,
    CONTRACT_VERSION,
    DEFAULT_DQ_REPORT,
    DEFAULT_SOURCE,
    PIPELINE_STATUSES,
    UNKNOWN_AUTHOR_ID,
    UNKNOWN_AUTHOR_USERNAME,
)
from etl.models import Dataset, Discussion, MergeRequest

MAX_LISTED = 50  # в отчёт попадают первые N нарушений, violation_count содержит все
# значения параметра «релиз» в расчётном ядре, тегом релиза быть не могут
RESERVED_TAGS = ("unreleased", "all")
ERROR, WARNING = "error", "warning"  # ошибка отменяет загрузку, предупреждение нет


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


def mr_author_known(data: Dataset) -> list[str]:
    """Автор не указан или не найден: по правилу 5 ТЗ такой MR относится к «неизвестно»."""
    known = {u.id for u in data.users}
    violations = []
    for m in data.merge_requests:
        if m.author_id is None:
            violations.append(f"{_mr(m)}: автор не указан")
        elif m.author_id not in known:
            violations.append(f"{_mr(m)}: author.id={m.author_id} нет в users")
    return violations


def actor_reserved_values(data: Dataset) -> list[str]:
    return [
        f"user id={u.id} username={u.username!r}: значения зарезервированы для служебного актора"
        for u in data.users
        if u.id <= UNKNOWN_AUTHOR_ID or u.username == UNKNOWN_AUTHOR_USERNAME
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


def _mr_label(data: Dataset, mr_iid: int) -> str:
    for m in data.merge_requests:
        if m.iid == mr_iid:
            return _mr(m)
    return f"MR iid={mr_iid}"


def _notes(data: Dataset) -> Iterable[tuple[Discussion, object]]:
    for discussion in data.discussions:
        for note in discussion.notes:
            yield discussion, note


def discussion_id_unique(data: Dataset) -> list[str]:
    return _duplicates("discussions.id", (d.id for d in data.discussions))


def discussion_mr_exists(data: Dataset) -> list[str]:
    known = {m.iid for m in data.merge_requests}
    return [
        f"discussion {d.id}: mr_iid={d.mr_iid}" for d in data.discussions if d.mr_iid not in known
    ]


def discussion_has_notes(data: Dataset) -> list[str]:
    return [f"discussion {d.id}: 0 комментариев" for d in data.discussions if not d.notes]


def note_id_unique(data: Dataset) -> list[str]:
    return _duplicates("notes.id", (note.id for _, note in _notes(data)))


def note_author_exists(data: Dataset) -> list[str]:
    known = {u.id for u in data.users}
    violations = []
    for d, note in _notes(data):
        if note.author.id is None:
            violations.append(f"discussion {d.id} note {note.id}: автор не указан")
        elif note.author.id not in known:
            violations.append(f"discussion {d.id} note {note.id}: author.id={note.author.id}")
    return violations


def resolved_by_exists(data: Dataset) -> list[str]:
    known = {u.id for u in data.users}
    return [
        f"discussion {d.id} note {note.id}: resolved_by.id={note.resolved_by.id}"
        for d, note in _notes(data)
        if note.resolved_by is not None
        and note.resolved_by.id is not None
        and note.resolved_by.id not in known
    ]


def resolved_by_consistency(data: Dataset) -> list[str]:
    """Неоднозначные сочетания resolved/resolved_by/resolvable/system.

    Это предупреждение, а не ошибка: запись сохраняется как есть, а ядро
    трактует неизвестное разрешение как неподтверждённое.
    """
    violations: list[str] = []
    for d, note in _notes(data):
        prefix = f"discussion {d.id} note {note.id}"
        resolved_by_id = note.resolved_by.id if note.resolved_by is not None else None
        if note.resolved_by is not None and resolved_by_id is None:
            violations.append(f"{prefix}: resolved_by без id")
        if note.resolved and resolved_by_id is None:
            violations.append(f"{prefix}: resolved=true, resolved_by=null")
        if not note.resolved and resolved_by_id is not None:
            violations.append(f"{prefix}: resolved=false, resolved_by={resolved_by_id}")
        if not note.resolvable and (note.resolved or resolved_by_id is not None):
            violations.append(
                f"{prefix}: resolvable=false, resolved={str(note.resolved).lower()}"
                f", resolved_by={'null' if resolved_by_id is None else resolved_by_id}"
            )
        if note.system and note.resolvable:
            violations.append(f"{prefix}: system=true и resolvable=true")
    return violations


def thread_resolver_ambiguous(data: Dataset) -> list[str]:
    known = {u.id for u in data.users if u.id != UNKNOWN_AUTHOR_ID}
    violations: list[str] = []
    for d in data.discussions:
        resolvers = {
            note.resolved_by.id
            for note in d.notes
            if note.resolvable
            and not note.system
            and note.resolved
            and note.resolved_by is not None
            and note.resolved_by.id is not None
            and note.resolved_by.id in known
        }
        if len(resolvers) > 1:
            violations.append(f"discussion {d.id}: несколько авторов разрешения {sorted(resolvers)}")
    return violations


def pipeline_mr_exists(data: Dataset) -> list[str]:
    known = {m.iid for m in data.merge_requests}
    return [
        f"pipeline #{i} ({p.status}): mr_iid={p.mr_iid}"
        for i, p in enumerate(data.pipelines, start=1)
        if p.mr_iid not in known
    ]


def pipeline_status_valid(data: Dataset) -> list[str]:
    return [
        f"pipeline #{i} ({_mr_label(data, p.mr_iid)}): status={p.status!r}"
        for i, p in enumerate(data.pipelines, start=1)
        if p.status not in PIPELINE_STATUSES
    ]


def check_status_valid(data: Dataset) -> list[str]:
    violations: list[str] = []
    for i, p in enumerate(data.pipelines, start=1):
        for field in ("lint_status", "test_status", "sast_status"):
            value = getattr(p, field)
            if value is not None and value not in CHECK_STATUSES:
                violations.append(
                    f"pipeline #{i} ({_mr_label(data, p.mr_iid)}): {field}={value!r}"
                )
    return violations


# (проверка, описание, важность). severity="warning" фиксируется в отчёте,
# но не блокирует загрузку: данные сохраняются как есть.
CHECKS: list[tuple[Callable[[Dataset], list[str]], str, str]] = [
    (unique_reference_keys, "Ключи справочников и id MR уникальны", "error"),
    (mr_key_unique, "Пара (project_id, iid) уникальна", "error"),
    (mr_iid_unique, "iid уникален (diffs связаны с MR только по mr_iid)", "error"),
    (diff_mr_exists, "Каждый diff ссылается на существующий MR", "error"),
    (actor_reserved_values, "id <= 0 и username unknown-author не заняты пользователями", "error"),
    (mr_has_diff, "У каждого MR есть diff", "error"),
    (diff_pair_unique, "Пары (mr_iid, file_path) без дублей", "error"),
    (diff_lines_non_negative, "Число строк не отрицательное", "error"),
    (mr_files_match_diffs, "Список files MR совпадает с путями в diff", "error"),
    (
        mr_author_known,
        "Автор MR указан и есть в users, иначе MR относится к «неизвестно»",
        "warning",
    ),
    (project_refs_exist, "Ссылки на проекты существуют", "error"),
    (mr_release_exists, "Релиз каждого MR существует", "error"),
    (release_tag_not_reserved, "Тег релиза не равен unreleased или all", "error"),
    (release_tag_only_merged, "MR с release_tag имеют статус merged", "error"),
    (merged_at_matches_state, "merged_at заполнен только у merged", "error"),
    (merged_not_after_release, "merged_at не позже released_at", "error"),
    # FR-4 / UC-3 (контракт 1.1.0)
    (discussion_id_unique, "Ключи тредов (discussions.id) уникальны", "error"),
    (discussion_mr_exists, "Каждый тред ссылается на существующий MR", "error"),
    (discussion_has_notes, "У каждого треда есть комментарии", "warning"),
    (note_id_unique, "Ключи комментариев (notes.id) уникальны", "error"),
    (note_author_exists, "Автор каждого комментария есть в users", "warning"),
    (resolved_by_exists, "Автор разрешения каждого комментария есть в users", "warning"),
    (resolved_by_consistency, "resolved/resolved_by/resolvable согласованы", "warning"),
    (thread_resolver_ambiguous, "У треда не более одного автора разрешения", "warning"),
    (pipeline_mr_exists, "Каждый pipeline ссылается на существующий MR", "error"),
    (pipeline_status_valid, "Статус pipeline допустим", "error"),
    (check_status_valid, "Статусы lint/tests/sast допустимы", "error"),
]


def _result(
    check_id: str, description: str, violations: list[str], severity: str = "error"
) -> dict:
    if not violations:
        status = "passed"
    elif severity == "warning":
        status = "warning"
    else:
        status = "failed"
    return {
        "id": check_id,
        "description": description,
        "severity": severity,
        "status": status,
        "violation_count": len(violations),
        "violations": violations[:MAX_LISTED],
    }


def _thread_counts(data: Dataset) -> dict:
    """Наблюдения по тредам и проверкам FR-4 (не влияют на статус DQ)."""
    author_by_iid = {m.iid: m.author_id for m in data.merge_requests}
    # Служебный actor_id = 0 не считается подтверждённым автором.
    known_users = {u.id for u in data.users if u.id != UNKNOWN_AUTHOR_ID}
    eligible = resolved = self_resolved = unknown_resolver = ambiguous_resolver = 0
    for d in data.discussions:
        usable = [n for n in d.notes if n.resolvable and not n.system]
        if d.individual_note or not usable:
            continue
        eligible += 1
        if not all(n.resolved for n in usable):
            continue
        resolved += 1
        confirmed = {
            n.resolved_by.id
            for n in usable
            if n.resolved_by is not None
            and n.resolved_by.id is not None
            and n.resolved_by.id in known_users
        }
        has_unknown = any(
            n.resolved_by is None
            or n.resolved_by.id is None
            or n.resolved_by.id not in known_users
            for n in usable
        )
        if len(confirmed) > 1:
            ambiguous_resolver += 1
        elif has_unknown or not confirmed:
            unknown_resolver += 1
        elif author_by_iid.get(d.mr_iid) in confirmed:
            self_resolved += 1
    pipeline_mrs: dict[int, int] = {}
    for p in data.pipelines:
        pipeline_mrs[p.mr_iid] = pipeline_mrs.get(p.mr_iid, 0) + 1
    return {
        "eligible_threads": eligible,
        "excluded_threads": len(data.discussions) - eligible,
        "resolved_threads": resolved,
        "unresolved_threads": eligible - resolved,
        "self_resolved_threads": self_resolved,
        "unknown_resolver_threads": unknown_resolver,
        "ambiguous_resolver_threads": ambiguous_resolver,
        "pipelines": len(data.pipelines),
        "mrs_without_pipeline": sum(1 for m in data.merge_requests if m.iid not in pipeline_mrs),
        "mrs_with_multiple_pipelines": sum(1 for n in pipeline_mrs.values() if n > 1),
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
        **_thread_counts(data),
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
        checks += [
            _result(check.__name__, text, check(data), severity)
            for check, text, severity in CHECKS
        ]

    error_count = sum(c["violation_count"] for c in checks if c["severity"] == "error")
    warning_count = sum(c["violation_count"] for c in checks if c["severity"] == "warning")
    report = {
        "contract_version": CONTRACT_VERSION,
        "source_file": source_name,
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "status": "failed" if error_count else "passed",
        "error_count": error_count,
        "warning_count": warning_count,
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


def warning_lines(report: dict) -> list[str]:
    """Краткие предупреждения отчёта для сводки load()."""
    return [
        f"{check['id']} ({check['violation_count']}): {check['description']}"
        for check in report["checks"]
        if check["status"] == "warning"
    ]


def format_failures(report: dict) -> str:
    lines = [f"Проверки качества не пройдены, нарушений: {report['error_count']}"]
    for check in report["checks"]:
        if check["status"] == "failed":
            lines.append(f"  {check['id']} ({check['violation_count']}): {check['description']}")
            lines.extend(f"    - {violation}" for violation in check["violations"][:5])
    return "\n".join(lines)


def format_warnings(report: dict) -> str:
    lines = []
    for check in report["checks"]:
        if check["status"] == "warning":
            lines.append(
                f"ВНИМАНИЕ {check['id']} ({check['violation_count']}): {check['description']}"
            )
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
    if report.get("warning_count"):
        print(format_warnings(report), file=sys.stderr)
    print(f"Проверки пройдены ({len(report['checks'])}), отчёт: {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

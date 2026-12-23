from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .config import (
    ALLOWED_ACTOR_TYPES,
    ALLOWED_MR_STATES,
    ALLOWED_PIPELINE_STATUSES,
    DEFAULT_INPUT_PATH,
)
from .models import DatasetPayload


@dataclass
class DQIssue:
    code: str
    severity: str  # "error" (blocking) or "warning" (non-blocking)
    message: str
    count: int = 1
    samples: list[Any] = field(default_factory=list)


@dataclass
class DQReport:
    source_file: str
    issues: list[DQIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[DQIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[DQIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def has_blocking_errors(self) -> bool:
        return bool(self.errors)

    def add(
        self,
        code: str,
        severity: str,
        message: str,
        samples: list[Any] | None = None,
        count: int | None = None,
    ) -> None:
        sample_list = list(samples or [])
        resolved_count = count if count is not None else (len(sample_list) or 1)
        self.issues.append(
            DQIssue(
                code=code,
                severity=severity,
                message=message,
                count=resolved_count,
                samples=sample_list[:10],
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_file": self.source_file,
            "blocking_count": len(self.errors),
            "warning_count": len(self.warnings),
            "issues": [asdict(i) for i in self.issues],
        }


def _find_duplicates(values: list[Any]) -> list[Any]:
    counts = Counter(values)
    return sorted([k for k, v in counts.items() if v > 1], key=str)


def run_dq_checks(dataset: DatasetPayload, source_file: str = "<memory>") -> DQReport:
    report = DQReport(source_file=source_file)

    # --- Duplicate primary keys (blocking) ---
    dup_users = _find_duplicates([u.id for u in dataset.users])
    if dup_users:
        report.add("DQ_DUP_USER_ID", "error", "Duplicate user IDs found", dup_users)

    dup_projects = _find_duplicates([p.id for p in dataset.projects])
    if dup_projects:
        report.add("DQ_DUP_PROJECT_ID", "error", "Duplicate project IDs found", dup_projects)

    dup_releases = _find_duplicates([r.tag for r in dataset.releases])
    if dup_releases:
        report.add("DQ_DUP_RELEASE_TAG", "error", "Duplicate release tags found", dup_releases)

    dup_mrs = _find_duplicates([m.id for m in dataset.merge_requests])
    if dup_mrs:
        report.add("DQ_DUP_MR_ID", "error", "Duplicate merge request IDs found", dup_mrs)

    # --- Domain checks (blocking) ---
    invalid_actors = [
        {"id": u.id, "actor_type": u.actor_type}
        for u in dataset.users
        if u.actor_type is not None and u.actor_type not in ALLOWED_ACTOR_TYPES
    ]
    if invalid_actors:
        report.add(
            "DQ_INVALID_ACTOR_TYPE",
            "error",
            f"actor_type must be one of {sorted(ALLOWED_ACTOR_TYPES)}",
            invalid_actors,
        )

    invalid_states = [
        {"id": m.id, "state": m.state}
        for m in dataset.merge_requests
        if m.state not in ALLOWED_MR_STATES
    ]
    if invalid_states:
        report.add(
            "DQ_INVALID_MR_STATE",
            "error",
            f"MR state must be one of {sorted(ALLOWED_MR_STATES)}",
            invalid_states,
        )

    negative_diffs = [
        {"mr_id": d.mr_id, "file_path": d.file_path, "additions": d.additions, "deletions": d.deletions}
        for d in dataset.diffs
        if d.additions < 0 or d.deletions < 0
    ]
    if negative_diffs:
        report.add(
            "DQ_NEGATIVE_DIFF_LINES",
            "error",
            "Diff additions/deletions must be non-negative",
            negative_diffs,
        )

    # --- Referential integrity (blocking) ---
    user_ids = {u.id for u in dataset.users}
    project_ids = {p.id for p in dataset.projects}
    mr_ids = {m.id for m in dataset.merge_requests}
    release_tags = {r.tag for r in dataset.releases}

    orphan_mr_projects = [
        {"mr_id": m.id, "project_id": m.project_id}
        for m in dataset.merge_requests
        if m.project_id not in project_ids
    ]
    if orphan_mr_projects:
        report.add(
            "DQ_ORPHAN_MR_PROJECT",
            "error",
            "Merge requests reference unknown project_id",
            orphan_mr_projects,
        )

    orphan_mr_authors = [
        {"mr_id": m.id, "author_id": m.author_id}
        for m in dataset.merge_requests
        if m.author_id is not None and m.author_id not in user_ids
    ]
    if orphan_mr_authors:
        report.add(
            "DQ_ORPHAN_MR_AUTHOR",
            "error",
            "Merge requests reference author_id missing from users",
            orphan_mr_authors,
        )

    orphan_diffs = [
        {"mr_id": d.mr_id, "file_path": d.file_path}
        for d in dataset.diffs
        if d.mr_id not in mr_ids
    ]
    if orphan_diffs:
        report.add("DQ_ORPHAN_DIFF_MR", "error", "Diffs reference unknown mr_id", orphan_diffs)

    # --- Non-blocking UC-4 warnings ---
    unknown_users = [
        {"id": u.id, "username": u.username}
        for u in dataset.users
        if u.actor_type is None or u.actor_type == "unknown"
    ]
    if unknown_users:
        report.add(
            "DQ_UNKNOWN_ACTOR_PRESENT",
            "warning",
            "Users with missing or 'unknown' actor_type found (kept as unknown, no name heuristics)",
            unknown_users,
        )

    mrs_without_release = [m.id for m in dataset.merge_requests if m.release_tag is None]
    if mrs_without_release:
        report.add(
            "DQ_MR_MISSING_RELEASE",
            "warning",
            "Merge requests without release_tag will be grouped as 'Без релиза'",
            mrs_without_release,
        )

    unknown_release_refs = [
        {"mr_id": m.id, "release_tag": m.release_tag}
        for m in dataset.merge_requests
        if m.release_tag is not None and m.release_tag not in release_tags
    ]
    if unknown_release_refs:
        report.add(
            "DQ_MR_RELEASE_NOT_IN_RELEASES",
            "warning",
            "MR release_tag absent from releases table; loader will register placeholder release",
            unknown_release_refs,
        )

    merged_no_ts = [m.id for m in dataset.merge_requests if m.state == "merged" and not m.merged_at]
    if merged_no_ts:
        report.add(
            "DQ_MR_MERGED_WITHOUT_MERGED_AT",
            "warning",
            "Merged MRs are missing merged_at timestamp",
            merged_no_ts,
        )

    diff_mr_ids = {d.mr_id for d in dataset.diffs}
    empty_diff_mrs = [m.id for m in dataset.merge_requests if m.id not in diff_mr_ids]
    if empty_diff_mrs:
        report.add(
            "DQ_EMPTY_DIFF_MR",
            "warning",
            "Merge requests have no diff records",
            empty_diff_mrs,
        )

    # --- FR-4 Discussions & notes checks ---
    if dataset.discussions is None or len(dataset.discussions) == 0:
        report.add(
            "DQ_NO_DISCUSSIONS_SECTION",
            "warning",
            "Optional 'discussions' section is absent or empty; E4/E5 thread metrics will be unavailable",
            count=1,
        )
    else:
        dup_discs = _find_duplicates([d.id for d in dataset.discussions])
        if dup_discs:
            report.add("DQ_DUP_DISCUSSION_ID", "error", "Duplicate discussion IDs found", dup_discs)

        disc_ids = {d.id for d in dataset.discussions}
        orphan_discs = [
            {"discussion_id": d.id, "mr_id": d.mr_id}
            for d in dataset.discussions
            if d.mr_id not in mr_ids
        ]
        if orphan_discs:
            report.add(
                "DQ_ORPHAN_DISCUSSION_MR",
                "error",
                "Discussions reference unknown mr_id",
                orphan_discs,
            )

        mr_author_map = {m.id: m.author_id for m in dataset.merge_requests}
        notes = dataset.flattened_notes()
        dup_notes = _find_duplicates([n.id for n in notes])
        if dup_notes:
            report.add("DQ_DUP_NOTE_ID", "error", "Duplicate discussion_note IDs found", dup_notes)

        orphan_notes = [
            {"note_id": n.id, "discussion_id": n.discussion_id}
            for n in notes
            if not n.discussion_id or n.discussion_id not in disc_ids
        ]
        if orphan_notes:
            report.add(
                "DQ_ORPHAN_NOTE_DISCUSSION",
                "error",
                "Discussion notes reference unknown discussion_id",
                orphan_notes,
            )

        # Warning: resolved_by NULL or outside users (critical caveat for E5)
        unresolved_actor = [
            {"discussion_id": d.id, "resolved_by_id": d.resolved_by_id}
            for d in dataset.discussions
            if d.resolved and (d.resolved_by_id is None or d.resolved_by_id not in user_ids)
        ]
        if unresolved_actor:
            report.add(
                "DQ_RESOLVED_BY_MISSING_OR_EXTERNAL",
                "warning",
                "Resolved threads have resolved_by_id NULL or outside users; E5 self-resolution cannot be verified",
                unresolved_actor,
            )

        # Warning: note author outside users
        external_note_authors = [
            {"note_id": n.id, "author_id": n.author_id}
            for n in notes
            if n.author_id is not None and n.author_id not in user_ids
        ]
        if external_note_authors:
            report.add(
                "DQ_NOTE_AUTHOR_OUTSIDE_USERS",
                "warning",
                "Discussion notes reference author_id outside users table (preserved without FK)",
                external_note_authors,
            )

        # Warning: ambiguous self-resolution without non-system human/external comment
        notes_by_disc: dict[str, list[Any]] = {}
        user_map = {u.id: u for u in dataset.users}
        for n in notes:
            if n.discussion_id:
                notes_by_disc.setdefault(n.discussion_id, []).append(n)

        ambiguous_self = []
        for d in dataset.discussions:
            mr_author = mr_author_map.get(d.mr_id)
            if d.resolved and d.resolved_by_id is not None and d.resolved_by_id == mr_author:
                disc_notes = notes_by_disc.get(d.id, [])
                has_human_comment = any(
                    (not n.system)
                    and n.author_id in user_map
                    and user_map[n.author_id].actor_type == "human"
                    for n in disc_notes
                )
                if not has_human_comment:
                    ambiguous_self.append(
                        {"discussion_id": d.id, "mr_id": d.mr_id, "resolved_by_id": d.resolved_by_id}
                    )
        if ambiguous_self:
            report.add(
                "DQ_AMBIGUOUS_SELF_RESOLVED_THREAD",
                "warning",
                "Threads resolved by MR author without a non-system human comment",
                ambiguous_self,
            )

    # --- FR-4 Pipelines checks ---
    if dataset.pipelines is None or len(dataset.pipelines) == 0:
        report.add(
            "DQ_NO_PIPELINES_SECTION",
            "warning",
            "Optional 'pipelines' section is absent or empty; E6-E8 CI metrics will be unavailable",
            count=1,
        )
    else:
        explicit_pipe_ids = [p.id for p in dataset.pipelines if p.id is not None]
        dup_pipes = _find_duplicates(explicit_pipe_ids)
        if dup_pipes:
            report.add("DQ_DUP_PIPELINE_ID", "error", "Duplicate pipeline IDs found", dup_pipes)

        orphan_pipes = [
            {"pipeline_id": p.id, "mr_id": p.mr_id}
            for p in dataset.pipelines
            if p.mr_id not in mr_ids
        ]
        if orphan_pipes:
            report.add(
                "DQ_ORPHAN_PIPELINE_MR",
                "error",
                "Pipeline results reference unknown mr_id",
                orphan_pipes,
            )

        invalid_pipe_status = [
            {"pipeline_id": p.id, "mr_id": p.mr_id, "status": p.status}
            for p in dataset.pipelines
            if p.status not in ALLOWED_PIPELINE_STATUSES
        ]
        if invalid_pipe_status:
            report.add(
                "DQ_INVALID_PIPELINE_STATUS",
                "error",
                f"Pipeline status must be one of {sorted(ALLOWED_PIPELINE_STATUSES)}",
                invalid_pipe_status,
            )

        pipes_per_mr = Counter(p.mr_id for p in dataset.pipelines)
        multi_pipe_mrs = [
            {"mr_id": mr_id, "runs": cnt}
            for mr_id, cnt in sorted(pipes_per_mr.items())
            if cnt > 1
        ]
        if multi_pipe_mrs:
            report.add(
                "DQ_MULTIPLE_PIPELINES_PER_MR",
                "warning",
                "Multiple pipeline runs found per MR; all kept in pipeline_results, is_latest=1 marks latest",
                multi_pipe_mrs,
            )

        missing_checks = [
            {"pipeline_id": p.id, "mr_id": p.mr_id}
            for p in dataset.pipelines
            if (
                p.resolved_lint_status() is None
                or p.resolved_tests_status() is None
                or p.resolved_sast_status() is None
            )
        ]
        if missing_checks:
            report.add(
                "DQ_MISSING_CHECK_STATUSES",
                "warning",
                "Pipeline records missing one or more of lint_status/tests_status/sast_status",
                missing_checks,
            )

    return report


def load_dataset_json(path: Path) -> DatasetPayload:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return DatasetPayload.model_validate(raw)


def _format_report(report: DQReport) -> str:
    lines = [
        f"DQ Report for {report.source_file}: "
        f"{len(report.errors)} error(s), {len(report.warnings)} warning(s)"
    ]
    for issue in report.issues:
        tag = "ERROR" if issue.severity == "error" else "WARN "
        lines.append(f"  [{tag}] {issue.code} (count={issue.count}): {issue.message}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run standalone DQ checks for ai-code-share-uc4 (Contract 1.1.0)")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT_PATH, help="Path to source JSON dataset")
    parser.add_argument("--json", action="store_true", help="Print report as JSON")
    parser.add_argument("--strict-warnings", action="store_true", help="Return exit code 1 on warnings too")
    args = parser.parse_args(argv)

    if not args.input.exists():
        print(f"ERROR: input file not found: {args.input}", file=sys.stderr)
        return 1

    dataset = load_dataset_json(args.input)
    report = run_dq_checks(dataset, source_file=str(args.input))
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(_format_report(report))

    if report.has_blocking_errors or (args.strict_warnings and report.warnings):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

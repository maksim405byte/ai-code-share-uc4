-- ai-code-share-uc4 SQLite Schema
-- Data Contract version: 1.1.0 (UC-4 + UC-3/FR-4)

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------------
-- Core UC-4 tables
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS users (
    id                INTEGER PRIMARY KEY,
    username          TEXT NOT NULL DEFAULT '',
    name              TEXT NOT NULL DEFAULT '',
    raw_actor_type    TEXT,
    actor_type        TEXT NOT NULL CHECK (actor_type IN ('human', 'ai_agent', 'unknown')),
    actor_type_source TEXT NOT NULL CHECK (actor_type_source IN ('explicit', 'manual_override', 'missing')),
    role              TEXT
);

CREATE TABLE IF NOT EXISTS actor_overrides (
    user_id     INTEGER PRIMARY KEY,
    actor_type  TEXT NOT NULL CHECK (actor_type IN ('human', 'ai_agent', 'unknown')),
    reason      TEXT NOT NULL,
    updated_by  TEXT,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id    INTEGER PRIMARY KEY,
    path  TEXT NOT NULL,
    name  TEXT
);

CREATE TABLE IF NOT EXISTS releases (
    tag          TEXT PRIMARY KEY,
    id           INTEGER,
    released_at  TEXT,
    description  TEXT
);

CREATE TABLE IF NOT EXISTS merge_requests (
    id             INTEGER PRIMARY KEY,
    iid            INTEGER,
    project_id     INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
    author_id      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    title          TEXT NOT NULL DEFAULT '',
    state          TEXT NOT NULL CHECK (state IN ('merged', 'opened', 'closed')),
    release_tag    TEXT REFERENCES releases(tag) ON DELETE SET NULL,
    created_at     TEXT,
    updated_at     TEXT,
    merged_at      TEXT,
    closed_at      TEXT,
    target_branch  TEXT,
    source_branch  TEXT,
    web_url        TEXT,
    is_draft       INTEGER NOT NULL DEFAULT 0 CHECK (is_draft IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_mr_project ON merge_requests(project_id);
CREATE INDEX IF NOT EXISTS idx_mr_author ON merge_requests(author_id);
CREATE INDEX IF NOT EXISTS idx_mr_release ON merge_requests(release_tag);
CREATE INDEX IF NOT EXISTS idx_mr_state ON merge_requests(state);

CREATE TABLE IF NOT EXISTS diffs (
    id           TEXT PRIMARY KEY,
    mr_id        INTEGER NOT NULL REFERENCES merge_requests(id) ON DELETE CASCADE,
    file_path    TEXT NOT NULL,
    additions    INTEGER NOT NULL CHECK (additions >= 0),
    deletions    INTEGER NOT NULL CHECK (deletions >= 0),
    change_type  TEXT
);

CREATE INDEX IF NOT EXISTS idx_diffs_mr ON diffs(mr_id);

-- ---------------------------------------------------------------------------
-- FR-4 / UC-3 tables (optional sections in input dataset)
-- ---------------------------------------------------------------------------

-- resolved_by_id deliberately has NO FK: raw datasets may contain external or
-- deleted reviewers outside users, or NULL. Traceability is preserved via v_thread_facts.
CREATE TABLE IF NOT EXISTS discussions (
    id               TEXT PRIMARY KEY,
    mr_id            INTEGER NOT NULL REFERENCES merge_requests(id) ON DELETE CASCADE,
    individual_note  INTEGER NOT NULL DEFAULT 0 CHECK (individual_note IN (0, 1)),
    resolvable       INTEGER NOT NULL DEFAULT 0 CHECK (resolvable IN (0, 1)),
    resolved         INTEGER NOT NULL DEFAULT 0 CHECK (resolved IN (0, 1)),
    resolved_by_id   INTEGER,
    resolved_at      TEXT,
    created_at       TEXT,
    notes_count      INTEGER NOT NULL DEFAULT 0 CHECK (notes_count >= 0)
);

CREATE INDEX IF NOT EXISTS idx_discussions_mr ON discussions(mr_id);
CREATE INDEX IF NOT EXISTS idx_discussions_resolved_by ON discussions(resolved_by_id);

-- author_id and resolved_by_id deliberately have NO FK to preserve external/deleted actors.
CREATE TABLE IF NOT EXISTS discussion_notes (
    id              TEXT PRIMARY KEY,
    discussion_id   TEXT NOT NULL REFERENCES discussions(id) ON DELETE CASCADE,
    mr_id           INTEGER NOT NULL REFERENCES merge_requests(id) ON DELETE CASCADE,
    author_id       INTEGER,
    body            TEXT,
    system          INTEGER NOT NULL DEFAULT 0 CHECK (system IN (0, 1)),
    resolvable      INTEGER NOT NULL DEFAULT 0 CHECK (resolvable IN (0, 1)),
    resolved        INTEGER NOT NULL DEFAULT 0 CHECK (resolved IN (0, 1)),
    resolved_by_id  INTEGER,
    resolved_at     TEXT,
    created_at      TEXT,
    updated_at      TEXT
);

CREATE INDEX IF NOT EXISTS idx_notes_discussion ON discussion_notes(discussion_id);
CREATE INDEX IF NOT EXISTS idx_notes_mr ON discussion_notes(mr_id);
CREATE INDEX IF NOT EXISTS idx_notes_author ON discussion_notes(author_id);

-- UNIQUE(mr_id) is intentionally removed so repeated CI runs per MR can be kept.
-- is_latest = 1 marks the latest run per MR by (COALESCE(finished_at, created_at, ''), id).
CREATE TABLE IF NOT EXISTS pipeline_results (
    id                TEXT PRIMARY KEY,
    mr_id             INTEGER NOT NULL REFERENCES merge_requests(id) ON DELETE CASCADE,
    pipeline_ref      TEXT,
    status            TEXT NOT NULL CHECK (
                          status IN ('success', 'failed', 'canceled', 'skipped', 'running', 'pending', 'unknown')
                      ),
    lint_status       TEXT,
    tests_status      TEXT,
    sast_status       TEXT,
    duration_seconds  REAL,
    created_at        TEXT,
    finished_at       TEXT,
    is_latest         INTEGER NOT NULL DEFAULT 1 CHECK (is_latest IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_pipelines_mr ON pipeline_results(mr_id);
CREATE INDEX IF NOT EXISTS idx_pipelines_mr_latest ON pipeline_results(mr_id, is_latest);

-- ---------------------------------------------------------------------------
-- Metadata & DQ audit tables
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS schema_meta (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dq_reports (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at          TEXT NOT NULL,
    source_file     TEXT NOT NULL,
    blocking_count  INTEGER NOT NULL,
    warning_count   INTEGER NOT NULL,
    report_json     TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- Analytical Views (fan-out-free)
-- ---------------------------------------------------------------------------

DROP VIEW IF EXISTS v_mr_facts;
DROP VIEW IF EXISTS v_thread_facts;
DROP VIEW IF EXISTS v_discussion_notes;
DROP VIEW IF EXISTS v_pipeline_facts;

-- 1 row per merge_request; all child tables are pre-aggregated before joining.
CREATE VIEW v_mr_facts AS
WITH diff_agg AS (
    SELECT
        mr_id,
        COUNT(*) AS files_count,
        COALESCE(SUM(additions), 0) AS lines_added,
        COALESCE(SUM(deletions), 0) AS lines_deleted,
        COALESCE(SUM(additions + deletions), 0) AS lines_changed
    FROM diffs
    GROUP BY mr_id
),
disc_agg AS (
    SELECT
        mr_id,
        COUNT(*) AS threads_total,
        SUM(CASE WHEN resolvable = 1 THEN 1 ELSE 0 END) AS threads_resolvable,
        SUM(CASE WHEN resolvable = 1 AND resolved = 1 THEN 1 ELSE 0 END) AS threads_resolved,
        SUM(CASE WHEN resolvable = 1 AND resolved = 0 THEN 1 ELSE 0 END) AS threads_unresolved
    FROM discussions
    GROUP BY mr_id
),
latest_pipe AS (
    SELECT
        mr_id,
        id AS latest_pipeline_id,
        status AS latest_pipeline_status,
        lint_status,
        tests_status,
        sast_status,
        duration_seconds AS latest_pipeline_duration_seconds,
        finished_at AS latest_pipeline_finished_at
    FROM pipeline_results
    WHERE is_latest = 1
),
pipe_counts AS (
    SELECT mr_id, COUNT(*) AS pipeline_runs_count
    FROM pipeline_results
    GROUP BY mr_id
)
SELECT
    mr.id AS mr_id,
    mr.iid,
    mr.project_id,
    p.path AS project_path,
    mr.author_id,
    u.username AS author_username,
    u.name AS author_name,
    COALESCE(u.actor_type, 'unknown') AS author_actor_type,
    COALESCE(u.actor_type_source, 'missing') AS author_actor_type_source,
    mr.title,
    mr.state,
    mr.release_tag,
    COALESCE(mr.release_tag, 'Без релиза') AS release_label,
    r.released_at,
    mr.created_at,
    mr.updated_at,
    mr.merged_at,
    mr.closed_at,
    mr.target_branch,
    mr.source_branch,
    mr.web_url,
    mr.is_draft,
    COALESCE(da.files_count, 0) AS files_count,
    COALESCE(da.lines_added, 0) AS lines_added,
    COALESCE(da.lines_deleted, 0) AS lines_deleted,
    COALESCE(da.lines_changed, 0) AS lines_changed,
    COALESCE(dca.threads_total, 0) AS threads_total,
    COALESCE(dca.threads_resolvable, 0) AS threads_resolvable,
    COALESCE(dca.threads_resolved, 0) AS threads_resolved,
    COALESCE(dca.threads_unresolved, 0) AS threads_unresolved,
    COALESCE(pc.pipeline_runs_count, 0) AS pipeline_runs_count,
    lp.latest_pipeline_id,
    lp.latest_pipeline_status,
    lp.lint_status,
    lp.tests_status,
    lp.sast_status,
    lp.latest_pipeline_duration_seconds,
    lp.latest_pipeline_finished_at
FROM merge_requests mr
LEFT JOIN projects p ON p.id = mr.project_id
LEFT JOIN users u ON u.id = mr.author_id
LEFT JOIN releases r ON r.tag = mr.release_tag
LEFT JOIN diff_agg da ON da.mr_id = mr.id
LEFT JOIN disc_agg dca ON dca.mr_id = mr.id
LEFT JOIN latest_pipe lp ON lp.mr_id = mr.id
LEFT JOIN pipe_counts pc ON pc.mr_id = mr.id;

-- 1 row per discussion thread; notes pre-aggregated to eliminate fan-out.
CREATE VIEW v_thread_facts AS
WITH note_agg AS (
    SELECT
        n.discussion_id,
        COUNT(*) AS notes_count,
        SUM(CASE WHEN n.system = 0 THEN 1 ELSE 0 END) AS non_system_notes_count,
        SUM(CASE WHEN n.system = 0 AND nu.actor_type = 'human' THEN 1 ELSE 0 END) AS human_notes_count,
        SUM(CASE WHEN n.system = 0 AND nu.actor_type = 'ai_agent' THEN 1 ELSE 0 END) AS ai_notes_count,
        SUM(CASE WHEN n.system = 0 AND (nu.id IS NULL OR nu.actor_type = 'unknown') THEN 1 ELSE 0 END) AS unknown_notes_count
    FROM discussion_notes n
    LEFT JOIN users nu ON nu.id = n.author_id
    GROUP BY n.discussion_id
)
SELECT
    d.id AS discussion_id,
    d.mr_id,
    mr.project_id,
    mr.release_tag,
    COALESCE(mr.release_tag, 'Без релиза') AS release_label,
    mr.state AS mr_state,
    mr.author_id AS mr_author_id,
    COALESCE(au.actor_type, 'unknown') AS mr_author_actor_type,
    d.individual_note,
    d.resolvable,
    d.resolved,
    d.resolved_by_id,
    CASE WHEN ru.id IS NOT NULL THEN 1 ELSE 0 END AS resolved_by_in_users,
    CASE WHEN d.resolved_by_id IS NOT NULL AND ru.id IS NOT NULL THEN 1 ELSE 0 END AS resolved_by_known,
    ru.actor_type AS resolved_by_actor_type,
    CASE
        WHEN d.resolved = 1 AND d.resolved_by_id IS NOT NULL AND mr.author_id IS NOT NULL AND d.resolved_by_id = mr.author_id
        THEN 1 ELSE 0
    END AS is_self_resolved,
    CASE
        WHEN d.resolved = 1 AND d.resolved_by_id IS NOT NULL AND (mr.author_id IS NULL OR d.resolved_by_id != mr.author_id)
        THEN 1 ELSE 0
    END AS is_external_resolved,
    CASE WHEN COALESCE(na.human_notes_count, 0) > 0 THEN 1 ELSE 0 END AS has_human_comment,
    COALESCE(na.notes_count, 0) AS notes_count,
    COALESCE(na.non_system_notes_count, 0) AS non_system_notes_count,
    COALESCE(na.human_notes_count, 0) AS human_notes_count,
    COALESCE(na.ai_notes_count, 0) AS ai_notes_count,
    COALESCE(na.unknown_notes_count, 0) AS unknown_notes_count,
    d.resolved_at,
    d.created_at
FROM discussions d
JOIN merge_requests mr ON mr.id = d.mr_id
LEFT JOIN users au ON au.id = mr.author_id
LEFT JOIN users ru ON ru.id = d.resolved_by_id
LEFT JOIN note_agg na ON na.discussion_id = d.id;

-- 1 row per discussion_note enriched with MR/discussion/actor context.
CREATE VIEW v_discussion_notes AS
SELECT
    n.id AS note_id,
    n.discussion_id,
    n.mr_id,
    mr.project_id,
    mr.release_tag,
    COALESCE(mr.release_tag, 'Без релиза') AS release_label,
    mr.author_id AS mr_author_id,
    COALESCE(mu.actor_type, 'unknown') AS mr_author_actor_type,
    n.author_id,
    CASE WHEN nu.id IS NOT NULL THEN 1 ELSE 0 END AS author_in_users,
    nu.actor_type AS author_actor_type,
    n.body,
    n.system AS is_system,
    n.resolvable,
    n.resolved,
    n.resolved_by_id,
    CASE WHEN rbu.id IS NOT NULL THEN 1 ELSE 0 END AS resolved_by_in_users,
    rbu.actor_type AS resolved_by_actor_type,
    d.resolvable AS discussion_resolvable,
    d.resolved AS discussion_resolved,
    n.resolved_at,
    n.created_at,
    n.updated_at
FROM discussion_notes n
JOIN discussions d ON d.id = n.discussion_id
JOIN merge_requests mr ON mr.id = n.mr_id
LEFT JOIN users mu ON mu.id = mr.author_id
LEFT JOIN users nu ON nu.id = n.author_id
LEFT JOIN users rbu ON rbu.id = n.resolved_by_id;

-- 1 row per pipeline run; filter WHERE is_latest = 1 for 1-row-per-MR E6-E8 metrics.
CREATE VIEW v_pipeline_facts AS
WITH ranked AS (
    SELECT
        p.*,
        ROW_NUMBER() OVER (
            PARTITION BY p.mr_id
            ORDER BY COALESCE(p.finished_at, p.created_at, '') DESC, p.id DESC
        ) AS pipeline_run_rank
    FROM pipeline_results p
)
SELECT
    r.id AS pipeline_id,
    r.mr_id,
    mr.project_id,
    mr.release_tag,
    COALESCE(mr.release_tag, 'Без релиза') AS release_label,
    mr.state AS mr_state,
    mr.author_id AS mr_author_id,
    COALESCE(au.actor_type, 'unknown') AS mr_author_actor_type,
    r.pipeline_ref,
    r.status,
    r.lint_status,
    r.tests_status,
    r.sast_status,
    r.duration_seconds,
    r.created_at,
    r.finished_at,
    r.is_latest,
    r.pipeline_run_rank
FROM ranked r
JOIN merge_requests mr ON mr.id = r.mr_id
LEFT JOIN users au ON au.id = mr.author_id;

-- Схема БД data/ai_share.db, контракт данных 1.1.0 (UC-4 + FR-4/UC-3).
-- Даты хранятся строками в UTC вида YYYY-MM-DDTHH:MM:SSZ, их можно сравнивать как строки.
CREATE TABLE IF NOT EXISTS actors (
    actor_id             INTEGER PRIMARY KEY,
    username             TEXT NOT NULL UNIQUE,
    name                 TEXT,
    actor_type           TEXT NOT NULL CHECK (actor_type IN ('human', 'ai_agent', 'unknown')),
    role                 TEXT,
    classification_basis TEXT NOT NULL,          -- почему выбран actor_type
    source_actor_type    TEXT,                   -- исходное значение users.actor_type
    is_manual            INTEGER NOT NULL DEFAULT 0 CHECK (is_manual IN (0, 1)),
    -- 1 — актор есть в текущем срезе (users или служебный unknown-author).
    -- 0 — строка сохранена только ради ручной переклассификации и в метриках
    -- не участвует: иначе один и тот же срез давал бы разный результат
    -- в новой и ранее использованной БД.
    in_source            INTEGER NOT NULL DEFAULT 1 CHECK (in_source IN (0, 1))
);

CREATE TABLE IF NOT EXISTS projects (
    project_id          INTEGER PRIMARY KEY,
    path                TEXT NOT NULL,
    path_with_namespace TEXT NOT NULL,
    group_path          TEXT NOT NULL,
    parent_id           INTEGER REFERENCES projects (project_id) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE IF NOT EXISTS releases (
    tag         TEXT PRIMARY KEY,                -- релиз сквозной для группы
    release_id  INTEGER NOT NULL UNIQUE,
    project_id  INTEGER NOT NULL REFERENCES projects (project_id),
    released_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS merge_requests (
    mr_id         INTEGER PRIMARY KEY,
    project_id    INTEGER NOT NULL REFERENCES projects (project_id),
    iid           INTEGER NOT NULL,
    author_id     INTEGER NOT NULL REFERENCES actors (actor_id),
    title         TEXT NOT NULL,
    state         TEXT NOT NULL CHECK (state IN ('opened', 'closed', 'merged')),
    target_branch TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    merged_at     TEXT,
    closed_at     TEXT,
    release_tag   TEXT REFERENCES releases (tag),
    UNIQUE (project_id, iid)
);

-- Одна строка = MR + файл. Строки diff не агрегируются.
CREATE TABLE IF NOT EXISTS mr_changes (
    mr_id         INTEGER NOT NULL
                  REFERENCES merge_requests (mr_id) ON UPDATE CASCADE ON DELETE CASCADE,
    file_path     TEXT NOT NULL,
    file_ext      TEXT NOT NULL,                 -- без точки, в нижнем регистре, '' если нет
    added_lines   INTEGER NOT NULL CHECK (added_lines >= 0),
    removed_lines INTEGER NOT NULL CHECK (removed_lines >= 0),
    PRIMARY KEY (mr_id, file_path)
);

-- Журнал только пополняется. Внешнего ключа на actors нет, чтобы история переживала --reload.
CREATE TABLE IF NOT EXISTS actor_classification_log (
    log_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id   INTEGER NOT NULL,
    old_type   TEXT NOT NULL,
    new_type   TEXT NOT NULL,
    reason     TEXT NOT NULL,
    changed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Представления для расчётного ядра (участник 2). Тип автора берётся из actors
-- в момент запроса, поэтому переклассификация не требует изменения MR.
DROP VIEW IF EXISTS v_mr_lines;
DROP VIEW IF EXISTS v_file_changes;
DROP VIEW IF EXISTS v_mr_facts;
DROP VIEW IF EXISTS v_thread_facts;
DROP VIEW IF EXISTS v_pipeline_facts;

-- Одна строка = изменённый файл в MR.
CREATE VIEW v_file_changes AS
SELECT m.mr_id,
       m.iid                            AS mr_iid,
       m.project_id,
       p.path_with_namespace            AS project_path,
       p.group_path,
       m.author_id,
       a.username                       AS author_username,
       a.actor_type,
       a.role,
       m.state,
       m.release_tag,
       m.merged_at,
       c.file_path,
       c.file_ext,
       c.added_lines,
       c.removed_lines,
       c.added_lines + c.removed_lines  AS changed_lines
FROM mr_changes AS c
JOIN merge_requests AS m ON m.mr_id = c.mr_id
JOIN actors AS a ON a.actor_id = m.author_id
JOIN projects AS p ON p.project_id = m.project_id;

-- Одна строка = MR (в том числе без изменений, тогда строк 0).
CREATE VIEW v_mr_lines AS
SELECT m.mr_id,
       m.iid                                                 AS mr_iid,
       m.project_id,
       p.path_with_namespace                                 AS project_path,
       p.group_path,
       m.title,
       m.author_id,
       a.username                                            AS author_username,
       a.name                                                AS author_name,
       a.actor_type,
       a.role,
       m.state,
       m.release_tag,
       m.created_at,
       m.merged_at,
       COUNT(c.file_path)                                    AS files_count,
       COALESCE(SUM(c.added_lines), 0)                       AS added_lines,
       COALESCE(SUM(c.removed_lines), 0)                     AS removed_lines,
       COALESCE(SUM(c.added_lines + c.removed_lines), 0)     AS changed_lines
FROM merge_requests AS m
JOIN actors AS a ON a.actor_id = m.author_id
JOIN projects AS p ON p.project_id = m.project_id
LEFT JOIN mr_changes AS c ON c.mr_id = m.mr_id
GROUP BY m.mr_id;

-- ---------------------------------------------------------------------------
-- FR-4 / UC-3: треды, комментарии и проверки. Добавлены в контракте 1.1.0.
-- Существующие таблицы и представления UC-4 не изменяются.
-- ---------------------------------------------------------------------------

-- Один тред обсуждения. mr_id получен из mr_iid (как у diffs).
CREATE TABLE IF NOT EXISTS discussions (
    discussion_id   TEXT PRIMARY KEY,
    mr_id           INTEGER NOT NULL
                    REFERENCES merge_requests (mr_id) ON UPDATE CASCADE ON DELETE CASCADE,
    individual_note INTEGER NOT NULL CHECK (individual_note IN (0, 1)),
    notes_count     INTEGER NOT NULL DEFAULT 0 CHECK (notes_count >= 0)
);

CREATE INDEX IF NOT EXISTS idx_discussions_mr ON discussions (mr_id);

-- Один комментарий треда. author_id и resolved_by_id намеренно без внешнего
-- ключа: исходный ID сохраняется, даже если пользователя нет в actors.
CREATE TABLE IF NOT EXISTS discussion_notes (
    note_id              INTEGER PRIMARY KEY,
    discussion_id        TEXT NOT NULL
                         REFERENCES discussions (discussion_id) ON UPDATE CASCADE ON DELETE CASCADE,
    mr_id                INTEGER NOT NULL
                         REFERENCES merge_requests (mr_id) ON UPDATE CASCADE ON DELETE CASCADE,
    author_id            INTEGER NOT NULL,
    author_username      TEXT,
    body                 TEXT NOT NULL,
    created_at           TEXT NOT NULL,
    is_system            INTEGER NOT NULL CHECK (is_system IN (0, 1)),
    resolvable           INTEGER NOT NULL CHECK (resolvable IN (0, 1)),
    resolved             INTEGER NOT NULL CHECK (resolved IN (0, 1)),
    resolved_by_id       INTEGER,
    resolved_by_username TEXT
);

CREATE INDEX IF NOT EXISTS idx_notes_discussion ON discussion_notes (discussion_id);
CREATE INDEX IF NOT EXISTS idx_notes_mr ON discussion_notes (mr_id);
CREATE INDEX IF NOT EXISTS idx_notes_resolved_by ON discussion_notes (resolved_by_id);

-- Запуск проверок MR. pipeline_id синтетический: pipeline:<mr_iid>:<run_seq>
-- (в исходных данных id запуска нет). Несколько запусков на MR допускаются;
-- is_latest = 1 отмечает последний по run_seq.
CREATE TABLE IF NOT EXISTS pipeline_results (
    pipeline_id TEXT PRIMARY KEY,
    mr_id       INTEGER NOT NULL
                REFERENCES merge_requests (mr_id) ON UPDATE CASCADE ON DELETE CASCADE,
    run_seq     INTEGER NOT NULL CHECK (run_seq >= 1),
    status      TEXT NOT NULL CHECK (status IN
                ('success', 'failed', 'canceled', 'skipped', 'running', 'pending', 'manual', 'unknown')),
    lint_status TEXT CHECK (lint_status IS NULL OR lint_status IN
                ('success', 'failed', 'not_configured', 'missing', 'skipped', 'canceled', 'running', 'pending', 'unknown')),
    test_status TEXT CHECK (test_status IS NULL OR test_status IN
                ('success', 'failed', 'not_configured', 'missing', 'skipped', 'canceled', 'running', 'pending', 'unknown')),
    sast_status TEXT CHECK (sast_status IS NULL OR sast_status IN
                ('success', 'failed', 'not_configured', 'missing', 'skipped', 'canceled', 'running', 'pending', 'unknown')),
    is_latest   INTEGER NOT NULL DEFAULT 0 CHECK (is_latest IN (0, 1)),
    UNIQUE (mr_id, run_seq)
);

CREATE INDEX IF NOT EXISTS idx_pipelines_mr ON pipeline_results (mr_id);

-- Одна строка = MR. Без соединений с многозначными таблицами (нет fan-out).
CREATE VIEW v_mr_facts AS
SELECT m.mr_id,
       m.iid                     AS mr_iid,
       m.project_id,
       p.path_with_namespace     AS project_path,
       p.group_path,
       m.author_id,
       a.username                AS author_username,
       a.name                    AS author_name,
       a.actor_type,
       a.role,
       m.title,
       m.state,
       m.release_tag,
       m.created_at,
       m.updated_at,
       m.merged_at,
       m.closed_at
FROM merge_requests AS m
JOIN actors AS a ON a.actor_id = m.author_id
JOIN projects AS p ON p.project_id = m.project_id;

-- Одна строка = тред (discussion). Правила:
--   eligible = 1: тред не individual_note и содержит хотя бы один
--                 разрешаемый несистемный комментарий (resolvable=1, is_system=0).
--   resolved = 1: eligible и все разрешаемые несистемные комментарии resolved=1.
--   Автор разрешения подтверждён, только если актор есть в текущем срезе
--   (in_source = 1) и не является служебным actor_id = 0.
--   resolver_state:
--     resolved — все разрешённые комментарии разрешены одним подтверждённым автором;
--     ambiguous_resolver — разрешены разными подтверждёнными авторами;
--     unknown_resolver — хотя бы у одного разрешённого комментария автор не
--       подтверждён (нет resolved_by, пустой id, нет в actors/срезе) при не более
--       чем одном подтверждённом авторе.
--   resolved_by_id: однозначный подтверждённый автор разрешения или NULL.
--   is_self_resolved = 1 только при подтверждённом разрешении автором MR
--                   (resolved_by_id = mr_author_id, оба — настоящие акторы из
--                   текущего среза, а не служебный actor_id = 0).
CREATE VIEW v_thread_facts AS
WITH note_agg AS (
    SELECT n.discussion_id,
           COUNT(*)                                                            AS notes_count,
           SUM(CASE WHEN n.resolvable = 1 AND n.is_system = 0 THEN 1 ELSE 0 END)
                                                                               AS resolvable_notes_count,
           SUM(CASE WHEN n.resolvable = 1 AND n.is_system = 0 AND n.resolved = 1 THEN 1 ELSE 0 END)
                                                                               AS resolved_notes_count,
           SUM(CASE WHEN n.resolvable = 1 AND n.is_system = 0 AND n.resolved = 1
                         AND ra.actor_id IS NULL THEN 1 ELSE 0 END)            AS unresolved_resolver_notes,
           COUNT(DISTINCT CASE WHEN n.resolvable = 1 AND n.is_system = 0 AND n.resolved = 1
                                THEN ra.actor_id END)                          AS confirmed_resolver_count,
           MIN(CASE WHEN n.resolvable = 1 AND n.is_system = 0 AND n.resolved = 1
                     THEN ra.actor_id END)                                     AS single_confirmed_resolver_id,
           MIN(CASE WHEN n.resolvable = 1 AND n.is_system = 0 AND n.resolved = 1
                     THEN ra.username END)                                     AS single_confirmed_resolver_username,
           MIN(CASE WHEN n.resolvable = 1 AND n.is_system = 0 AND n.resolved = 1
                     THEN ra.actor_type END)                                   AS single_confirmed_resolver_actor_type
    FROM discussion_notes AS n
    LEFT JOIN actors AS ra ON ra.actor_id = n.resolved_by_id
                          AND ra.actor_id <> 0
                          AND ra.in_source = 1
    GROUP BY n.discussion_id
),
base AS (
    SELECT d.discussion_id,
           d.mr_id,
           m.iid                                        AS mr_iid,
           m.project_id,
           p.path_with_namespace                        AS project_path,
           p.group_path,
           m.author_id                                  AS mr_author_id,
           a.actor_type                                 AS mr_author_actor_type,
           a.role                                       AS mr_author_role,
           d.individual_note,
           CASE WHEN d.individual_note = 0
                     AND COALESCE(na.resolvable_notes_count, 0) > 0
                THEN 1 ELSE 0 END                       AS eligible,
           CASE WHEN d.individual_note = 1 THEN 'individual_note'
                WHEN COALESCE(na.notes_count, 0) = 0 THEN 'no_notes'
                WHEN COALESCE(na.resolvable_notes_count, 0) = 0 THEN 'no_resolvable_notes'
                ELSE NULL END                           AS exclusion_reason,
           COALESCE(na.notes_count, 0)                  AS notes_count,
           COALESCE(na.resolvable_notes_count, 0)       AS resolvable_notes_count,
           COALESCE(na.resolved_notes_count, 0)         AS resolved_notes_count,
           COALESCE(na.unresolved_resolver_notes, 0)    AS unresolved_resolver_notes,
           COALESCE(na.confirmed_resolver_count, 0)     AS confirmed_resolver_count,
           na.single_confirmed_resolver_id,
           na.single_confirmed_resolver_username,
           na.single_confirmed_resolver_actor_type
    FROM discussions AS d
    JOIN merge_requests AS m ON m.mr_id = d.mr_id
    JOIN actors AS a ON a.actor_id = m.author_id
    JOIN projects AS p ON p.project_id = m.project_id
    LEFT JOIN note_agg AS na ON na.discussion_id = d.discussion_id
),
resolved AS (
    SELECT b.*,
           CASE WHEN b.eligible = 1
                     AND b.resolvable_notes_count > 0
                     AND b.resolved_notes_count = b.resolvable_notes_count
                THEN 1 ELSE 0 END                       AS resolved,
           CASE WHEN b.eligible = 1
                     AND b.resolvable_notes_count > 0
                     AND b.resolved_notes_count = b.resolvable_notes_count
                     AND b.unresolved_resolver_notes = 0
                     AND b.confirmed_resolver_count = 1
                THEN b.single_confirmed_resolver_id ELSE NULL END AS confirmed_resolver_id,
           CASE WHEN b.eligible = 1
                     AND b.resolvable_notes_count > 0
                     AND b.resolved_notes_count = b.resolvable_notes_count
                     AND b.unresolved_resolver_notes = 0
                     AND b.confirmed_resolver_count = 1
                THEN b.single_confirmed_resolver_username ELSE NULL END AS confirmed_resolver_username,
           CASE WHEN b.eligible = 1
                     AND b.resolvable_notes_count > 0
                     AND b.resolved_notes_count = b.resolvable_notes_count
                     AND b.unresolved_resolver_notes = 0
                     AND b.confirmed_resolver_count = 1
                THEN b.single_confirmed_resolver_actor_type ELSE NULL END AS confirmed_resolver_actor_type,
           CASE WHEN b.eligible = 0 THEN 'not_eligible'
                WHEN NOT (b.resolvable_notes_count > 0
                          AND b.resolved_notes_count = b.resolvable_notes_count)
                  THEN 'unresolved'
                WHEN b.confirmed_resolver_count > 1 THEN 'ambiguous_resolver'
                WHEN b.unresolved_resolver_notes = 0
                     AND b.confirmed_resolver_count = 1 THEN 'resolved'
                ELSE 'unknown_resolver' END             AS resolver_state
    FROM base AS b
)
SELECT r.discussion_id,
       r.mr_id,
       r.mr_iid,
       r.project_id,
       r.project_path,
       r.group_path,
       r.mr_author_id,
       r.mr_author_actor_type,
       r.mr_author_role,
       r.individual_note,
       r.eligible,
       r.exclusion_reason,
       r.resolved,
       r.notes_count,
       r.resolvable_notes_count,
       r.resolved_notes_count,
       CASE WHEN r.resolved = 1 AND r.confirmed_resolver_id IS NOT NULL
            THEN r.confirmed_resolver_id ELSE NULL END AS resolved_by_id,
       CASE WHEN r.resolved = 1 AND r.confirmed_resolver_id IS NOT NULL
            THEN r.confirmed_resolver_username ELSE NULL END AS resolved_by_username,
       CASE WHEN r.resolved = 1 AND r.confirmed_resolver_id IS NOT NULL
            THEN r.confirmed_resolver_actor_type ELSE NULL END AS resolved_by_actor_type,
       CASE WHEN r.resolved = 1 AND r.confirmed_resolver_id IS NOT NULL
            THEN 1 ELSE 0 END                            AS resolved_by_known,
       r.resolver_state,
       CASE WHEN r.resolved = 1 AND r.confirmed_resolver_id IS NOT NULL
                 AND r.confirmed_resolver_id = r.mr_author_id
                 AND r.mr_author_id <> 0
            THEN 1 ELSE 0 END                            AS is_self_resolved,
       CASE WHEN r.resolved = 1 AND r.confirmed_resolver_id IS NOT NULL
                 AND r.confirmed_resolver_id <> r.mr_author_id
            THEN 1 ELSE 0 END                            AS is_external_resolved,
       CASE WHEN r.eligible = 1 AND r.resolved = 1
                 AND r.resolver_state = 'unknown_resolver'
            THEN 1 ELSE 0 END                            AS is_unknown_resolver,
       CASE WHEN r.eligible = 1 AND r.resolved = 1
                 AND r.resolver_state = 'ambiguous_resolver'
            THEN 1 ELSE 0 END                            AS is_ambiguous_resolver
FROM resolved AS r;

-- Одна строка = MR: последний запуск проверок или статус missing, если
-- pipeline у MR нет. История всех запусков остаётся в pipeline_results.
CREATE VIEW v_pipeline_facts AS
WITH ranked AS (
    SELECT p.*,
           ROW_NUMBER() OVER (PARTITION BY p.mr_id ORDER BY p.run_seq DESC) AS rn,
           COUNT(*) OVER (PARTITION BY p.mr_id)                              AS runs_count
    FROM pipeline_results AS p
)
SELECT m.mr_id,
       m.iid                          AS mr_iid,
       m.project_id,
       pj.path_with_namespace         AS project_path,
       pj.group_path,
       m.author_id                    AS mr_author_id,
       a.actor_type                   AS mr_author_actor_type,
       a.role                         AS mr_author_role,
       l.pipeline_id,
       l.run_seq,
       COALESCE(l.runs_count, 0)      AS runs_count,
       CASE WHEN l.pipeline_id IS NULL THEN 0 ELSE 1 END AS has_pipeline,
       COALESCE(l.status, 'missing')      AS status,
       COALESCE(l.lint_status, 'missing') AS lint_status,
       COALESCE(l.test_status, 'missing') AS test_status,
       COALESCE(l.sast_status, 'missing') AS sast_status
FROM merge_requests AS m
JOIN actors AS a ON a.actor_id = m.author_id
JOIN projects AS pj ON pj.project_id = m.project_id
LEFT JOIN ranked AS l ON l.mr_id = m.mr_id AND l.rn = 1;


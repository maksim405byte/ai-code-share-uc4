-- Схема БД data/ai_share.db, контракт данных 1.0.0.
-- Даты хранятся строками в UTC вида YYYY-MM-DDTHH:MM:SSZ, их можно сравнивать как строки.
BEGIN;

CREATE TABLE IF NOT EXISTS actors (
    actor_id             INTEGER PRIMARY KEY,
    username             TEXT NOT NULL UNIQUE,
    name                 TEXT,
    actor_type           TEXT NOT NULL CHECK (actor_type IN ('human', 'ai_agent', 'unknown')),
    role                 TEXT,
    classification_basis TEXT NOT NULL,          -- почему выбран actor_type
    source_actor_type    TEXT,                   -- исходное значение users.actor_type
    is_manual            INTEGER NOT NULL DEFAULT 0 CHECK (is_manual IN (0, 1))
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

COMMIT;

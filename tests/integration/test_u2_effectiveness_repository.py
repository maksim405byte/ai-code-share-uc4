import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pytest

from core.effectiveness import compute_effectiveness
from core.effectiveness_repository import SQLiteEffectivenessRepository
from core.scoring import MetricThreshold, ScoringProfile, compute_score


@pytest.fixture
def fr4_db(tmp_path):
    path = tmp_path / "fr4 # snapshot.db"
    # PR10 column names and view grains. The fixture also provides the proposed PR7 actor.
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE actors (
                actor_id INTEGER PRIMARY KEY, classification_basis TEXT NOT NULL,
                in_source INTEGER NOT NULL DEFAULT 1 CHECK (in_source IN (0, 1))
            );
            INSERT INTO actors (actor_id, classification_basis) VALUES
                (0, 'default:missing_author'), (1, 'users.actor_type=human'),
                (2, 'users.actor_type=ai_agent'), (4, 'users.actor_type=unknown');

            CREATE TABLE mr_facts (
                mr_id INTEGER, project_id INTEGER, mr_iid INTEGER, state TEXT,
                created_at TEXT, author_id INTEGER, actor_type TEXT, role TEXT, release_tag TEXT
            );
            INSERT INTO mr_facts VALUES
                (101, 10, 1, 'merged', '2026-03-05T03:00:00+03:00', 2, 'ai_agent', 'QA', 'v1'),
                (201, 20, 1, 'opened', '2026-03-05T00:00:00Z', 0, 'unknown', NULL, NULL),
                (102, 10, 2, 'closed', '2026-03-05T00:00:00Z', 4, 'unknown', NULL, NULL),
                (202, 20, 2, 'merged', '2026-03-05T00:00:00Z', 1, 'human', 'QA', NULL);
            CREATE VIEW v_mr_facts AS SELECT * FROM mr_facts;

            CREATE TABLE thread_facts (
                discussion_id TEXT, mr_id INTEGER, project_id INTEGER, mr_iid INTEGER,
                individual_note INTEGER, notes_count INTEGER
            );
            INSERT INTO thread_facts VALUES
                ('self', 101, 10, 1, 0, 1), ('individual', 101, 10, 1, 1, 1),
                ('system', 101, 10, 1, 0, 1), ('empty', 101, 10, 1, 0, 0),
                ('known', 201, 20, 1, 0, 1), ('dangling', 201, 20, 1, 0, 1),
                ('service', 201, 20, 1, 0, 1), ('known_unknown_type', 102, 10, 2, 0, 1),
                ('partial', 202, 20, 2, 0, 2);
            CREATE VIEW v_thread_facts AS SELECT * FROM thread_facts;

            CREATE TABLE discussion_notes (
                note_id INTEGER, discussion_id TEXT, mr_id INTEGER, is_system INTEGER,
                resolvable INTEGER, resolved INTEGER, resolved_by_id INTEGER
            );
            INSERT INTO discussion_notes VALUES
                (1, 'self', 101, 0, 1, 1, 2), (2, 'individual', 101, 0, 1, 1, 2),
                (3, 'system', 101, 1, 1, 0, NULL), (4, 'known', 201, 0, 1, 1, 4),
                (5, 'dangling', 201, 0, 1, 1, 99), (6, 'service', 201, 0, 1, 1, 0),
                (7, 'known_unknown_type', 102, 0, 1, 1, 4),
                (8, 'partial', 202, 0, 1, 0, NULL), (9, 'partial', 202, 0, 1, 1, 1);

            CREATE TABLE pipeline_results (
                pipeline_id TEXT, mr_id INTEGER, run_seq INTEGER, status TEXT,
                lint_status TEXT, test_status TEXT, sast_status TEXT
            );
            INSERT INTO pipeline_results VALUES
                ('older', 101, 1, 'success', 'success', 'failed', 'success'),
                ('latest', 101, 2, 'failed', 'skipped', 'success', 'not_configured'),
                ('next', 201, 1, 'success', 'failed', 'running', 'unknown');
            CREATE VIEW v_pipeline_facts AS
            WITH ranked AS (
                SELECT *, ROW_NUMBER() OVER (PARTITION BY mr_id ORDER BY run_seq DESC) AS rn
                FROM pipeline_results
            )
            SELECT m.mr_id, m.project_id, m.mr_iid, p.pipeline_id, p.run_seq,
                   p.pipeline_id IS NOT NULL AS has_pipeline,
                   COALESCE(p.status, 'missing') AS status,
                   COALESCE(p.lint_status, 'missing') AS lint_status,
                   COALESCE(p.test_status, 'missing') AS test_status,
                   COALESCE(p.sast_status, 'missing') AS sast_status
            FROM v_mr_facts AS m LEFT JOIN ranked AS p ON m.mr_id = p.mr_id AND p.rn = 1;
        """)
    return path


def _read(path):
    return SQLiteEffectivenessRepository(path).read_snapshot()


def test_sqlite_fr4_snapshot_preserves_notes_and_picks_latest_pipeline(fr4_db):
    snapshot = _read(fr4_db)
    mrs = {mr.key: mr for mr in snapshot.mrs}
    assert set(mrs) == {(10, 1), (10, 2), (20, 1), (20, 2)}
    assert mrs[(10, 1)].created_at == datetime(2026, 3, 5, tzinfo=UTC)
    assert mrs[(10, 1)].created_at.tzinfo is UTC
    assert mrs[(10, 2)].author_id == 4
    assert mrs[(10, 2)].actor_category == "unknown"
    assert mrs[(20, 1)].author_id is None

    threads = {t.discussion_id: t for t in snapshot.discussions}
    assert len(threads) == 9
    assert threads["empty"].notes == ()
    assert threads["individual"].individual_note is True
    assert len(threads["partial"].notes) == 2
    assert threads["known"].notes[0].resolved_by == 4
    assert threads["dangling"].notes[0].resolved_by is None
    assert threads["service"].notes[0].resolved_by is None

    pipelines = {p.mr_key: (p.lint, p.tests, p.sast) for p in snapshot.pipelines}
    assert pipelines == {
        (10, 1): ("missing", "success", "not_configured"),
        (20, 1): ("failed", "missing", "missing"),
    }

    result = compute_effectiveness(
        snapshot.mrs, discussions=snapshot.discussions, pipelines=snapshot.pipelines,
    )
    metrics = result["totals"]["metrics"]
    assert metrics["E4"]["coverage"] == {"excluded": 3, "resolved": 5, "unresolved": 1}
    assert metrics["E5"]["coverage"] == {"self": 2, "other": 1, "unknown": 2}
    assert metrics["E6"]["coverage"] == {"success": 0, "failed": 1, "missing": 3, "not_configured": 0}
    assert metrics["E7"]["value"] == 1
    assert metrics["E8"]["value"] is None
    scoring = compute_score(result["totals"], profile=ScoringProfile({"E5": 1}, {"E5": MetricThreshold(1, 0.6)}))
    assert scoring["metrics"]["E5"]["coverage_ratio"] == 0.6
    assert scoring["score"] == 40


def test_sqlite_resolves_zero_only_if_classification_identifies_service_actor(fr4_db):
    with closing(sqlite3.connect(fr4_db)) as conn, conn:
        conn.execute("UPDATE actors SET classification_basis='users.actor_type=unknown' WHERE actor_id=0")
    snapshot = _read(fr4_db)
    assert next(mr for mr in snapshot.mrs if mr.key == (20, 1)).author_id == 0
    assert next(t for t in snapshot.discussions if t.discussion_id == "service").notes[0].resolved_by == 0


@pytest.mark.parametrize("in_source, expected_resolver", [(0, None), (1, 99)])
def test_sqlite_only_confirms_resolver_in_current_source(fr4_db, in_source, expected_resolver):
    with closing(sqlite3.connect(fr4_db)) as conn, conn:
        conn.execute(
            "INSERT INTO actors VALUES (99, 'manual_reclassification: prior review', ?)", (in_source,),
        )
    snapshot = _read(fr4_db)
    thread = next(t for t in snapshot.discussions if t.discussion_id == "dangling")
    assert thread.notes[0].resolved_by == expected_resolver


@pytest.mark.parametrize("min_coverage, expected_score", [(0.6, 45.0), (0.7, None)])
def test_actor_history_does_not_change_metrics_or_score(fr4_db, tmp_path, min_coverage, expected_score):
    reused = tmp_path / "reused.db"
    with closing(sqlite3.connect(fr4_db)) as source, closing(sqlite3.connect(reused)) as destination:
        source.backup(destination)
        with destination:
            destination.execute("INSERT INTO actors VALUES (99, 'manual_reclassification: prior review', 0)")

    profile = ScoringProfile({"E1": 1, "E5": 1}, {"E5": MetricThreshold(5, min_coverage)})
    reports = []
    for path in (fr4_db, reused):
        snapshot = _read(path)
        totals = compute_effectiveness(
            snapshot.mrs, discussions=snapshot.discussions, pipelines=snapshot.pipelines,
        )["totals"]
        e5 = totals["metrics"]["E5"]
        assert e5 == {
            "numerator": 2, "denominator": 5, "value": 0.4,
            "coverage": {"self": 2, "other": 1, "unknown": 2},
        }
        score = compute_score(totals, profile=profile)
        assert score["metrics"]["E5"]["coverage_ratio"] == 0.6
        assert score["score"] == expected_score
        reports.append((totals, score))

    assert reports[0] == reports[1]


def test_sqlite_reads_legacy_actors_without_presence_column(fr4_db):
    expected = _read(fr4_db)
    with closing(sqlite3.connect(fr4_db)) as conn, conn:
        conn.execute("ALTER TABLE actors DROP COLUMN in_source")

    assert _read(fr4_db) == expected


def test_missing_sqlite_contract_has_actionable_error(tmp_path):
    path = tmp_path / "uc4.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE actors (actor_id INTEGER, classification_basis TEXT)")
    with pytest.raises(ValueError, match="FR-4.*v_mr_facts"):
        _read(path)


@pytest.mark.parametrize("sql, message", [
    (
        """INSERT INTO mr_facts SELECT 103, 10, 1, state, created_at, author_id, actor_type, role, release_tag
           FROM mr_facts WHERE mr_id = 101""",
        "Duplicate MR key",
    ),
    ("INSERT INTO thread_facts VALUES ('empty', 201, 20, 1, 0, 0)", "Duplicate discussion"),
    ("INSERT INTO thread_facts VALUES ('orphan', 999, 90, 1, 0, 0)", "Discussion.*unknown MR"),
    ("UPDATE discussion_notes SET discussion_id='orphan' WHERE note_id=1", "Note.*unknown discussion"),
    ("UPDATE discussion_notes SET mr_id=201 WHERE note_id=1", "Note.*MR"),
    ("INSERT INTO discussion_notes SELECT * FROM discussion_notes WHERE note_id=1", "Duplicate note"),
    ("UPDATE thread_facts SET notes_count=10 WHERE discussion_id='self'", "notes_count"),
    (
        """DROP VIEW v_pipeline_facts;
           CREATE VIEW v_pipeline_facts AS SELECT 999 AS mr_id, 90 AS project_id, 1 AS mr_iid,
               1 AS has_pipeline, 1 AS run_seq, 'success' AS lint_status, 'success' AS test_status,
               'success' AS sast_status""",
        "Pipeline.*unknown MR",
    ),
])
def test_sqlite_invalid_relations_are_rejected(fr4_db, sql, message):
    with closing(sqlite3.connect(fr4_db)) as conn:
        conn.executescript(sql)
    with pytest.raises(ValueError, match=message):
        _read(fr4_db)


def test_sqlite_detects_orphan_hidden_by_inner_join(fr4_db):
    with closing(sqlite3.connect(fr4_db)) as conn:
        conn.executescript("""
            CREATE TABLE merge_requests (mr_id INTEGER PRIMARY KEY);
            CREATE TABLE discussions (mr_id INTEGER REFERENCES merge_requests (mr_id));
            INSERT INTO discussions VALUES (99);
        """)
    with pytest.raises(ValueError, match="Orphan FR-4 row in discussions"):
        _read(fr4_db)


def test_sqlite_snapshot_is_read_only_and_consistent_across_concurrent_commit(fr4_db, monkeypatch):
    connect = sqlite3.connect
    with closing(connect(fr4_db)) as writer:
        assert writer.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal"
        committed = False

        def connect_reader(database, *, uri=False):
            assert database.endswith("?mode=ro") and uri
            conn = connect(database, uri=uri)
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                conn.execute("DELETE FROM mr_facts")
            conn.rollback()

            def commit_change(query):
                nonlocal committed
                if not committed and "FROM v_thread_facts" in query:
                    with writer:
                        writer.execute("UPDATE pipeline_results SET test_status='failed' WHERE pipeline_id='latest'")
                    committed = True

            conn.set_trace_callback(commit_change)
            return conn

        with monkeypatch.context() as scoped_patch:
            scoped_patch.setattr(sqlite3, "connect", connect_reader)
            during_update = _read(fr4_db)
        assert committed
        after_commit = _read(fr4_db)

    assert next(row for row in during_update.pipelines if row.mr_key == (10, 1)).tests == "success"
    assert next(row for row in after_commit.pipelines if row.mr_key == (10, 1)).tests == "failed"

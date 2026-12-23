"""Подключение к SQLite, транзакции и служебные функции."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(path: str | Path) -> sqlite3.Connection:
    """Соединение с включёнными внешними ключами и ручным управлением транзакциями."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _schema_statements() -> list[str]:
    """Разбить schema.sql на операторы без неявного COMMIT (executescript его делает)."""
    text = SCHEMA_PATH.read_text(encoding="utf-8")
    lines = [
        line for line in text.splitlines(keepends=True) if not line.lstrip().startswith("--")
    ]
    statements: list[str] = []
    buffer = ""
    for line in lines:
        buffer += line
        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            if statement:
                statements.append(statement)
            buffer = ""
    if buffer.strip():
        raise ValueError("Незавершённый оператор в etl/schema.sql")
    return statements


def apply_schema(conn: sqlite3.Connection) -> None:
    """Применить схему и миграции атомарно.

    Если соединение уже внутри транзакции загрузки, схема откатывается вместе
    с данными. Иначе открываем собственную транзакцию.
    """
    own_transaction = not conn.in_transaction
    if own_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        # Старые БД (до 1.1.0) не знают колонку actors.in_source. Добавляем её до
        # пересоздания представлений, иначе CREATE VIEW не найдёт колонку.
        has_actors = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'actors'"
        ).fetchone()
        if has_actors is not None:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(actors)")}
            if "in_source" not in columns:
                conn.execute(
                    "ALTER TABLE actors ADD COLUMN in_source INTEGER NOT NULL DEFAULT 1"
                    " CHECK (in_source IN (0, 1))"
                )
        for statement in _schema_statements():
            conn.execute(statement)
        if own_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if own_transaction and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Всё или ничего: любая ошибка, в том числе при COMMIT, откатывает изменения."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def read_meta(conn: sqlite3.Connection) -> dict[str, str]:
    """Версия контракта, SHA-256 источника, время загрузки и статус проверок."""
    return {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM meta")}


def utc_iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_now() -> str:
    return utc_iso(datetime.now(UTC))

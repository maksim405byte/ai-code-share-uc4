"""Классификация акторов (FR-2) и переклассификация с журналом (FR-10).

Тип определяется только по явной маркировке users.actor_type.
Имя пользователя (например, ai-*-bot) не учитывается.

Запуск:
    python -m etl.classify set ci-runner ai_agent --reason "Подтверждено куратором"
    python -m etl.classify reset ci-runner --reason "Отмена ручного решения"
    python -m etl.classify log
"""

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Any

from etl import db
from etl.config import DEFAULT_DB, UNKNOWN_AUTHOR_ID

ACTOR_TYPES = ("human", "ai_agent", "unknown")


def classify(raw: Any) -> tuple[str, str]:
    """Вернуть (actor_type, classification_basis) по значению users.actor_type."""
    value = raw.strip().lower() if isinstance(raw, str) else raw
    if value is None or value == "":
        return "unknown", "default:missing_marking"
    if value in ACTOR_TYPES:
        return value, f"users.actor_type={value}"
    return "unknown", f"default:unrecognized_value users.actor_type={raw!r}"


def log_change(
    conn: sqlite3.Connection, actor_id: int, old_type: str, new_type: str, reason: str
) -> None:
    conn.execute(
        "INSERT INTO actor_classification_log (actor_id, old_type, new_type, reason, changed_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (actor_id, old_type, new_type, reason, db.utc_now()),
    )


def find_actor(conn: sqlite3.Connection, actor: int | str) -> sqlite3.Row:
    """Найти актора по числовому id или username."""
    by_id = isinstance(actor, int) or str(actor).lstrip("-").isdigit()
    column = "actor_id" if by_id else "username"
    row = conn.execute(f"SELECT * FROM actors WHERE {column} = ?", (actor,)).fetchone()
    if row is None:
        raise LookupError(f"Актор не найден: {actor}")
    return row


def _forbid_service_actor(row: sqlite3.Row) -> None:
    if row["actor_id"] == UNKNOWN_AUTHOR_ID:
        raise ValueError("Служебный актор «Автор не указан» всегда unknown, менять его нельзя")


def _require_reason(reason: str) -> str:
    reason = reason.strip()
    if not reason:
        raise ValueError("Нужно указать причину переклассификации")
    return reason


def reclassify(conn: sqlite3.Connection, actor: int | str, new_type: str, reason: str) -> bool:
    """Задать тип вручную. MR не меняются. False, если тип уже такой."""
    if new_type not in ACTOR_TYPES:
        raise ValueError(f"Недопустимый тип {new_type!r}, ожидается один из {ACTOR_TYPES}")
    reason = _require_reason(reason)
    with db.transaction(conn):
        row = find_actor(conn, actor)
        _forbid_service_actor(row)
        if row["actor_type"] == new_type:
            return False
        conn.execute(
            "UPDATE actors SET actor_type = ?, classification_basis = ?, is_manual = 1"
            " WHERE actor_id = ?",
            (new_type, f"manual_reclassification: {reason}", row["actor_id"]),
        )
        log_change(conn, row["actor_id"], row["actor_type"], new_type, reason)
    return True


def reset_classification(conn: sqlite3.Connection, actor: int | str, reason: str) -> bool:
    """Снять ручное решение и вернуться к маркировке источника."""
    reason = _require_reason(reason)
    with db.transaction(conn):
        row = find_actor(conn, actor)
        _forbid_service_actor(row)
        if not row["is_manual"]:
            return False
        actor_type, basis = classify(row["source_actor_type"])
        conn.execute(
            "UPDATE actors SET actor_type = ?, classification_basis = ?, is_manual = 0"
            " WHERE actor_id = ?",
            (actor_type, basis, row["actor_id"]),
        )
        log_change(conn, row["actor_id"], row["actor_type"], actor_type, reason)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Переклассификация акторов")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    commands = parser.add_subparsers(dest="command", required=True)
    set_cmd = commands.add_parser("set", help="задать тип вручную")
    set_cmd.add_argument("actor", help="id или username")
    set_cmd.add_argument("actor_type", choices=ACTOR_TYPES)
    set_cmd.add_argument("--reason", required=True)
    reset_cmd = commands.add_parser("reset", help="вернуться к маркировке источника")
    reset_cmd.add_argument("actor", help="id или username")
    reset_cmd.add_argument("--reason", required=True)
    commands.add_parser("log", help="показать журнал")
    args = parser.parse_args(argv)

    if not args.db.exists():
        print(f"Нет базы {args.db}. Сначала выполните: python -m etl.load", file=sys.stderr)
        return 2

    conn = db.connect(args.db)
    try:
        if args.command == "log":
            for row in conn.execute("SELECT * FROM actor_classification_log ORDER BY log_id"):
                print(
                    f"{row['changed_at']}  actor_id={row['actor_id']}  "
                    f"{row['old_type']} -> {row['new_type']}  {row['reason']}"
                )
            return 0
        if args.command == "set":
            changed = reclassify(conn, args.actor, args.actor_type, args.reason)
        else:
            changed = reset_classification(conn, args.actor, args.reason)
        print("Классификация обновлена" if changed else "Изменений нет")
        return 0
    except (LookupError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())

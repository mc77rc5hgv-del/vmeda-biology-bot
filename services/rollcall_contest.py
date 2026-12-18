"""Конфигурация и журнал группового голосования на диске бота."""

import hashlib
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

CONTEST_ID = re.compile(r"[a-z0-9-]{1,24}")
DEFAULT_GROUPS = (
    *(f"25-ЛД-{n}" for n in range(1, 41)),
    *(f"25-СТ-{n}" for n in range(31, 35)),
)


def is_configured() -> bool:
    return os.environ.get("ROLLCALL_CONTEST_ENABLED", "").strip() == "1"


@dataclass(frozen=True)
class Contest:
    id: str
    groups: dict[str, str]
    ends_at: datetime | None

    def is_open(self) -> bool:
        return self.ends_at is None or time.time() < self.ends_at.timestamp()


def configured_contest(*, preview: bool = False) -> Contest | None:
    if not preview and not is_configured():
        return None
    contest_id = os.environ.get("ROLLCALL_CONTEST_ID", "winter-2027").strip()
    if not CONTEST_ID.fullmatch(contest_id):
        raise ValueError("Invalid ROLLCALL_CONTEST_ID")

    labels = os.environ.get("ROLLCALL_CONTEST_GROUPS", "")
    names = [name.strip() for name in labels.split(",")] if labels.strip() else DEFAULT_GROUPS
    if len(names) > 90 or any(not name or len(name) > 32 or not name.isprintable() for name in names):
        raise ValueError("Invalid ROLLCALL_CONTEST_GROUPS")
    # Ключ зависит от названия группы. Перестановка списка не меняет ссылки и голоса.
    groups = {hashlib.sha256(name.encode()).hexdigest()[:12]: name for name in names}
    if len(groups) != len(names):
        raise ValueError("Duplicate ROLLCALL_CONTEST_GROUPS")

    deadline = os.environ.get("ROLLCALL_CONTEST_ENDS_AT", "").strip()
    ends_at = datetime.fromisoformat(deadline) if deadline else None
    if ends_at and ends_at.utcoffset() is None:
        raise ValueError("ROLLCALL_CONTEST_ENDS_AT must include a time zone")
    return Contest(contest_id, groups, ends_at)


@contextmanager
def _connection(directory):
    path = Path(directory) / "rollcall_votes.sqlite3"
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS vote (
                contest_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                group_key TEXT NOT NULL,
                PRIMARY KEY (contest_id, user_id)
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS vote_group ON vote (contest_id, group_key, user_id)")
        yield db


def counts(directory, contest_id: str) -> dict[str, int]:
    with _connection(directory) as db:
        return dict(db.execute(
            "SELECT group_key, COUNT(*) FROM vote WHERE contest_id = ? GROUP BY group_key",
            (contest_id,),
        ))


def group_status(directory, contest_id: str, group_key: str, user_id: int) -> tuple[int, str | None]:
    with _connection(directory) as db:
        total = db.execute(
            "SELECT COUNT(*) FROM vote WHERE contest_id = ? AND group_key = ?", (contest_id, group_key)
        ).fetchone()[0]
        row = db.execute(
            "SELECT group_key FROM vote WHERE contest_id = ? AND user_id = ?", (contest_id, user_id)
        ).fetchone()
        return total, row[0] if row else None


def cast_vote(directory, contest: Contest, group_key: str, user_id: int) -> bool | None:
    """True для нового голоса, False для повтора, None если приём завершён."""
    if group_key not in contest.groups:
        raise ValueError("Unknown contest group")
    with _connection(directory) as db:
        # Проверяем дедлайн после захвата блокировки записи.
        db.execute("BEGIN IMMEDIATE")
        if not contest.is_open():
            return None
        result = db.execute(
            "INSERT INTO vote (contest_id, user_id, group_key) VALUES (?, ?, ?) "
            "ON CONFLICT(contest_id, user_id) DO NOTHING",
            (contest.id, user_id, group_key),
        )
        return result.rowcount == 1


def voters_page(directory, contest_id: str, group_key: str, page: int, page_size: int):
    with _connection(directory) as db:
        db.execute("BEGIN")
        total = db.execute(
            "SELECT COUNT(*) FROM vote WHERE contest_id = ? AND group_key = ?", (contest_id, group_key)
        ).fetchone()[0]
        last_page = max(0, (total - 1) // page_size)
        page = max(0, min(page, last_page))
        rows = db.execute(
            "SELECT user_id FROM vote WHERE contest_id = ? AND group_key = ? ORDER BY user_id LIMIT ? OFFSET ?",
            (contest_id, group_key, page_size, page * page_size),
        )
        return total, page, last_page, [row[0] for row in rows]

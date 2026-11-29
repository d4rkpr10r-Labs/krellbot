"""Krell's local conversation store: one thread, the profile and token usage.

Everything lives in ``<home>/krell.sqlite`` (WAL, mode 0600). Nothing here
touches the network or the keychain. ``clear()`` removes the messages and the
profile and starts a new conversation; the ``usage`` rows survive it, so the
monthly token count cannot be reset by clearing. Only the conversation count
starts again.

A ``usage`` row is one provider call (M39.8): the connection and model it went
to, and either the tokens the provider reported (``reported = 1``) or none at
all (``reported = 0``, both counts NULL, never 0) when the provider did not
report them. The table refuses any other mix. Token totals, and so the token
budget, count reported rows only. Rows written before M39.8 read as reported,
with the connection and model unknown (NULL).
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from krellbot.storage.database import (
    StoreCorrupt,
    StoreError,
    _classify_operational_error,
)

Role = Literal["user", "assistant", "tool", "notice"]
Mode = Literal["standard", "advanced"]

_ROLES = frozenset({"user", "assistant", "tool", "notice"})
_MODES = frozenset({"standard", "advanced"})
_SQLITE_HEADER = b"SQLite format 3\x00"
_SIDE_SUFFIXES = ("", "-wal", "-shm")


@dataclass(frozen=True)
class StoredMessage:
    id: int
    role: str
    payload: dict[str, Any]
    ts: int


@dataclass(frozen=True)
class Profile:
    mode: str | None
    answers: dict[str, Any]


def _month_bounds(now: int) -> tuple[int, int]:
    """Start (inclusive) and end (exclusive) of the UTC calendar month of ``now``."""
    moment = datetime.fromtimestamp(now, tz=timezone.utc)
    start = datetime(moment.year, moment.month, 1, tzinfo=timezone.utc)
    if moment.month == 12:
        end = datetime(moment.year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        end = datetime(moment.year, moment.month + 1, 1, tzinfo=timezone.utc)
    return int(start.timestamp()), int(end.timestamp())


# One provider call. ``reported`` says whether the provider reported its tokens: then both counts
# are there; otherwise neither is (NULL, never 0). The CHECK keeps any other mix out of the table.
_USAGE_COLUMNS = (
    "id INTEGER PRIMARY KEY AUTOINCREMENT, input_tokens INTEGER, output_tokens INTEGER, "
    "ts INTEGER NOT NULL, cleared INTEGER NOT NULL DEFAULT 0, connection_id TEXT, model_id TEXT, "
    "reported INTEGER NOT NULL DEFAULT 1, "
    "CHECK ((reported = 1 AND input_tokens IS NOT NULL AND output_tokens IS NOT NULL "
    "AND input_tokens >= 0 AND output_tokens >= 0) "
    "OR (reported = 0 AND input_tokens IS NULL AND output_tokens IS NULL))"
)


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")]


def _migrate_usage(conn: sqlite3.Connection) -> None:
    """Rebuild a pre-M39.8 ``usage`` table with the connection, model and ``reported`` columns.

    Its counts were NOT NULL, and SQLite cannot drop that in place, so the rows
    are copied into a new table, ids and ``cleared`` included, and read as
    reported with the connection and model unknown. One transaction, checked
    again inside it, so two openers at once migrate it once.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        if "reported" not in _columns(conn, "usage"):
            conn.execute("DROP TABLE IF EXISTS usage_migrating")
            conn.execute(f"CREATE TABLE usage_migrating ({_USAGE_COLUMNS})")
            conn.execute(
                "INSERT INTO usage_migrating (id, input_tokens, output_tokens, ts, cleared, reported) "
                "SELECT id, input_tokens, output_tokens, ts, cleared, 1 FROM usage ORDER BY id"
            )
            conn.execute("DROP TABLE usage")
            conn.execute("ALTER TABLE usage_migrating RENAME TO usage")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


class ConversationStore:
    def __init__(self, home: Path, *, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(home) / "krell.sqlite"
        self._clock = clock
        self._lock = threading.Lock()
        with self._connection():
            pass

    def _now(self) -> int:
        return int(self._clock())

    def _secure(self) -> None:
        for suffix in _SIDE_SUFFIXES:
            try:
                os.chmod(f"{self.path}{suffix}", 0o600)
            except FileNotFoundError:
                continue
            except OSError:
                if os.name == "nt":
                    continue
                raise

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists():
                with open(self.path, "rb") as handle:
                    header = handle.read(16)
                if header not in {b"", _SQLITE_HEADER}:
                    raise StoreCorrupt("database header is not sqlite")
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
                conn = sqlite3.connect(self.path, isolation_level=None, timeout=5.0)
            except (sqlite3.DatabaseError, OSError) as exc:
                raise StoreCorrupt(f"store open failed: {exc}") from exc
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                self._migrate(conn)
                self._secure()
                yield conn
                self._secure()
            except sqlite3.OperationalError as exc:
                raise _classify_operational_error(exc) from exc
            except sqlite3.DatabaseError as exc:
                raise StoreCorrupt(f"store unreadable: {exc}") from exc
            finally:
                conn.close()

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS messages ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL, "
            "payload TEXT NOT NULL, ts INTEGER NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS profile ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), mode TEXT, answers TEXT NOT NULL)"
        )
        conn.execute(f"CREATE TABLE IF NOT EXISTS usage ({_USAGE_COLUMNS})")
        if "reported" not in _columns(conn, "usage"):
            _migrate_usage(conn)

    def append(self, role: Role, payload: dict[str, Any]) -> int:
        if role not in _ROLES:
            raise ValueError(f"unknown role: {role!r}")
        if not isinstance(payload, dict):
            raise ValueError("payload must be a JSON object")  # noqa: TRY004
        text = json.dumps(payload, sort_keys=True)
        ts = self._now()
        with self._connection() as conn:
            cur = conn.execute("INSERT INTO messages (role, payload, ts) VALUES (?, ?, ?)", (role, text, ts))
            return int(cur.lastrowid)

    def history(self) -> list[StoredMessage]:
        with self._connection() as conn:
            rows = conn.execute("SELECT id, role, payload, ts FROM messages ORDER BY id").fetchall()
        return [StoredMessage(int(r["id"]), str(r["role"]), json.loads(r["payload"]), int(r["ts"])) for r in rows]

    def set_profile(self, *, mode: Mode | None = None, answers: dict[str, Any] | None = None) -> None:
        if mode is not None and mode not in _MODES:
            raise ValueError(f"unknown mode: {mode!r}")
        if answers is not None and not isinstance(answers, dict):
            raise ValueError("answers must be a JSON object")
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT mode, answers FROM profile WHERE id = 1").fetchone()
                new_mode = mode if mode is not None else (row["mode"] if row else None)
                new_answers = (
                    json.dumps(answers, sort_keys=True) if answers is not None else (row["answers"] if row else "{}")
                )
                conn.execute(
                    "INSERT OR REPLACE INTO profile (id, mode, answers) VALUES (1, ?, ?)",
                    (new_mode, new_answers),
                )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    def profile(self) -> Profile:
        with self._connection() as conn:
            row = conn.execute("SELECT mode, answers FROM profile WHERE id = 1").fetchone()
        if row is None:
            return Profile(mode=None, answers={})
        return Profile(mode=row["mode"], answers=json.loads(row["answers"]))

    def record_usage(
        self,
        input_tokens: int,
        output_tokens: int,
        *,
        ts: int,
        connection_id: str | None = None,
        model_id: str | None = None,
    ) -> None:
        """One provider call whose tokens the provider reported."""
        if input_tokens < 0 or output_tokens < 0:
            raise ValueError("token counts cannot be negative")
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO usage (input_tokens, output_tokens, ts, connection_id, model_id, reported) "
                "VALUES (?, ?, ?, ?, ?, 1)",
                (int(input_tokens), int(output_tokens), int(ts), connection_id, model_id),
            )

    def record_unreported_usage(
        self, *, ts: int, connection_id: str | None = None, model_id: str | None = None
    ) -> None:
        """One provider call the provider did not report: no token counts at all, never zeros."""
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO usage (input_tokens, output_tokens, ts, connection_id, model_id, reported) "
                "VALUES (NULL, NULL, ?, ?, ?, 0)",
                (int(ts), connection_id, model_id),
            )

    def conversation_tokens(self) -> int:
        """Reported tokens of this conversation's calls (the token budget's count)."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM usage WHERE cleared = 0 AND reported = 1"
            ).fetchone()
        return int(row[0])

    def month_tokens(self, *, now: int) -> int:
        """Reported tokens of the UTC calendar month of ``now``, cleared conversations included."""
        start, end = _month_bounds(now)
        with self._connection() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM usage "
                "WHERE reported = 1 AND ts >= ? AND ts < ?",
                (start, end),
            ).fetchone()
        return int(row[0])

    def last_usage(self) -> dict[str, Any] | None:
        """This conversation's latest call (``cleared`` rows excluded), or None when it has none yet.

        ``{"reported", "input_tokens", "output_tokens", "connection_id", "model_id"}``;
        the counts are None for an unreported call.
        """
        with self._connection() as conn:
            row = conn.execute(
                "SELECT reported, input_tokens, output_tokens, connection_id, model_id FROM usage "
                "WHERE cleared = 0 ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return {
            "reported": bool(row["reported"]),
            "input_tokens": row["input_tokens"],
            "output_tokens": row["output_tokens"],
            "connection_id": row["connection_id"],
            "model_id": row["model_id"],
        }

    def usage_summary(self, *, since: int) -> list[dict[str, Any]]:
        """Calls at or after ``since``, cleared conversations included, grouped by connection and model.

        Each group has the reported input and output tokens (None when none of
        its calls was reported: unknown, never zero), how many calls were
        reported and how many were not. Old rows group under a NULL connection
        and model. Ordered by model, with the unknown model last.
        """
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT connection_id, model_id, "
                "SUM(CASE WHEN reported = 1 THEN input_tokens END) AS input_tokens, "
                "SUM(CASE WHEN reported = 1 THEN output_tokens END) AS output_tokens, "
                "SUM(CASE WHEN reported = 1 THEN 1 ELSE 0 END) AS reported_calls, "
                "SUM(CASE WHEN reported = 0 THEN 1 ELSE 0 END) AS unreported_calls "
                "FROM usage WHERE ts >= ? GROUP BY connection_id, model_id "
                "ORDER BY model_id IS NULL, model_id, connection_id IS NULL, connection_id",
                (int(since),),
            ).fetchall()
        return [
            {
                "connection_id": row["connection_id"],
                "model_id": row["model_id"],
                "input_tokens": None if row["input_tokens"] is None else int(row["input_tokens"]),
                "output_tokens": None if row["output_tokens"] is None else int(row["output_tokens"]),
                "reported_calls": int(row["reported_calls"]),
                "unreported_calls": int(row["unreported_calls"]),
            }
            for row in rows
        ]

    def clear(self) -> None:
        """Remove messages and profile in one transaction; usage rows stay."""
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("DELETE FROM messages")
                conn.execute("DELETE FROM profile")
                conn.execute("UPDATE usage SET cleared = 1")
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise


__all__ = ["ConversationStore", "Profile", "StoreError", "StoredMessage"]

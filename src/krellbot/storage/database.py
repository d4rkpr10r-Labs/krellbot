"""SQLite operational store. Not a journal cutover.

The store is the boundary between ``run.tick`` (and the Outbox) and the
underlying SQLite file. Every fault it sees becomes a typed
``StoreError`` subclass — ``StoreBusy``, ``StoreCorrupt``, or ``StoreFull``
— so callers can fail closed with a specific reason instead of catching
a raw ``sqlite3`` error or a generic ``RuntimeError``. Callers see the
typed error; nothing else.
"""

from __future__ import annotations

import errno
import json
import sqlite3
import threading
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path


class StoreError(RuntimeError):
    """Base class for every OperationalStore fault.

    Subclasses keep their existing ``code`` so the audit/reason pipeline
    can switch on the typed error. A raw ``sqlite3`` error never escapes
    the store; the only way to see one is to ``OperationalStore.connect``
    inside a test that intentionally bypasses the wrapper.
    """

    code = "store_error"


class StoreBusy(StoreError):
    """Another writer holds the in-process lock or the SQLite lock."""

    code = "store_busy"


class StoreCorrupt(StoreError):
    """The store bytes are not a SQLite file or the schema is unreadable."""

    code = "store_corrupt"


class StoreFull(StoreError):
    """The store reported the disk/database is full."""

    code = "store_full"


def _classify_operational_error(exc: sqlite3.OperationalError) -> StoreError:
    """Map a single ``sqlite3.OperationalError`` to a typed ``StoreError``.

    The match is message-based: SQLite does not surface a typed code for
    "busy", "full", or "corrupt" in the Python DB-API; the same shape
    appears across CPython versions. Lowercased substring match keeps
    the call site resilient to language differences in the engine.
    """
    message = str(exc).lower()
    if "full" in message:
        return StoreFull(f"store full: {exc}")
    if "locked" in message or "busy" in message:
        return StoreBusy(f"store busy: {exc}")
    if "malformed" in message or "not a database" in message:
        return StoreCorrupt(f"store corrupt: {exc}")
    return StoreCorrupt(f"store corrupt: {exc}")


_scope = threading.local()


@contextmanager
def tick_store_scope():
    """Release this tick's stores when it returns or raises, on the creating thread.

    A tick makes short-lived stores at several layers. SQLite statement cycles
    otherwise keep their connections alive until an unrelated collection,
    which can checkpoint the tick's writes in the middle of a later read.
    """
    previous = getattr(_scope, "closers", None)
    with ExitStack() as closers:
        _scope.closers = closers
        try:
            yield
        finally:
            _scope.closers = previous


# Shared verbatim by the expression index and its point lookups. Unattributable
# evidence always participates. Never trust a missing body as a different pair.
# SQLite chooses the first duplicate key, whereas json.loads chooses the
# last. Remove one occurrence before trusting a key for exclusion. Escaped
# keys are not uniformly decoded by older SQLite versions.
_ORDER_SCOPE = r"""
CASE
  WHEN NOT json_valid(payload) THEN '?'
  WHEN instr(payload, '\u') > 0 THEN '?'
  WHEN json_type(json_remove(payload,'$.mode'),'$.mode') IS NOT NULL
    OR json_type(json_remove(payload,'$.venue'),'$.venue') IS NOT NULL
    OR json_type(json_remove(payload,'$.body'),'$.body') IS NOT NULL
    OR json_type(json_remove(payload,'$.coid'),'$.coid') IS NOT NULL THEN 'ambiguous'
  WHEN CASE WHEN json_type(payload,'$.body')='text' AND json_valid(json_extract(payload,'$.body'))
       THEN json_type(json_remove(json_extract(payload,'$.body'),'$.pair'),'$.pair') IS NOT NULL
       ELSE 0 END THEN 'ambiguous'
  WHEN kind = 'intent_resolved' THEN
    CASE WHEN json_type(payload,'$.coid') = 'text' AND trim(json_extract(payload,'$.coid')) != ''
         THEN 'resolved:' || json_extract(payload,'$.coid') ELSE '?' END
  WHEN json_extract(payload,'$.mode') = 'live' THEN 'live'
  ELSE json_array(
    CASE WHEN json_type(payload,'$.venue') = 'text' AND trim(json_extract(payload,'$.venue')) != ''
         THEN json_extract(payload,'$.venue') END,
    CASE WHEN json_type(payload,'$.body') = 'text' AND json_valid(json_extract(payload,'$.body'))
         THEN CASE WHEN json_type(json_extract(payload,'$.body'),'$.pair') = 'text'
                        AND trim(json_extract(json_extract(payload,'$.body'),'$.pair')) != ''
                   THEN json_extract(json_extract(payload,'$.body'),'$.pair') END END)
END
"""
_ORDER_KINDS = "kind IN ('outbox', 'intent_resolved')"


class OperationalStore:
    """One writer. Migrations are idempotent. A failed transaction rolls back.

    ``connect`` and ``transaction`` translate every fault into a typed
    ``StoreError``. The in-process lock is always released: a translation
    failure path still runs the ROLLBACK statement and clears
    ``_held``/``_write`` so a following ``transaction()`` succeeds.
    """

    def __init__(self, path: Path, *, order_history_limits: tuple[str, str, int, int, int] | None = None) -> None:
        self._order_history_limits = order_history_limits
        self.path = Path(path)
        self._write = threading.Lock()
        self._held = False
        self._local = threading.local()
        # Register on construction, never on use of a caller-owned store.
        if (closers := getattr(_scope, "closers", None)) is not None:
            closers.callback(self._close_local)

    def _close_local(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            del self._local.conn
            conn.close()

    def connect(self) -> sqlite3.Connection:
        existing = getattr(self._local, "conn", None)
        if existing is not None:
            return existing
        if self.path.exists():
            # Only identify the file here. SQLite validates the schema below.
            with self.path.open("rb", buffering=0) as database:
                if database.read(16) not in {b"", b"SQLite format 3\x00"}:
                    raise StoreCorrupt("database header is not sqlite")
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            conn = sqlite3.connect(self.path, isolation_level=None, timeout=0.05, check_same_thread=False)
        except (sqlite3.DatabaseError, OSError) as exc:
            raise StoreCorrupt(f"store open failed: {exc}") from exc
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA journal_mode=WAL")
            self._migrate(conn)
            self._local.conn = conn
        except sqlite3.OperationalError as exc:
            raise _classify_operational_error(exc) from exc
        except sqlite3.DatabaseError as exc:
            raise StoreCorrupt(f"store schema unreadable: {exc}") from exc
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise StoreFull(f"store open failed: {exc}") from exc
            raise StoreCorrupt(f"store open failed: {exc}") from exc
        finally:
            if getattr(self._local, "conn", None) is not conn:
                conn.close()
        return conn

    def _migrate(self, conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY)")
        row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        current = int(row[0] or 0)
        if current < 1:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ledger (
                    id INTEGER PRIMARY KEY,
                    kind TEXT NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
            conn.execute("INSERT INTO schema_migrations (version) VALUES (1)")

        # Existing homes acquire this partial index at the normal store open.
        # Audit traffic must never crowd order evidence out of a bounded read.
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ledger_order_history ON ledger(id) WHERE kind IN ('outbox', 'intent_resolved')"
        )

        conn.execute(
            f"CREATE INDEX IF NOT EXISTS ledger_order_scope_v2 ON ledger(({_ORDER_SCOPE})) WHERE {_ORDER_KINDS}"
        )
        # An unreleased build of this change indexed an earlier scope under
        # this name. Nothing reads it, and every write would keep it up.
        conn.execute("DROP INDEX IF EXISTS ledger_order_scope")

    def transaction(self):
        return _Write(self)

    def _read_order_history(
        self, venue: str, pair: str, max_rows: int, max_record: int, remaining: int
    ) -> list[tuple[int, str, str]]:
        rows: list[tuple[int, str, str]] = []
        # Probe the exact market and both kinds of missing attribution. A
        # resolution matters only for a pending intent in this snapshot.
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)) as db:
            db.execute("BEGIN")

            def read_scope(key: str) -> None:
                nonlocal remaining
                cursor = db.execute(
                    f"""
                    SELECT id, kind, CASE WHEN length(CAST(payload AS BLOB)) <= ? THEN payload END
                    FROM ledger INDEXED BY ledger_order_scope_v2
                    WHERE {_ORDER_KINDS} AND ({_ORDER_SCOPE}) = ? LIMIT ?
                    """,
                    (max_record, key, max_rows - len(rows) + 1),
                )
                for row_id, kind, payload in cursor:
                    if len(rows) >= max_rows or not isinstance(payload, str):
                        raise StoreError("order history unavailable or over budget")
                    remaining -= len(payload.encode("utf-8"))
                    if remaining < 0:
                        raise StoreError("order history exceeds byte budget")
                    rows.append((row_id, kind, payload))

            read_scope("ambiguous")
            if rows:
                raise StoreError("ambiguous order scope")
            read_scope("?")
            for market in (venue, None):
                for symbol in (pair, None):
                    key = db.execute("SELECT json_array(?,?)", (market, symbol)).fetchone()[0]
                    read_scope(key)
            pending = set()
            for _, kind, payload in rows:
                if kind == "outbox":
                    record = json.loads(payload)
                    if isinstance(record, dict) and record.get("sent") is False and isinstance(record.get("coid"), str):
                        pending.add(record["coid"])
            for coid in pending:
                read_scope("resolved:" + coid)
        return sorted(rows)

    def read_ledger(self) -> list[tuple[int, str, str]]:
        if self._order_history_limits is not None:
            return self._read_order_history(*self._order_history_limits)
        conn = self.connect()
        rows = conn.execute("SELECT id, kind, payload FROM ledger ORDER BY id").fetchall()
        return [(int(row["id"]), str(row["kind"]), str(row["payload"])) for row in rows]


class _Write:
    def __init__(self, store: OperationalStore) -> None:
        self._store = store

    def __enter__(self) -> sqlite3.Connection:
        if not self._store._write.acquire(blocking=False):
            raise StoreBusy("another writer holds this store")
        self._store._held = True
        try:
            conn = self._store.connect()
        except (StoreError, OSError, sqlite3.DatabaseError):
            self._store._held = False
            self._store._write.release()
            raise
        try:
            conn.execute("BEGIN IMMEDIATE")
            return conn
        except sqlite3.OperationalError as exc:
            self._store._held = False
            self._store._write.release()
            raise _classify_operational_error(exc) from exc
        except sqlite3.DatabaseError as exc:
            self._store._held = False
            self._store._write.release()
            raise StoreCorrupt(f"store write failed: {exc}") from exc
        except OSError as exc:
            self._store._held = False
            self._store._write.release()
            if exc.errno == errno.ENOSPC:
                raise StoreFull(f"store write failed: {exc}") from exc
            raise StoreCorrupt(f"store write failed: {exc}") from exc

    def __exit__(self, exc_type, exc, tb) -> None:
        # ROLLBACK is attempted before raising, and the ROLLBACK's own
        # failure is suppressed. The in-process lock is always released.
        # Raw sqlite3 / OSError from BEGIN, statements inside the block,
        # or COMMIT becomes a typed StoreError chained from `exc`.
        translated: BaseException | None = None
        if exc_type is sqlite3.OperationalError:
            translated = _classify_operational_error(exc)
        elif exc_type is sqlite3.DatabaseError:
            translated = StoreCorrupt(f"store write failed: {exc}")
        elif exc_type is OSError:
            if exc.errno == errno.ENOSPC:
                translated = StoreFull(f"store write failed: {exc}")
            else:
                translated = StoreCorrupt(f"store write failed: {exc}")
        try:
            conn = self._store.connect()
            if translated is None and exc_type is None:
                try:
                    conn.execute("COMMIT")
                except sqlite3.OperationalError as commit_exc:
                    translated = _classify_operational_error(commit_exc)
                except sqlite3.DatabaseError as commit_exc:
                    translated = StoreCorrupt(f"store commit failed: {commit_exc}")
                except OSError as commit_exc:
                    if commit_exc.errno == errno.ENOSPC:
                        translated = StoreFull(f"store commit failed: {commit_exc}")
                    else:
                        translated = StoreCorrupt(f"store commit failed: {commit_exc}")
            elif exc_type is not None:
                try:
                    conn.execute("ROLLBACK")
                except (sqlite3.Error, OSError):
                    pass
        finally:
            self._store._held = False
            self._store._write.release()
        if translated is not None:
            raise translated from exc

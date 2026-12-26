"""A replay's run engine keeps its paper account between checks, in its own temporary home.

A workstation paper run opens its store for each command and projects the whole ledger
at each read. A replay checks up to 10,000 observations against a fresh store that only
it writes. It keeps the account it last projected from committed rows and applies only
newer rows, in row order, with the ledger's own reducer. Every decision, cash figure and
hash stays the same as on the workstation's path.
"""

from __future__ import annotations

import json
import pickle
import sqlite3
import threading
from contextlib import closing, contextmanager, suppress

from krellbot.application.prediction_runs import PredictionRuns, _ledger
from krellbot.execution.event_contracts import KIND, PredictionPaperLedger, _State, _workstation_key
from krellbot.storage.database import OperationalStore


def _kept(state):
    # Only bytes are kept, so no caller can reach the kept account through one it was given.
    return pickle.dumps(state, pickle.HIGHEST_PROTOCOL)


class _ReplayLedger(PredictionPaperLedger):
    """One account of one private replay session, projected once per ledger row."""

    def __init__(self, store, account, writer):
        super().__init__(store, account)
        self._writer = writer
        self._last_id = 0
        self._account = _kept(_State())
        # Committed rows of other accounts, as stored and in row order. A family check reads them.
        self._foreign = []

    def _committed(self, conn):
        """Whether every row this connection shows is committed."""
        if conn is self._writer:
            return not conn.in_transaction
        # A snapshot reader cannot write, so it shows only rows that are committed.
        return conn.execute("PRAGMA query_only").fetchone()[0] == 1

    def _read(self, conn, others=None):
        if self._last_id and conn.execute("SELECT 1 FROM ledger WHERE id = ?", (self._last_id,)).fetchone() is None:
            # This connection's view began before the kept account, so it gets the full read of its own rows.
            return super()._read(conn, others)
        # The bytes are this object's own copy of its own state, never read from a file or a caller.
        state = pickle.loads(self._account)
        newer, last = [], self._last_id
        for last, payload in conn.execute(
            "SELECT id, payload FROM ledger WHERE kind = ? AND id > ? ORDER BY id", (KIND, self._last_id)
        ):
            row = json.loads(payload)
            if row["account"] == self.account_key:
                state.apply(row)
            else:
                newer.append((payload, row))
        if others is not None:
            keys = {provider: _workstation_key(provider) for provider in others}
            for row in (*map(json.loads, self._foreign), *(row for _, row in newer)):
                for provider, key in keys.items():
                    if row["account"] == key:
                        others[provider].append(row)
        # Rows of an open transaction may still roll back. They never become the kept account.
        if last != self._last_id and self._committed(conn):
            kept = _kept(state)
            self._foreign.extend([payload for payload, _ in newer])
            self._account, self._last_id = kept, last
        return state


class PrivateReplay(PredictionRuns):
    """The run engine of one replay, in an empty temporary home that only its session writes."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.store = self.db = self._thread = self._projection = None

    @contextmanager
    def session(self):
        if self.db is not None:
            raise RuntimeError("This replay session is already open.")
        # Never adopt a store, or a home that holds anything: the replay makes its own.
        if any(self.home.iterdir()):
            raise RuntimeError("A private replay needs an empty temporary home.")
        self.path.touch(exist_ok=False)
        store = OperationalStore(self.path)
        with closing(store.connect()) as db:
            self.store, self.db, self._thread = store, db, threading.get_ident()
            try:
                yield self
            finally:
                self.store = self.db = self._thread = self._projection = None

    def _open(self):
        if self.db is None or self._thread != threading.get_ident():
            raise RuntimeError("A private replay runs only inside its session, on the thread that opened it.")

    def index_pending(self):
        """Index unfinished checks in this file only. The recovery query stays the workstation's."""
        self._open()
        # The index lists them in the order of the primary key, as the workstation's lookup does.
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS replay_pending ON prediction_ticks(run_id, request_id) WHERE decision IS NULL"
        )

    def _command_store(self):
        self._open()
        return self.store, self._command()

    @contextmanager
    def _command(self):
        finished = False
        try:
            yield self.db
            finished = True
        finally:
            # Only a failed COMMIT or ROLLBACK leaves a transaction open. A workstation command closes its
            # connection, which rolls it back. This connection serves every check, so the replay ends instead.
            if self.db.in_transaction:
                with suppress(sqlite3.Error):
                    self.db.execute("ROLLBACK")
                if finished:
                    raise RuntimeError("A replay command left its store transaction open.")

    def _paper_ledger(self, store, run):
        self._open()
        if store is not self.store:
            raise RuntimeError("Replay store changed.")
        account = _ledger(store, run).account
        if self._projection is None:
            self._projection = _ReplayLedger(store, account, self.db)
        elif self._projection.account != account:
            raise RuntimeError("Replay account changed.")
        return self._projection

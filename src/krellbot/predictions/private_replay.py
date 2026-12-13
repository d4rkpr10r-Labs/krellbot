"""An exclusive ephemeral replay may reuse its own committed ledger prefix."""

import json
from contextlib import closing, contextmanager, nullcontext
from copy import deepcopy

from krellbot.application.prediction_runs import PredictionRuns, _ledger
from krellbot.execution.event_contracts import KIND, PredictionPaperLedger, _State
from krellbot.storage.database import OperationalStore


class _ReplayLedger(PredictionPaperLedger):
    def __init__(self, store, account):
        super().__init__(store, account)
        self._checkpoint = _State()
        self._last_id = 0

    def _read(self, conn):
        # A caller may mutate the returned projection while preparing a trade.
        # Never expose the cached prefix or promote a possibly uncommitted row.
        state = deepcopy(self._checkpoint)
        last = self._last_id
        for last, payload in conn.execute(
            "SELECT id, payload FROM ledger WHERE kind = ? AND id > ? ORDER BY id", (KIND, self._last_id)
        ):
            row = json.loads(payload)
            if row["account"] == self.account_key:
                state.apply(row)
        if last != self._last_id and not self.store.connect().in_transaction:
            self._checkpoint = deepcopy(state)
            self._last_id = last
        return state


class PrivateReplay(PredictionRuns):
    """A fresh, single-threaded temporary replay, never the workstation store."""

    @contextmanager
    def session(self):
        try:
            self.path.touch(exist_ok=False)
        except FileExistsError as exc:
            raise ValueError("A replay requires a fresh private store.") from exc
        self.store = OperationalStore(self.path)
        self._projection = None
        with closing(self.store.connect()) as self.db:
            yield self

    def index_pending(self):
        # Only the private replay file gets this index. The recovery query and
        # tick transaction stay identical to those on the normal workstation.
        self.db.execute("CREATE INDEX replay_pending ON prediction_ticks(run_id) WHERE decision IS NULL")

    def _command_store(self):
        return self.store, nullcontext(self.db)

    def _paper_ledger(self, store, run):
        account = _ledger(store, run).account
        if store is not self.store:
            raise ValueError("Replay store changed.")
        if self._projection is None:
            self._projection = _ReplayLedger(store, account)
        elif self._projection.account != account:
            raise ValueError("Replay account changed.")
        return self._projection

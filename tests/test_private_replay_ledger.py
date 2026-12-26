"""A private replay keeps its account between checks and changes no recorded decision, cash figure or hash."""

import contextlib
import copy
import sqlite3
import threading
from decimal import Decimal

import pytest

from krellbot.application import prediction_runs
from krellbot.application.prediction_runs import PredictionRuns, tick_scheduled_predictions
from krellbot.domain.event_contract import LOCAL_PAPER, AccountRef, strategy_owner
from krellbot.execution.event_contracts import PredictionPaperLedger, _State
from krellbot.predictions import private_replay
from krellbot.predictions import replay as replay_module
from krellbot.predictions.kalshi import KalshiPublic
from krellbot.predictions.private_replay import PrivateReplay
from krellbot.predictions.replay import replay
from krellbot.storage.database import OperationalStore
from tests import test_prediction_market_workflow as events
from tests.fakes.fake_kalshi import FakeKalshi, binary_market
from tests.test_markets_read_api import PAPER, call
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_queue import assumptions, ladder
from tests.test_prediction_record_replay import NOW, TICKER, observation, recording, strategy

workstation = events.workstation


@contextlib.contextmanager
def ordinary_path():
    """The replay engine as the workstation runs it: a store for each command and the whole ledger for each read."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(PrivateReplay, "session", contextlib.nullcontext)
        patch.setattr(PrivateReplay, "index_pending", lambda self: None)
        patch.setattr(PrivateReplay, "_command_store", PredictionRuns._command_store)
        patch.setattr(PrivateReplay, "_paper_ledger", PredictionRuns._paper_ledger)
        yield


def both(data, plan, **options):
    """The whole result of the ordinary engine and of the private replay, which must be equal."""
    with ordinary_path():
        expected = replay(copy.deepcopy(data), copy.deepcopy(plan), **copy.deepcopy(options))
    actual = replay(copy.deepcopy(data), copy.deepcopy(plan), **copy.deepcopy(options))
    assert actual == expected
    return actual


def kalshi(at, *, book=True, fees=True, **market):
    """A Kalshi observation of the fixture market in any status, with or without a book and fees."""
    frame = observation(at)
    row = binary_market(**market)
    frame["market"] = KalshiPublic(FakeKalshi({"market": row}), clock_ms=lambda: at).get_paper_market(TICKER).to_dict()
    if not book:
        frame["book"] = None
    if not fees:
        frame["fees"] = None
    return frame


def statuses(result):
    return [event["status"] for event in result["events"]]


SCENARIOS = {
    "default": (tape(), exact(), {}),
    "holding": (recording(*(observation(NOW + 1000 * i, finalized=i == 23) for i in range(24))), exact(), {}),
    "queue": (tape(), exact(), {"execution": assumptions("9", 1000)}),
    "latency": (
        recording(*(observation(NOW + 400 * i) for i in range(12))),
        exact(),
        {"execution": assumptions("0.5", 1000)},
    ),
    "partial": (
        recording(observation(NOW), ladder(observation(NOW + 1000), asks=(("0.50", "1"),)), observation(NOW + 2000)),
        exact(),
        {},
    ),
    "settled_no": (
        recording(
            observation(NOW),
            observation(NOW + 1000),
            kalshi(NOW + 2000, status="closed"),
            kalshi(NOW + 3000, book=False, fees=False, status="finalized", result="no"),
            kalshi(NOW + 4000, book=False, fees=False, status="finalized", result="no"),
        ),
        exact(),
        {},
    ),
    "corrected": (
        recording(
            observation(NOW),
            observation(NOW + 1000),
            kalshi(NOW + 2000, book=False, fees=False, status="determined", result="yes"),
            kalshi(NOW + 3000, book=False, fees=False, status="finalized", result="yes"),
            kalshi(NOW + 4000, book=False, fees=False, status="finalized", result="no"),
        ),
        exact(),
        {},
    ),
    "gap": (
        recording(observation(NOW), observation(NOW + 61000), observation(NOW + 62000), observation(NOW + 130000)),
        strategy(expires_at_ms=NOW + 600000),
        {},
    ),
    "no_book": (
        recording(
            kalshi(NOW, book=False),
            observation(NOW + 1000),
            kalshi(NOW + 2000, book=False),
            kalshi(NOW + 3000, fees=False),
            observation(NOW + 4000),
        ),
        exact(),
        {},
    ),
    # The run engine never sells. A position leaves the account through a result, or stays when none comes.
    "exit": (
        recording(
            observation(NOW),
            observation(NOW + 1000),
            kalshi(NOW + 2000, status="closed"),
            kalshi(NOW + 3000, book=False, fees=False, status="disputed", result="yes"),
            kalshi(NOW + 4000, book=False, fees=False, status="finalized", result=""),
            kalshi(NOW + 5000, book=False, fees=False, status="finalized", result="void"),
        ),
        exact(),
        {},
    ),
    "expired": (
        recording(observation(NOW), kalshi(NOW + 1000, book=False), observation(NOW + 3000)),
        strategy(expires_at_ms=NOW + 2500),
        {},
    ),
    "reopened": (
        recording(
            observation(NOW),
            kalshi(NOW + 1000, status="closed"),
            observation(NOW + 2000),
            observation(NOW + 3000),
            observation(NOW + 119500),
        ),
        exact(),
        {},
    ),
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_private_replay_equals_the_ordinary_engine_including_every_hash(name):
    data, plan, options = SCENARIOS[name]
    result = both(data, plan, **options)
    assert result["evidence"]["ordered_decisions_sha256"] and result["evidence"]["cash_sha256"]


def test_scenarios_reach_the_decisions_they_are_named_for():
    seen = {name: replay(*SCENARIOS[name][:2], **SCENARIOS[name][2]) for name in SCENARIOS}
    assert statuses(seen["default"]) == ["waiting", "filled", "settled"]
    assert statuses(seen["holding"]) == ["waiting", "filled", *["holding"] * 21, "settled"]
    assert statuses(seen["queue"])[1] == "partial"
    assert "awaiting_simulated_latency" in {event["reason"] for event in seen["latency"]["events"]}
    assert seen["partial"]["events"][1]["order"]["filled"] == "1"
    assert statuses(seen["settled_no"])[2:] == ["pending", "settled", "settled"]
    assert seen["corrected"]["account"]["cash"] == seen["settled_no"]["account"]["cash"] == "3.165"
    assert seen["default"]["account"]["cash"] == "5.165"
    assert seen["gap"]["gaps_over_60s"] == 2 and statuses(seen["gap"])[2] == "filled"
    assert {"no_recorded_book", "fee_schedule_unavailable"} <= {e["reason"] for e in seen["no_book"]["events"]}
    assert statuses(seen["exit"])[2:] == ["pending", "pending", "unresolved", "unresolved"]
    assert seen["expired"]["events"][-1]["reason"] == "forecast_expired" and not seen["expired"]["account"]["orders"]
    assert [e["reason"] for e in seen["reopened"]["events"]][1:3] == ["not_open", "forecast_exceeds_estimated_cost"]


def test_a_rerun_of_one_decision_equals_the_ordinary_engine(tmp_path):
    data, plan = SCENARIOS["holding"][:2]
    report = replay(data, plan)
    comparison = {"scenario_sha256": report["evidence"]["scenario_sha256"], "rerun_index": 12}
    options = {"recording_sha256": report["sha256"], "comparison": comparison, "home": tmp_path}
    rerun = both(data, plan, **options)
    assert rerun["index"] == 12 and rerun["event"] == report["events"][12]


def test_polymarket_buys_of_either_token_equal_the_ordinary_engine(tmp_path, monkeypatch):
    from tests.test_polymarket_public_binary_markets import Transport

    transport = Transport()
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("time.time_ns", lambda: NOW * 1_000_000)
    data = replay_module.capture(tmp_path, "polymarket", "123", transport)
    first = data["observations"][0]
    frames = []
    for index in range(8):
        frame = copy.deepcopy(first)
        frame["captured_at_ms"] = frame["market"]["observed_at_ms"] = frame["book"]["observed_at_ms"] = (
            NOW + 1000 * index
        )
        # Each token's own asks. A decision takes the best level, and the next book adds a cheaper one above it.
        cheaper = [{"price": "0.61", "quantity": "2"}] if index else []
        frame["book"]["yes_asks"] = [*cheaper, {"price": "0.62", "quantity": "8"}]
        cheaper = [{"price": "0.39", "quantity": "2"}] if index else []
        frame["book"]["no_asks"] = [*cheaper, {"price": "0.40", "quantity": "8"}]
        frames.append(frame)
    data["observations"] = frames
    for probability, intent in (("0.05", "buy_no"), ("0.95", "buy_yes")):
        result = both(data, strategy(probability_yes=probability, quantity="5"))
        (order,) = result["account"]["orders"]
        assert result["provider"] == "polymarket" and order["intent"] == intent and len(order["fills"]) == 2


def counted(monkeypatch):
    """Count ledger rows written, row applications and store openings."""
    seen = {"written": 0, "applied": 0, "opened": 0}
    append, apply, migrate = PredictionPaperLedger._append, _State.apply, OperationalStore._migrate

    def written(self, conn, owner, **event):
        seen["written"] += 1
        append(self, conn, owner, **event)

    def applied(self, row):
        seen["applied"] += 1
        apply(self, row)

    def opened(self, conn):
        seen["opened"] += 1
        migrate(self, conn)

    monkeypatch.setattr(PredictionPaperLedger, "_append", written)
    monkeypatch.setattr(_State, "apply", applied)
    monkeypatch.setattr(OperationalStore, "_migrate", opened)
    return seen


def holding(count):
    return recording(*(observation(NOW + 1000 * i, finalized=i == count - 1) for i in range(count)))


def test_each_ledger_row_is_applied_a_bounded_number_of_times(monkeypatch):
    seen = counted(monkeypatch)
    for count in (40, 80):
        seen.update(written=0, applied=0, opened=0)
        assert statuses(replay(holding(count), exact()))[-1] == "settled"
        # A held position adds a row at each check. Each row is applied at most twice, in one store.
        assert count <= seen["written"] <= count + 4
        assert seen["applied"] <= 2 * seen["written"] and seen["opened"] == 1
    with ordinary_path():
        seen.update(written=0, applied=0, opened=0)
        replay(holding(40), exact())
    # The workstation's path projects the whole ledger at each read and opens its store for each command.
    assert seen["applied"] > 40 * 40 and seen["opened"] > 40


def test_the_private_account_equals_a_full_projection_after_every_command(monkeypatch):
    checked = []
    command = PredictionRuns.command

    def compared(self, action, body):
        try:
            return command(self, action, body)
        finally:
            if isinstance(self, PrivateReplay) and self._projection is not None:
                full = PredictionPaperLedger(self.store, self._projection.account)
                assert self._projection._read(self.db) == full._read(self.db)
                checked.append(action)

    monkeypatch.setattr(PredictionRuns, "command", compared)
    names = ("default", "queue", "settled_no", "corrected", "no_book", "exit", "reopened")
    for name in names:
        data, plan, options = SCENARIOS[name]
        replay(data, plan, **options)
    assert checked.count("arm") == len(names)
    assert checked.count("tick") == sum(len(SCENARIOS[name][0]["observations"]) for name in names)


def test_a_failed_transaction_never_reaches_the_kept_account(tmp_path):
    owner = strategy_owner("case")
    with PrivateReplay(tmp_path, {}).session() as service:
        ledger = service._paper_ledger(service.store, {"provider": "kalshi"})
        ledger.fund(owner, Decimal(5))
        assert ledger.snapshot(owner)["cash"] == "5"
        with pytest.raises(RuntimeError, match="rollback"), service.store.transaction() as db:
            ledger._append(db, owner, cash_change="10")
            assert ledger._read(db).cash[owner] == 15
            raise RuntimeError("rollback")
        assert ledger.snapshot(owner)["cash"] == "5"
        assert ledger._read(service.db) == PredictionPaperLedger(service.store, ledger.account)._read(service.db)
        with service.store.transaction() as db:
            ledger._append(db, owner, cash_change="1")
            # Uncommitted rows show only inside their transaction and never become the kept account.
            assert ledger._read(db).cash[owner] == 6
            assert ledger._last_id == 1
        assert ledger.snapshot(owner)["cash"] == "6" and ledger._last_id == 2


def test_a_reader_whose_view_began_before_the_kept_account_reads_its_own_rows(tmp_path):
    owner = strategy_owner("case")
    with PrivateReplay(tmp_path, {}).session() as service:
        ledger = service._paper_ledger(service.store, {"provider": "kalshi"})
        full = PredictionPaperLedger(service.store, ledger.account)
        ledger.fund(owner, Decimal(5))
        with contextlib.closing(sqlite3.connect(service.path, isolation_level=None)) as reader:
            reader.execute("PRAGMA query_only=ON")
            reader.execute("BEGIN")
            assert full._read(reader).cash[owner] == 5
            ledger._append(service.db, owner, cash_change="2")
            assert ledger._read(service.db).cash[owner] == 7 and ledger._last_id == 2
            # The reader's view still ends at the first row, so it gets that account, as a full read gives it.
            assert ledger._read(reader) == full._read(reader)
            assert ledger._read(reader).cash[owner] == 5 and ledger._last_id == 2
        assert ledger._read(service.db).cash[owner] == 7


def test_a_family_check_reads_the_other_workstation_rows_the_full_read_gives(tmp_path):
    owner = strategy_owner("case")
    with PrivateReplay(tmp_path, {}).session() as service:
        ledger = service._paper_ledger(service.store, {"provider": "kalshi"})
        full = PredictionPaperLedger(service.store, ledger.account)
        other = PredictionPaperLedger(service.store, AccountRef(LOCAL_PAPER, "polymarket", "workstation"))
        unrelated = PredictionPaperLedger(service.store, AccountRef(LOCAL_PAPER, "polymarket", "elsewhere"))

        def same(conn):
            kept, plain = {"polymarket": []}, {"polymarket": []}
            assert ledger._read(conn, kept) == full._read(conn, plain)
            assert kept == plain
            assert ledger._read(conn) == full._read(conn)
            return kept["polymarket"]

        other.fund(owner, Decimal(7))
        ledger.fund(owner, Decimal(5))
        unrelated.fund(owner, Decimal(3))
        assert len(same(service.db)) == 1 and ledger._last_id == 3
        rows = same(service.db)
        rows[0]["cash_change"] = "999"
        rows.append({"changed": True})
        other._append(service.db, owner, cash_change="2")
        ledger._append(service.db, owner, cash_change="-1")
        assert [row["cash_change"] for row in same(service.db)] == ["7", "2"]
        with pytest.raises(RuntimeError, match="rollback"), service.store.transaction() as db:
            other._append(db, owner, cash_change="4")
            assert [row["cash_change"] for row in same(db)] == ["7", "2", "4"]
            raise RuntimeError("rollback")
        assert [row["cash_change"] for row in same(service.db)] == ["7", "2"] and ledger._last_id == 5


@pytest.mark.parametrize("error", [ValueError("injected_failure"), RuntimeError("injected failure")])
def test_a_failure_inside_a_ledger_transaction_ends_the_same_way_on_both_engines(monkeypatch, error):
    data, plan, _ = SCENARIOS["holding"]
    calls = {"count": 0}
    append = PredictionPaperLedger._append

    def failing(self, conn, owner, **event):
        append(self, conn, owner, **event)
        calls["count"] += 1
        if calls["count"] in (2, 5):
            # The row is written, then its transaction rolls back.
            raise error

    monkeypatch.setattr(PredictionPaperLedger, "_append", failing)
    outcomes = []
    for path in (ordinary_path, contextlib.nullcontext):
        calls["count"] = 0
        with path():
            try:
                outcomes.append(replay(copy.deepcopy(data), plan))
            except RuntimeError as exc:
                outcomes.append(repr(exc))
    assert outcomes[0] == outcomes[1]
    if isinstance(error, ValueError):
        assert "injected_failure" in {event["reason"] for event in outcomes[1]["events"]}
    else:
        assert outcomes[1] == repr(error)


def test_a_stop_during_a_check_ends_the_replay_and_closes_its_store(monkeypatch):
    from krellbot.predictions.recording_stream import Cancelled

    sessions = []
    session = PrivateReplay.session

    @contextlib.contextmanager
    def recorded(self):
        with session(self) as opened:
            sessions.append((self.home, self.db))
            yield opened

    reads = {"count": 0}
    get_book = replay_module._RecordedObservation.get_book

    def stopping(self, market_id):
        reads["count"] += 1
        if reads["count"] == 7:
            raise Cancelled
        return get_book(self, market_id)

    monkeypatch.setattr(PrivateReplay, "session", recorded)
    monkeypatch.setattr(replay_module._RecordedObservation, "get_book", stopping)
    with pytest.raises(Cancelled):
        replay(holding(12), exact())
    ((home, db),) = sessions
    assert not home.exists()
    with pytest.raises(sqlite3.ProgrammingError):
        db.execute("SELECT 1")


def test_a_stop_inside_a_ledger_transaction_ends_the_replay_and_rolls_it_back(monkeypatch):
    from krellbot.predictions.recording_stream import Cancelled

    seen = {}
    append = PredictionPaperLedger._append
    session = PrivateReplay.session

    @contextlib.contextmanager
    def recorded(self):
        with session(self) as service:
            seen["db"] = service.db
            yield service

    def stopping(self, conn, owner, **event):
        append(self, conn, owner, **event)
        if event.get("position"):
            seen["open"] = conn.in_transaction
            raise Cancelled

    monkeypatch.setattr(PrivateReplay, "session", recorded)
    monkeypatch.setattr(PredictionPaperLedger, "_append", stopping)
    with pytest.raises(Cancelled):
        replay(holding(12), exact())
    assert seen["open"] is True
    with pytest.raises(sqlite3.ProgrammingError):
        seen["db"].execute("SELECT 1")


def test_a_command_that_leaves_its_transaction_open_ends_the_replay(tmp_path):
    owner = strategy_owner("case")
    with PrivateReplay(tmp_path, {}).session() as service:
        ledger = service._paper_ledger(service.store, {"provider": "kalshi"})
        ledger.fund(owner, Decimal(5))
        # As after a COMMIT that failed: the command returns with its transaction still open.
        store, connection = service._command_store()
        with pytest.raises(RuntimeError, match="left its store transaction open"), connection as db:
            db.execute("BEGIN IMMEDIATE")
            ledger._append(db, owner, cash_change="10")
        assert not service.db.in_transaction and ledger.snapshot(owner)["cash"] == "5"
        # A failure that is already on its way out keeps its own type. The transaction still rolls back.
        store, connection = service._command_store()
        with pytest.raises(KeyError, match="kept"), connection as db:
            db.execute("BEGIN IMMEDIATE")
            ledger._append(db, owner, cash_change="10")
            raise KeyError("kept")
        assert not service.db.in_transaction
        assert ledger._read(service.db) == PredictionPaperLedger(store, ledger.account)._read(service.db)
        assert ledger.snapshot(owner)["cash"] == "5"


def test_a_caller_that_changes_a_returned_account_never_changes_the_kept_one(monkeypatch):
    checked = []
    command = PredictionRuns.command

    def changing(self, action, body):
        result = command(self, action, body)
        if action != "tick" or body["request_id"] != "observation-4":
            return result
        ledger = self._projection
        owner = strategy_owner(body["run_id"])
        full = PredictionPaperLedger(self.store, ledger.account)
        before = full._read(self.db)
        assert before.positions and before.orders
        # Change everything a caller can reach: a read, a snapshot and a command's result.
        state = ledger._read(self.db)
        for position in state.positions.values():
            position["lots"].append(["1", "0.01"])
            position["quantity"] = "999"
        for order in state.orders.values():
            order["fills"].append({"price": "0.01"})
            order["provenance"]["pack_revision"] = "changed"
        state.cash[owner] = Decimal(999)
        state.families.clear()
        state.final_markets.add("changed")
        snapshot = ledger.snapshot(owner)
        snapshot["orders"][0]["fills"].clear()
        snapshot["positions"][0]["evidence"] = None
        result["account"]["orders"][0]["fee_schedule"].clear()
        result["account"]["positions"][0]["lots"] = None
        assert ledger._read(self.db) == full._read(self.db) == before
        assert ledger.snapshot(owner) == full.snapshot(owner)
        checked.append(body["request_id"])
        return result

    monkeypatch.setattr(PredictionRuns, "command", changing)
    changed = replay(holding(8), exact())
    assert checked == ["observation-4"]
    monkeypatch.setattr(PredictionRuns, "command", command)
    assert changed == replay(holding(8), exact())


def test_unfinished_checks_come_from_the_replay_index_in_the_workstation_order(tmp_path):
    lookup = "SELECT request_id FROM prediction_ticks {} WHERE run_id=? AND decision IS NULL"
    with PrivateReplay(tmp_path, {}).session() as service:
        service.db.execute(
            "CREATE TABLE prediction_ticks (run_id TEXT NOT NULL, request_id TEXT NOT NULL, decision TEXT,"
            " PRIMARY KEY(run_id, request_id))"
        )
        service.index_pending()
        rows = [("run", f"observation-{i}", None if i in (3, 11, 25) else "{}") for i in range(30)]
        service.db.executemany("INSERT INTO prediction_ticks VALUES (?,?,?)", [*rows, ("other", "x", None)])
        (plan,) = service.db.execute("EXPLAIN QUERY PLAN " + lookup.format(""), ("run",)).fetchall()
        assert "replay_pending" in plan[-1]
        workstation = "INDEXED BY sqlite_autoindex_prediction_ticks_1"
        found = service.db.execute(lookup.format(""), ("run",)).fetchall()
        assert found == service.db.execute(lookup.format(workstation), ("run",)).fetchall()
        assert [rid for (rid,) in found] == ["observation-11", "observation-25", "observation-3"]


def test_the_shortcut_needs_an_empty_temporary_home_and_its_own_session(tmp_path):
    workstation_home = tmp_path / "workstation"
    workstation_home.mkdir()
    OperationalStore(workstation_home / "ops.sqlite").connect().close()
    with pytest.raises(RuntimeError, match="empty temporary home"), PrivateReplay(workstation_home, {}).session():
        pytest.fail("a private replay must never adopt a home that holds anything")
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "notes.txt").write_text("kept")
    with pytest.raises(RuntimeError, match="empty temporary home"), PrivateReplay(tmp_path / "files", {}).session():
        pytest.fail("a private replay must never adopt a home that holds anything")
    outside = PrivateReplay(tmp_path / "outside", {})
    (tmp_path / "outside").mkdir()
    with pytest.raises(RuntimeError, match="inside its session"):
        outside.command("tick", {"run_id": "offline-replay", "request_id": "observation-0"})
    assert not (tmp_path / "outside" / "ops.sqlite").exists()
    service = PrivateReplay(tmp_path / "empty", {})
    (tmp_path / "empty").mkdir()
    for call_outside in (service.index_pending, service._command_store):
        with pytest.raises(RuntimeError, match="inside its session"):
            call_outside()
    with service.session():
        failures = []

        def elsewhere():
            try:
                service._paper_ledger(service.store, {"provider": "kalshi"})
            except RuntimeError as exc:
                failures.append(str(exc))

        thread = threading.Thread(target=elsewhere)
        thread.start()
        thread.join()
        assert len(failures) == 1 and "on the thread that opened it" in failures[0]
        ledger = service._paper_ledger(service.store, {"provider": "kalshi"})
        assert service._paper_ledger(service.store, {"provider": "kalshi"}) is ledger
        with pytest.raises(RuntimeError, match="account changed"):
            service._paper_ledger(service.store, {"provider": "polymarket"})
        with pytest.raises(RuntimeError, match="store changed"):
            service._paper_ledger(OperationalStore(tmp_path / "other.sqlite"), {"provider": "kalshi"})
        with pytest.raises(RuntimeError, match="already open"), service.session():
            pytest.fail("a session never opens twice")
    assert not (tmp_path / "other.sqlite").exists()
    with pytest.raises(RuntimeError, match="inside its session"):
        service._paper_ledger(OperationalStore(tmp_path / "empty" / "ops.sqlite"), {"provider": "kalshi"})


def test_workstation_paper_runs_never_take_the_replay_shortcut(workstation, tmp_path, monkeypatch):
    from krellbot.application.markets import prediction_providers

    app, headers, venues = workstation
    built = []
    ledger = prediction_runs._ledger

    def plain(store, run):
        built.append(ledger(store, run))
        return built[-1]

    def refused(*args, **kwargs):
        pytest.fail("a workstation paper run reached the private replay")

    monkeypatch.setattr(prediction_runs, "_ledger", plain)
    monkeypatch.setattr(private_replay._ReplayLedger, "__init__", refused)
    monkeypatch.setattr(PrivateReplay, "session", refused)
    monkeypatch.setattr(PrivateReplay, "_command_store", refused)
    run = events.config("kalshi")
    assert events.command(app, headers, "arm", **run)["state"] == "armed"
    assert events.command(app, headers, "tick", run_id=run["run_id"], request_id="first")["last_decision"]["order"]
    for action in ("pause", "resume"):
        events.command(app, headers, action, run_id=run["run_id"])
    venues.kalshi.update(status="closed", result="")
    providers = prediction_providers(transport=venues)
    assert tick_scheduled_predictions(tmp_path, providers=providers, clock_ms=lambda: venues.ms) == 0
    events.command(app, headers, "stop", run_id=run["run_id"])
    status, _, body = call(app, PAPER + "runs", headers)
    assert status == 200 and body["runs"][0]["account"]["positions"][0]["status"] == "pending"
    assert len(built) > 5 and {type(item) for item in built} == {PredictionPaperLedger}

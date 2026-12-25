"""Deterministic, restartable watchlist capture with no network or execution."""

from types import SimpleNamespace

import pytest

from krellbot.application.capture import INTERVAL_MS, OVERDUE_MS, CaptureService
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import change_watchlist
from krellbot.predictions.public_http import PredictionReadError
from krellbot.run.lock import TickLock
from tests.test_prediction_record_replay import NOW, observation, recording

PATH = "/api/v1/prediction-watchlist/capture"
DAY = 86_400_000


def watch(home, count=1, *, names=()):
    for name in names or [f"KX-{n}" for n in range(count)]:
        change_watchlist(home, {"action": "save", "provider": "kalshi", "market_id": name, "title": f"Question {name}"})


def sample(key, at, *, close=3600_000, rules="rules v1", finalized=False, **market):
    frame = observation(at, finalized=finalized)
    frame["market"]["id"]["market_ticker"] = key
    frame["market"]["rules_primary"] = rules
    frame["market"]["close_ts_ms"] = NOW + close
    frame["market"].update(market)
    return {**recording(frame), "market_id": key}


def api(home, transport=None):
    """An authenticated workstation session on the capture route."""
    from tests.test_markets_read_api import call, session
    from tests.test_ns06_api import _build_app

    app = _build_app(home)
    headers = session(app)
    if transport is not None:
        app.state.krellbot.prediction_transport = transport

    def get(query="", h=None):
        return call(app, PATH + query, headers if h is None else h)

    def post(raw, h=None):
        h = headers if h is None else h
        return call(
            app, PATH, [*h, ("Content-Type", "application/json"), ("Content-Length", str(len(raw)))], "POST", raw
        )

    return SimpleNamespace(app=app, headers=headers, get=get, post=post)


def passes(home, read, clock, starts, budget):
    """Run one pass at each start time with a clock that the reads move forward."""
    for start in starts:
        clock[0] = start
        CaptureService(home, reader=read, clock_ms=lambda: clock[0]).run_once({"kalshi": budget})


def test_ten_watched_markets_stay_in_budget_across_restart_and_freeze(tmp_path):
    from krellbot.application import live_gate

    watch(tmp_path, 10)
    live_gate.engage_kill(tmp_path, reason="offline", now=1)
    calls = []

    def read(home, provider, market):
        calls.append((provider, market))
        return sample(market, NOW)

    for expected in (4, 4, 2, 0):
        svc = CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW)
        result = svc.run_once({"kalshi": 4, "polymarket": 1})
        assert result["captured"] == expected
        assert result["attempts"]["kalshi"] <= 4
    assert len(calls) == len(set(calls)) == 10
    assert not (tmp_path / "ops.sqlite").exists()
    for _, key in calls:
        (row,) = ObservationStore(tmp_path).history("kalshi", key)
        assert row["sequence"] == 1 and row["gap"] is None and row["sample"] == sample(key, NOW)


def test_priority_expiry_and_revisions(tmp_path):
    watch(tmp_path, 2)
    clock = NOW

    def read(home, provider, key):
        return sample(
            key, clock, close=90_000 if key == "KX-1" else 3600_000, rules="old" if clock == NOW else "revision"
        )

    service = CaptureService(tmp_path, reader=read, clock_ms=lambda: clock)
    assert service.run_once({"kalshi": 2})["captured"] == 2
    clock += 15_000
    result = service.run_once({"kalshi": 1})
    assert result["captured"] == 1 and result["backlog"]["kalshi"] == 1
    store = ObservationStore(tmp_path)
    rows = store.history("kalshi", "KX-1")
    assert len(rows) == 2 and rows[0]["rules_digest"] != rows[1]["rules_digest"]
    assert rows[1]["sequence"] == 2 and rows[1]["observed_ms"] == clock
    assert len(store.history("kalshi", "KX-0")) == 1
    assert service.recording("kalshi", "KX-1")["observations"] == [r["sample"]["observations"][0] for r in rows]


def test_error_and_missed_periods_record_gaps_without_replaying_stale_depth(tmp_path):
    watch(tmp_path)
    clock = NOW

    def read(home, provider, key):
        if clock == NOW:
            raise TimeoutError("private account path")
        return sample(key, clock)

    svc = CaptureService(tmp_path, reader=read, clock_ms=lambda: clock)
    assert svc.run_once({"kalshi": 1})["gaps"] == 1
    clock += 90_000
    assert svc.run_once({"kalshi": 1})["captured"] == 1
    a, b = ObservationStore(tmp_path).history("kalshi", "KX-0")
    assert a["gap"] == "read_failed" and a["sample"] is None
    assert b["sequence"] == 2 and b["gap"] == "missed_interval"
    assert len(svc.recording("kalshi", "KX-0")["observations"]) == 1
    assert "private" not in str(a)


def test_store_deduplicates_and_rejects_backdated_sequence(tmp_path):
    store = ObservationStore(tmp_path)

    def append(at):
        return store.append(
            "spot-kraken",
            "BTCUSD",
            sample={"bids": []},
            observed_ms=at,
            rules_digest=None,
            next_due_ms=at + 10_000,
            expires_ms=None,
        )

    assert append(NOW)
    assert not append(NOW)
    assert not append(NOW - 1)
    assert len(store.history("spot-kraken", "BTCUSD")) == 1


@pytest.mark.parametrize("budget", [{"kalshi": True}, {"polymarket": -1}, {"other": 1}])
def test_limits_fail_closed(tmp_path, budget):
    with pytest.raises(ValueError):
        CaptureService(tmp_path).run_once(budget)


def test_authenticated_capture_polymarket_and_zero_kalshi_budget(tmp_path, monkeypatch):
    from tests.test_markets_read_api import HOST
    from tests.test_polymarket_public_binary_markets import Transport

    watch(tmp_path)
    change_watchlist(tmp_path, {"action": "save", "provider": "polymarket", "market_id": "123", "title": "Question"})
    transport = Transport()
    client = api(tmp_path, transport)
    monkeypatch.setattr("time.time_ns", lambda: NOW * 1_000_000)
    raw = b'{"polymarket":1}'

    assert client.post(raw, [HOST])[0] == 403 and not transport.urls
    assert client.post(raw, client.headers[:-1])[0] == 403 and not transport.urls
    assert client.post(b'{"polymarket":11}')[0] == 400 and not transport.urls
    status, _, result = client.post(raw)
    assert status == 200 and result["captured"] == 1
    assert result["backlog"] == {"kalshi": 1, "polymarket": 0}
    assert transport.urls
    (sample_row,) = ObservationStore(tmp_path).history("polymarket", "123")
    frame = sample_row["sample"]["observations"][0]
    assert frame["instrument"] and frame["instrument"] == frame["book"]["instrument"]
    assert client.get(h=[HOST])[0] == 403
    first, second = client.get()[2]["items"]
    assert first["latest"] is None
    assert second["latest"]["observed_ms"] == NOW and second["latest"]["sequence"] == 1
    assert client.post(raw)[2]["attempts"]["polymarket"] == 0


def test_damaged_archive_never_becomes_an_empty_history_on_read_or_write(tmp_path):
    watch(tmp_path)
    client = api(tmp_path)
    archive = tmp_path / "markets" / "observations-v1.sqlite3"
    archive.write_bytes(b"")
    assert client.get()[0] == 503
    assert archive.read_bytes() == b""
    assert client.post(b'{"kalshi":0}')[0] == 503
    assert archive.read_bytes() == b""


def test_one_bad_provider_response_becomes_a_gap_and_the_pass_carries_on(tmp_path):
    watch(tmp_path, 3)

    class Unreadable(dict):
        def __getitem__(self, name):
            raise AttributeError(name)

    def read(home, provider, key):
        if key == "KX-0":
            raise RecursionError("maximum recursion depth exceeded while decoding a JSON array")
        if key == "KX-1":
            return Unreadable(sample(key, NOW))
        return sample(key, NOW)

    result = CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 3})
    assert result["attempts"]["kalshi"] == 3 and result["captured"] == 1 and result["gaps"] == 2
    store = ObservationStore(tmp_path)
    for key in ("KX-0", "KX-1"):
        (row,) = store.history("kalshi", key)
        assert row["gap"] == "read_failed" and row["sample"] is None
    (row,) = store.history("kalshi", "KX-2")
    assert row["gap"] is None and row["sample"] == sample("KX-2", NOW)


@pytest.mark.parametrize("late, gap", [(INTERVAL_MS - 1, None), (INTERVAL_MS, "missed_interval")])
def test_a_missed_interval_is_judged_when_the_observation_lands(tmp_path, late, gap):
    watch(tmp_path)
    clock = [NOW]

    def read(home, provider, key):
        clock[0] += late  # The pass starts on time; the read is slow.
        return sample(key, clock[0])

    CaptureService(tmp_path, reader=lambda home, provider, key: sample(key, NOW), clock_ms=lambda: NOW).run_once(
        {"kalshi": 1}
    )
    (first,) = ObservationStore(tmp_path).history("kalshi", "KX-0")
    clock[0] = first["next_due_ms"]
    CaptureService(tmp_path, reader=read, clock_ms=lambda: clock[0]).run_once({"kalshi": 1})
    _, second = ObservationStore(tmp_path).history("kalshi", "KX-0")
    assert second["observed_ms"] == first["next_due_ms"] + late
    assert second["gap"] == gap and second["next_due_ms"] == second["observed_ms"] + INTERVAL_MS


def test_due_contracts_closing_soonest_go_first_under_a_moving_clock(tmp_path):
    watch(tmp_path, names=["KX-A", "KX-B", "KX-C"])
    closes = {"KX-A": 365 * DAY, "KX-B": 365 * DAY, "KX-C": 120_000}
    clock, order = [NOW], []

    def read(home, provider, key):
        clock[0] += 150  # Every public read takes time.
        order.append(key)
        return sample(key, clock[0], close=closes[key])

    passes(tmp_path, read, clock, [NOW] + [NOW + n * 15_000 + 500 for n in range(1, 6)], 1)
    # The fifth pass finds KX-B and KX-C due. KX-B has waited longer, but KX-C closes first.
    assert order == ["KX-A", "KX-B", "KX-C", "KX-A", "KX-C", "KX-B"]


def test_a_contract_a_minute_past_due_goes_before_sooner_closes(tmp_path):
    watch(tmp_path, names=["KX-FAR", "KX-SOON"])
    closes = {"KX-FAR": 365 * DAY, "KX-SOON": DAY}
    clock, order = [NOW], []

    def read(home, provider, key):
        clock[0] += 150
        order.append(key)
        return sample(key, clock[0], close=closes[key])

    passes(tmp_path, read, clock, [NOW + n * 15_500 for n in range(8)], 1)
    # A never-attempted contract goes first. KX-SOON then takes every pass until
    # KX-FAR is at least a minute past due, which then goes before it.
    assert order == ["KX-FAR", "KX-SOON", "KX-SOON", "KX-SOON", "KX-SOON", "KX-FAR", "KX-SOON", "KX-SOON"]
    first, late = ObservationStore(tmp_path).history("kalshi", "KX-FAR")
    assert late["observed_ms"] - first["next_due_ms"] >= 60_000


@pytest.mark.parametrize(
    "heads, late, first",
    [
        # Both exactly a minute past due: oldest due time first, whatever the close, then by ID.
        ({"KX-A": (0, 365 * DAY), "KX-B": (0, DAY)}, OVERDUE_MS, "KX-A"),
        # A millisecond less, and the sooner close goes first.
        ({"KX-A": (0, 365 * DAY), "KX-B": (0, DAY)}, OVERDUE_MS - 1, "KX-B"),
        # Among contracts a minute or more past due, the older due time goes first.
        ({"KX-A": (1, DAY), "KX-B": (0, 365 * DAY)}, 2 * OVERDUE_MS, "KX-B"),
        # Contracts with a past or unknown close also go oldest due time first.
        ({"KX-A": (1, -DAY), "KX-B": (0, None)}, 0, "KX-B"),
    ],
)
def test_pass_order_follows_the_overdue_bound_and_due_times(tmp_path, heads, late, first):
    watch(tmp_path, names=list(heads))
    store = ObservationStore(tmp_path)
    for key, (offset, close) in heads.items():
        store.append(
            "kalshi",
            key,
            sample=sample(key, NOW),
            observed_ms=NOW,
            rules_digest=None,
            next_due_ms=NOW + INTERVAL_MS + offset,
            expires_ms=None if close is None else NOW + close,
        )
    start = NOW + INTERVAL_MS + max(offset for offset, _ in heads.values()) + late
    order = []

    def read(home, provider, key):
        order.append(key)
        return sample(key, start)

    CaptureService(tmp_path, reader=read, clock_ms=lambda: start).run_once({"kalshi": 1})
    assert order == [first]


def test_contracts_past_their_close_wait_behind_open_ones(tmp_path):
    watch(tmp_path, names=["KX-CLOSED", "KX-OPEN"])
    closes = {"KX-CLOSED": -DAY, "KX-OPEN": 365 * DAY}
    clock, order = [NOW], []

    def read(home, provider, key):
        clock[0] += 150
        order.append(key)
        return sample(key, clock[0], close=closes[key])

    passes(tmp_path, read, clock, [NOW], 2)
    (closed,) = ObservationStore(tmp_path).history("kalshi", "KX-CLOSED")
    assert closed["gap"] is None and closed["expires_ms"] == NOW - DAY
    passes(tmp_path, read, clock, [NOW + 15_500], 1)
    # KX-CLOSED has waited longer and its close is earliest, but it has already closed.
    assert order == ["KX-CLOSED", "KX-OPEN", "KX-OPEN"]


def test_offline_fixture_mode_refuses_capture_and_writes_nothing(tmp_path, monkeypatch):
    watch(tmp_path)
    calls = []
    client = api(tmp_path, transport=object())
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    status, _, body = client.post(b'{"kalshi":1}')
    assert status == 403
    assert body["error"] == {"code": "prediction_offline", "message": "Capture requires public provider data."}
    assert not (tmp_path / "markets" / "observations-v1.sqlite3").exists()
    service = CaptureService(tmp_path, reader=lambda *args: calls.append(args), clock_ms=lambda: NOW)
    with pytest.raises(PredictionReadError) as refused:
        service.run_once({"kalshi": 1})
    assert refused.value.status == 403 and refused.value.code == "prediction_offline"
    assert calls == [] and ObservationStore(tmp_path).history("kalshi", "KX-0") == []
    # Reading local capture coverage stays available offline.
    assert client.get()[0] == 200


def test_rule_digest_ignores_observation_status_and_settlement_fields(tmp_path):
    watch(tmp_path)
    clock = [NOW]
    frames = iter(
        [
            {},
            {"finalized": True, "settled_ts_ms": NOW + 10_000, "settlement_value": "1"},
            {"finalized": True, "rules": "rules v2"},
        ]
    )

    def read(home, provider, key):
        return sample(key, clock[0], **next(frames))

    passes(tmp_path, read, clock, [NOW, NOW + 15_000, NOW + 30_000], 1)
    opened, settled, revised = ObservationStore(tmp_path).history("kalshi", "KX-0")
    assert [row["sample"]["observations"][0]["market"]["lifecycle"] for row in (opened, settled)] == [
        "open",
        "finalized",
    ]
    assert opened["rules_digest"] == settled["rules_digest"] != revised["rules_digest"]


def test_polymarket_token_mapping_is_part_of_the_rule_digest(tmp_path, monkeypatch):
    from krellbot.predictions.replay import capture
    from tests.test_polymarket_public_binary_markets import Transport

    change_watchlist(tmp_path, {"action": "save", "provider": "polymarket", "market_id": "123", "title": "Question"})
    transport = Transport()
    clock = [NOW]
    monkeypatch.setattr("time.time_ns", lambda: clock[0] * 1_000_000)

    def read(home, provider, key):
        return capture(home, provider, key, transport=transport)

    def capture_pass(at):
        clock[0] = at
        CaptureService(tmp_path, reader=read, clock_ms=lambda: clock[0]).run_once({"polymarket": 1})

    capture_pass(NOW)
    capture_pass(NOW + 15_000)
    # Same contract terms, but the provider now maps Yes and No to each other's tokens.
    transport.row["clobTokenIds"] = '["789","456"]'
    capture_pass(NOW + 30_000)
    first, same, swapped = ObservationStore(tmp_path).history("polymarket", "123")
    assert [row["gap"] for row in (first, same, swapped)] == [None, None, None]
    instrument = swapped["sample"]["observations"][0]["instrument"]
    assert (instrument["yes_asset_id"], instrument["no_asset_id"]) == ("456", "789")
    assert first["rules_digest"] == same["rules_digest"] != swapped["rules_digest"]


def test_overlapping_passes_are_refused_while_one_holds_the_lock(tmp_path):
    watch(tmp_path)
    calls = []
    client = api(tmp_path)
    with TickLock(tmp_path, "observation-capture") as acquired:
        assert acquired
        with pytest.raises(BlockingIOError):
            CaptureService(tmp_path, reader=lambda *args: calls.append(args), clock_ms=lambda: NOW).run_once(
                {"kalshi": 1}
            )
        status, _, body = client.post(b'{"kalshi":1}')
    assert calls == [] and ObservationStore(tmp_path).history("kalshi", "KX-0") == []
    assert status == 409
    assert body["error"] == {"code": "capture_busy", "message": "Another capture pass is still running."}


def test_future_and_out_of_order_observations_become_gaps(tmp_path):
    watch(tmp_path)
    clock = [NOW]
    observed = iter([NOW, NOW + 15_000 + 1, NOW])

    def read(home, provider, key):
        return sample(key, next(observed))

    passes(tmp_path, read, clock, [NOW, NOW + 15_000, NOW + 30_000], 1)
    first, future, backdated = ObservationStore(tmp_path).history("kalshi", "KX-0")
    assert first["gap"] is None
    for row, at in ((future, NOW + 15_000), (backdated, NOW + 30_000)):
        assert row["gap"] == "read_failed" and row["sample"] is None and row["observed_ms"] == at


def test_a_failed_read_keeps_the_last_known_rules_digest_and_close(tmp_path):
    watch(tmp_path)
    clock = [NOW]
    reads = iter([lambda key: sample(key, NOW, close=7 * DAY), lambda key: 1 / 0])

    # The second pass is also late by a full interval; the failed read is still the reason.
    passes(tmp_path, lambda home, provider, key: next(reads)(key), clock, [NOW, NOW + 2 * INTERVAL_MS], 1)
    captured, failed = ObservationStore(tmp_path).history("kalshi", "KX-0")
    assert failed["gap"] == "read_failed" and failed["sample"] is None
    assert captured["expires_ms"] == NOW + 7 * DAY
    assert (failed["rules_digest"], failed["expires_ms"]) == (captured["rules_digest"], captured["expires_ms"])


def test_a_sample_for_another_contract_becomes_a_gap(tmp_path):
    watch(tmp_path)

    def read(home, provider, key):
        return {**sample(key, NOW), "market_id": "KX-9"}

    assert CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1})["gaps"] == 1
    (row,) = ObservationStore(tmp_path).history("kalshi", "KX-0")
    assert row["gap"] == "read_failed" and row["sample"] is None


def test_replay_input_refuses_to_mix_capture_sources(tmp_path):
    watch(tmp_path)
    clock = [NOW]
    sources = iter(["Kalshi public API", "Offline fixture"])

    def read(home, provider, key):
        return {**sample(key, clock[0]), "source": next(sources)}

    passes(tmp_path, read, clock, [NOW, NOW + 15_000], 1)
    assert len(ObservationStore(tmp_path).history("kalshi", "KX-0")) == 2
    with pytest.raises(ValueError, match="different capture sources"):
        CaptureService(tmp_path).recording("kalshi", "KX-0")


@pytest.mark.parametrize(
    "raw", [b'{"kalshi":11}', b'{"kalshi":true}', b"{}", b'{"spot":1}', b"[1]", b"not json", b'{"kalshi":1,"kalshi":2}']
)
def test_invalid_capture_budgets_get_a_plain_message(tmp_path, raw):
    client = api(tmp_path)
    status, _, body = client.post(raw)
    assert status == 400
    assert body["error"] == {
        "code": "invalid_capture_budget",
        "message": "Set a whole capture budget from 0 to 10 for Kalshi, Polymarket or both.",
    }


def test_an_unavailable_archive_gets_a_plain_message_on_read_and_write(tmp_path):
    watch(tmp_path)
    client = api(tmp_path)
    (tmp_path / "markets" / "observations-v1.sqlite3").write_bytes(b"")
    unavailable = {"code": "capture_unavailable", "message": "The local capture archive could not be read or written."}
    for status, _, body in (client.get(), client.post(b'{"kalshi":1}')):
        assert status == 503 and body["error"] == unavailable


def test_an_oversized_capture_body_keeps_its_too_large_answer(tmp_path):
    watch(tmp_path)
    status, _, body = api(tmp_path, transport=object()).post(b'{"kalshi":1}' + b" " * 256)
    assert status == 413
    assert body["error"] == {"code": "payload_too_large", "message": "The submitted data is too large."}
    assert not (tmp_path / "markets" / "observations-v1.sqlite3").exists()


@pytest.mark.parametrize("query", ["?provider=kalshi", "?x", "?a=1&a=2"])
def test_capture_status_refuses_query_parameters(tmp_path, query):
    client = api(tmp_path)
    status, _, body = client.get(query)
    assert status == 400
    assert body["error"] == {"code": "invalid_capture_request", "message": "Unknown or repeated query parameter."}
    assert client.get()[0] == 200

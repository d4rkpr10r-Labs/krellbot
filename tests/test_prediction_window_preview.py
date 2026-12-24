"""Kalshi price windows retain original evidence and cannot authorize paper fills."""

import hashlib
import json
import os
import stat
import threading
from datetime import datetime, timezone
from urllib.parse import urlencode

import pytest

from krellbot.application.price_window import Windows
from krellbot.data.kalshi_public import BASE_URL
from krellbot.predictions.public_http import PredictionReadError
from tests.test_kalshi_market_history import (
    BASE,
    HOST,
    START,
    TICKER,
    FakeKalshi,
    _build_app,
    call,
    candle,
    candles,
    cut,
    iso,
    page,
    session,
    trade,
)
from tests.test_ns06_api import asgi_call

URL = f"{BASE}/{TICKER}/history-window"
PREVIEW = f"{URL}?start_ts={START}&end_ts={START + 240}&period_minutes=1"
MARKET = {"market": {"ticker": TICKER, "settlement_ts": iso(START - 86401)}}


def at(ident, seconds, ms=0):
    """A print at a whole second plus some milliseconds."""
    return trade(ident, seconds, created_time=iso(seconds, ms))


def utc(*parts):
    return int(datetime(*parts, tzinfo=timezone.utc).timestamp())


# Midnights in New York around the 2023 clock changes, then plain UTC midnights.
SPRING = [utc(2023, 3, 11, 5), utc(2023, 3, 12, 5), utc(2023, 3, 13, 4), utc(2023, 3, 14, 4)]
AUTUMN = [utc(2023, 11, 4, 4), utc(2023, 11, 5, 4), utc(2023, 11, 6, 5), utc(2023, 11, 7, 5)]
UTC_DAYS = [utc(2023, 11, 4), utc(2023, 11, 5), utc(2023, 11, 6), utc(2023, 11, 7)]


def script():
    """Provider replies in request order: candles first, then trades."""
    return (
        cut(),
        MARKET,
        candles(candle(START, True), candle(START + 60, True), candle(START + 120, True), candle(START + 240, True)),
        cut(),
        page(
            at("opening", START),
            at("first", START, 250),
            at("boundary", START + 60),
            at("after-boundary", START + 60, 500),
            at("gap", START + 150),
            at("edge", START + 240),
            at("late", START + 240, 500),
        ),
    )


def sourced(home):
    app = _build_app(home)
    headers = session(app) + [("Content-Type", "application/json")]
    app.state.krellbot.prediction_transport = FakeKalshi(*script())
    return app, headers


def imported(home, start, end, period, ends, prints=()):
    """Preview and import one window in process. Return its summary and the saved document."""
    windows = Windows()
    replies = (cut(), MARKET, candles(*(candle(close, True) for close in ends)), cut(), page(*prints))
    params = {"start_ts": str(start), "end_ts": str(end), "period_minutes": str(period)}
    summary = windows.preview(home, TICKER, params, session="s", offline=False, transport=FakeKalshi(*replies))
    windows.save(home, TICKER, summary["sha256"], "s")
    return summary, json.loads((home / "prediction-windows" / f"{summary['sha256']}.json").read_bytes())


def previewed(home):
    """Preview the scripted window in process without importing it. Return the store and the digest."""
    windows = Windows()
    params = {"start_ts": str(START), "end_ts": str(START + 240), "period_minutes": "1"}
    summary = windows.preview(home, TICKER, params, session="s", offline=False, transport=FakeKalshi(*script()))
    return windows, summary["sha256"]


def make_link(path, target):
    """Make path a link to target, or skip where this file system cannot."""
    try:
        path.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks unsupported on this fs: {exc}")


def test_preview_matches_archive_exactly_including_missing_candles_and_boundaries(tmp_path):
    app, headers = sourced(tmp_path)
    fake = app.state.krellbot.prediction_transport
    assert call(app, PREVIEW, [HOST])[0] == 403
    assert call(app, PREVIEW + "&period_minutes=1", headers)[0] == 400
    assert fake.calls == []
    status, response, preview = call(app, PREVIEW, headers)
    assert status == 200 and response["cache-control"] == "no-store"
    # The window is (start, end]. The candle ending at the start covers only earlier time, and the
    # prints at the start and after the end are outside, so no count includes them.
    assert preview["candle_count"] == 3 and preview["trade_count"] == 5 and preview["outside_trades"] == 2
    assert preview["aligned_trades"] == 4 and preview["unmatched_trades"] == 1
    assert preview["uncovered_ms"] == [[(START + 120) * 1000, (START + 180) * 1000]] and preview["gap_count"] == 1
    assert preview["realism"] == "prices_only"
    assert not (tmp_path / "prediction-windows").exists()
    digest = preview["sha256"]
    before = len(fake.calls)
    payload = json.dumps({"sha256": digest}).encode()
    assert call(app, URL, [HOST], "POST", payload)[0] == 403
    assert call(app, URL, headers, "POST", payload)[2] == preview
    assert call(app, URL, headers, "POST", payload)[2] == preview
    assert len(fake.calls) == before
    path = tmp_path / "prediction-windows" / f"{digest}.json"
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == digest and len(raw) == preview["bytes"]
    data = json.loads(raw)
    assert data["interval"] == "(start,end]"
    # A print at a candle's end belongs to that candle. One later in the same second belongs to the next.
    assert data["alignment"] == [
        {"end_ms": (START + 60) * 1000, "trade_ids": ["first", "boundary"]},
        {"end_ms": (START + 120) * 1000, "trade_ids": ["after-boundary"]},
        {"end_ms": (START + 240) * 1000, "trade_ids": ["edge"]},
    ]
    assert data["unmatched"] == ["gap"] and data["outside"] == ["opening", "late"]
    # The provider's replies are kept whole.
    assert len(data["candles"]["rows"]) == 4 and len(data["trades"]["rows"]) == 7
    restored = _build_app(tmp_path)
    auth = session(restored)
    assert asgi_call(restored, method="GET", path=f"{URL}/{digest}", headers=auth)[2] == raw
    path.write_text("corrupt")
    assert call(restored, f"{URL}/{digest}", auth)[0] == 409


@pytest.mark.parametrize("ends", [SPRING, AUTUMN, UTC_DAYS], ids=["23-hour day", "25-hour day", "UTC days"])
def test_daily_ends_a_clock_change_apart_are_adjacent(tmp_path, ends):
    # Half an hour into the second day. In a 25-hour day, that is before a 24-hour period would start.
    summary, data = imported(tmp_path, ends[0], ends[-1], 1440, ends, [at("early", ends[1] + 1800)])
    assert summary["uncovered_ms"] == [] and summary["candle_count"] == 3
    assert data["alignment"][1] == {"end_ms": ends[2] * 1000, "trade_ids": ["early"]}
    assert data["unmatched"] == []


def test_first_daily_candle_can_start_25_hours_before_its_end(tmp_path):
    # The window opens in the first hour of the 25-hour day, so the reply holds no earlier end.
    start = AUTUMN[1] + 1800
    summary, data = imported(tmp_path, start, AUTUMN[3], 1440, AUTUMN[2:], [at("early", AUTUMN[1] + 2700)])
    assert summary["uncovered_ms"] == [] and summary["aligned_trades"] == 1
    assert data["alignment"][0] == {"end_ms": AUTUMN[2] * 1000, "trade_ids": ["early"]}


def test_a_missing_day_is_still_reported_as_uncovered(tmp_path):
    ends = [utc(2023, 11, 3, 4), AUTUMN[1], AUTUMN[2]]
    summary, data = imported(tmp_path, ends[0], ends[2], 1440, ends, [at("quiet", ends[0] + 12 * 3600)])
    # The candle after the missing day starts at most 25 hours before its end.
    assert summary["uncovered_ms"] == [[ends[0] * 1000, (AUTUMN[1] - 25 * 3600) * 1000]]
    assert data["unmatched"] == ["quiet"]


@pytest.mark.parametrize("hours", [22, 23.5])
def test_daily_ends_less_than_a_day_apart_are_refused_unless_23_hours(tmp_path, hours):
    first = UTC_DAYS[0]
    with pytest.raises(PredictionReadError) as refused:
        imported(tmp_path, first, first + 2 * 86400, 1440, [first, first + int(hours * 3600)])
    assert refused.value.status == 502


@pytest.mark.parametrize(
    ("start", "ends", "late", "uncovered"),
    [
        # The candle ending at midnight on Nov 5 is missing, so its last half hour has no candle.
        (UTC_DAYS[0], [UTC_DAYS[0], UTC_DAYS[2]], UTC_DAYS[1] - 1800, [UTC_DAYS[0], UTC_DAYS[1]]),
        # The window opens at 23:30 on Nov 3, and the candle ending at midnight is missing.
        (UTC_DAYS[0] - 1800, [UTC_DAYS[1]], UTC_DAYS[0] - 900, [UTC_DAYS[0] - 1800, UTC_DAYS[0]]),
    ],
    ids=["between candles", "at the window start"],
)
def test_a_missing_utc_day_stays_unmatched_and_uncovered_to_its_end(tmp_path, start, ends, late, uncovered):
    # A daily candle ending at midnight UTC covers exactly the 24 hours before its end.
    summary, data = imported(tmp_path, start, ends[-1], 1440, ends, [at("late", late)])
    assert summary["uncovered_ms"] == [[uncovered[0] * 1000, uncovered[1] * 1000]]
    assert data["unmatched"] == ["late"] and summary["aligned_trades"] == 0


@pytest.mark.parametrize(
    "ends", [[utc(2023, 11, 8, 5), utc(2023, 11, 10, 5)], SPRING[::2]], ids=["24-hour day", "23-hour day"]
)
def test_after_a_missing_new_york_day_its_last_hours_count_toward_the_next_candle(tmp_path, ends):
    # With no end in the 25 hours before it, a candle ending at New York midnight starts 25 hours
    # before its end. That reaches one hour back into the missing day before a 24-hour day, two before a 23-hour day.
    start = ends[1] - 25 * 3600
    summary, data = imported(tmp_path, ends[0], ends[1], 1440, ends, [at("late", start + 1800)])
    assert summary["uncovered_ms"] == [[ends[0] * 1000, start * 1000]]
    assert data["alignment"] == [{"end_ms": ends[1] * 1000, "trade_ids": ["late"]}]
    assert data["unmatched"] == []


def test_a_utc_midnight_end_is_never_read_as_the_end_of_a_23_hour_day(tmp_path):
    first = UTC_DAYS[1] - 23 * 3600
    with pytest.raises(PredictionReadError) as refused:
        imported(tmp_path, first, UTC_DAYS[2], 1440, [first, UTC_DAYS[1]])
    assert refused.value.status == 502


def test_overlapping_candles_are_refused(tmp_path):
    app, headers = sourced(tmp_path)
    app.state.krellbot.prediction_transport = FakeKalshi(
        cut(), MARKET, candles(candle(START + 60, True), candle(START + 90, True)), cut(), page()
    )
    status, _, body = call(app, PREVIEW, headers)
    assert status == 502 and body["error"]["code"] == "price_window_unavailable"
    assert not (tmp_path / "prediction-windows").exists()


def test_confirmation_cannot_substitute_a_ticker_digest_or_payload(tmp_path):
    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    payload = json.dumps({"sha256": digest}).encode()
    assert call(app, URL.replace(TICKER, "OTHER"), headers, "POST", payload)[0] == 409
    assert call(app, URL, headers, "POST", json.dumps({"sha256": "f" * 64}).encode())[0] == 409
    assert call(app, URL, headers, "POST", b'{"sha256":"bad","rows":[]}')[0] == 400
    assert not (tmp_path / "prediction-windows").exists()


def test_import_requires_csrf_unique_keys_and_current_session(tmp_path):
    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    payload = json.dumps({"sha256": digest}).encode()
    assert call(app, URL, [(k, v) for k, v in headers if k != "X-Krellbot-CSRF"], "POST", payload)[0] == 403
    assert call(app, URL, headers, "POST", payload[:-1] + b"," + payload[1:])[0] == 400
    # A second signed-in session on the same workstation cannot import this session's preview.
    app.state.krellbot.sessions["second-session"] = "second-csrf"
    second = {"Cookie": "krellbot_session=second-session", "X-Krellbot-CSRF": "second-csrf"}
    assert call(app, URL, [(k, second.get(k, v)) for k, v in headers], "POST", payload)[0] == 409
    other = _build_app(tmp_path)
    auth = session(other) + [("Content-Type", "application/json")]
    assert call(other, URL, auth, "POST", payload)[0] == 409
    assert not (tmp_path / "prediction-windows").exists()
    assert call(app, URL, headers, "POST", payload)[0] == 200


def test_import_accepts_only_a_json_object_naming_just_the_digest(tmp_path):
    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    payload = json.dumps({"sha256": digest}).encode()
    plain = [(k, "text/plain" if k == "Content-Type" else v) for k, v in headers]
    assert call(app, URL, plain, "POST", payload)[0] == 400
    assert call(app, URL, headers, "POST", json.dumps({"sha256": digest, "rows": []}).encode())[0] == 400
    assert call(app, f"{URL}?sha256={digest}", headers, "POST", payload)[0] == 400
    assert not (tmp_path / "prediction-windows").exists()
    assert call(app, URL, headers, "POST", payload)[0] == 200


def test_download_serves_a_window_only_under_its_own_market(tmp_path):
    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    assert call(app, URL, headers, "POST", json.dumps({"sha256": digest}).encode())[0] == 200
    assert call(app, f"{BASE}/KXOTHER/history-window/{digest}", headers)[0] == 409
    assert call(app, f"{URL}/{digest}", headers)[0] == 200


def test_digest_matching_non_object_is_rejected(tmp_path):
    app, headers = sourced(tmp_path)
    raw = b"[]"
    digest = hashlib.sha256(raw).hexdigest()
    root = tmp_path / "prediction-windows"
    root.mkdir()
    (root / f"{digest}.json").write_bytes(raw)
    assert call(app, f"{URL}/{digest}", headers)[0] == 409


def test_eviction_size_bound_and_missing_data(tmp_path, monkeypatch):
    from krellbot.application import price_window

    app = _build_app(tmp_path)
    headers = session(app) + [("Content-Type", "application/json")]

    def empty():
        return FakeKalshi(cut(), MARKET, candles(), cut(), page())

    payloads = []
    for i in range(9):
        app.state.krellbot.prediction_transport = empty()
        preview = call(app, PREVIEW.replace(str(START + 240), str(START + 240 + i)), headers)[2]
        payloads.append(json.dumps({"sha256": preview["sha256"]}).encode())
        if i == 0:
            assert preview["uncovered_ms"] == [[START * 1000, (START + 240) * 1000]]
            assert preview["trade_count"] == preview["candle_count"] == 0
    assert call(app, URL, headers, "POST", payloads[0])[0] == 409
    assert not (tmp_path / "prediction-windows").exists()
    # Exactly eight previews stay: the second oldest can still be imported.
    assert call(app, URL, headers, "POST", payloads[1])[0] == 200
    monkeypatch.setattr(price_window, "_LIMIT", 1024)
    app.state.krellbot.prediction_transport = empty()
    assert call(app, PREVIEW, headers)[0] == 413


def test_failed_write_leaves_no_archive_and_a_later_import_succeeds(tmp_path, monkeypatch):
    from krellbot.application import price_window

    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    payload = json.dumps({"sha256": digest}).encode()
    path = tmp_path / "prediction-windows" / f"{digest}.json"
    real = price_window.atomic_write
    # A short write, as on a full disk, still renames the truncated file into place.
    monkeypatch.setattr(price_window, "atomic_write", lambda target, raw: real(target, raw[:-1]))
    assert call(app, URL, headers, "POST", payload)[0] == 409
    assert not path.exists()
    monkeypatch.setattr(price_window, "atomic_write", real)
    assert call(app, URL, headers, "POST", payload)[0] == 200
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest


def test_a_failure_after_the_rename_never_blocks_a_retry(tmp_path, monkeypatch):
    from krellbot.application import price_window

    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    payload = json.dumps({"sha256": digest}).encode()
    path = tmp_path / "prediction-windows" / f"{digest}.json"
    real = price_window.atomic_write

    def renamed_then_failed(missing):
        def write(target, raw):
            real(target, raw[: len(raw) - missing])
            raise OSError("folder sync failed")

        return write

    # A short file renamed into place before the failure is removed.
    monkeypatch.setattr(price_window, "atomic_write", renamed_then_failed(1))
    assert call(app, URL, headers, "POST", payload)[0] == 409
    assert not path.exists()
    # A complete one is kept: a good file is never removed.
    monkeypatch.setattr(price_window, "atomic_write", renamed_then_failed(0))
    assert call(app, URL, headers, "POST", payload)[0] == 409
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    monkeypatch.setattr(price_window, "atomic_write", real)
    assert call(app, URL, headers, "POST", payload)[0] == 200


def test_an_import_replaces_a_file_that_does_not_hash_to_its_name_but_never_a_good_one(tmp_path, monkeypatch):
    from krellbot.application import price_window

    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    payload = json.dumps({"sha256": digest}).encode()
    path = tmp_path / "prediction-windows" / f"{digest}.json"
    path.parent.mkdir()
    path.write_bytes(b'{"format":')  # As an interrupted earlier import could leave it.
    assert call(app, URL, headers, "POST", payload)[0] == 200
    good = path.read_bytes()
    assert hashlib.sha256(good).hexdigest() == digest
    # Confirming again verifies the saved file and never writes it.
    writes = []
    monkeypatch.setattr(price_window, "atomic_write", lambda *args: writes.append(args))
    assert call(app, URL, headers, "POST", payload)[0] == 200
    assert writes == [] and path.read_bytes() == good


def test_an_import_never_replaces_or_removes_a_link_to_a_file_outside_the_folder(tmp_path):
    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    outside = tmp_path / "elsewhere.json"
    outside.write_bytes(b"not a window")
    link = tmp_path / "prediction-windows" / f"{digest}.json"
    link.parent.mkdir()
    make_link(link, outside)
    assert call(app, URL, headers, "POST", json.dumps({"sha256": digest}).encode())[0] == 409
    assert link.is_symlink() and outside.read_bytes() == b"not a window"


def test_an_import_never_writes_through_a_link_planted_beside_the_file(tmp_path):
    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    outside = tmp_path / "elsewhere.json"
    outside.write_bytes(b"not a window")
    folder = tmp_path / "prediction-windows"
    folder.mkdir()
    planted = folder / f"{digest}.json.tmp"  # The name a fixed temporary file would take.
    make_link(planted, outside)
    assert call(app, URL, headers, "POST", json.dumps({"sha256": digest}).encode())[0] == 200
    saved = folder / f"{digest}.json"
    assert outside.read_bytes() == b"not a window" and planted.is_symlink()
    assert not saved.is_symlink() and hashlib.sha256(saved.read_bytes()).hexdigest() == digest
    assert sorted(path.name for path in folder.iterdir()) == [saved.name, planted.name]
    if os.name != "nt":
        assert stat.S_IMODE(saved.stat().st_mode) == 0o600


def test_a_failed_write_leaves_no_temporary_file_and_a_retry_succeeds(tmp_path, monkeypatch):
    windows, digest = previewed(tmp_path)
    folder = tmp_path / "prediction-windows"

    def interrupted(source, target):
        raise OSError("rename failed")

    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(OSError):
        windows.save(tmp_path, TICKER, digest, "s")
    monkeypatch.undo()
    assert list(folder.iterdir()) == []
    windows.save(tmp_path, TICKER, digest, "s")
    assert [path.name for path in folder.iterdir()] == [f"{digest}.json"]


def test_an_import_and_a_download_refuse_a_link_even_to_the_exact_window(tmp_path):
    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    payload = json.dumps({"sha256": digest}).encode()
    assert call(app, URL, headers, "POST", payload)[0] == 200
    saved = tmp_path / "prediction-windows" / f"{digest}.json"
    outside = saved.rename(tmp_path / "elsewhere.json")
    make_link(saved, outside)
    assert call(app, f"{URL}/{digest}", headers)[0] == 409
    assert call(app, URL, headers, "POST", payload)[0] == 409
    assert saved.is_symlink() and hashlib.sha256(outside.read_bytes()).hexdigest() == digest


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes need POSIX")
def test_a_download_refuses_a_named_pipe_without_waiting_for_a_writer(tmp_path):
    digest = "a" * 64
    pipe = tmp_path / "prediction-windows" / f"{digest}.json"
    pipe.parent.mkdir()
    os.mkfifo(pipe)
    refusals = []

    def download():
        with pytest.raises(PredictionReadError) as refused:
            Windows().download(tmp_path, TICKER, digest)
        refusals.append(refused.value.status)

    reader = threading.Thread(target=download, daemon=True)
    reader.start()
    reader.join(5)
    assert not reader.is_alive() and refusals == [409]


def test_a_download_refuses_a_saved_window_over_the_size_limit(tmp_path, monkeypatch):
    from krellbot.application import price_window

    app, headers = sourced(tmp_path)
    preview = call(app, PREVIEW, headers)[2]
    assert call(app, URL, headers, "POST", json.dumps({"sha256": preview["sha256"]}).encode())[0] == 200
    # One byte under the file's size, so a bounded read still takes in the whole file.
    monkeypatch.setattr(price_window, "_LIMIT", preview["bytes"] - 1)
    assert call(app, f"{URL}/{preview['sha256']}", headers)[0] == 409


def test_two_imports_of_one_window_at_once_write_it_once(tmp_path, monkeypatch):
    from krellbot.application import price_window

    windows, digest = previewed(tmp_path)
    real = price_window.atomic_write
    writes, saved = [], []
    entered, release = threading.Event(), threading.Event()

    def slow(target, raw):
        writes.append(target)
        entered.set()
        assert release.wait(5)
        real(target, raw)

    def save():
        saved.append(windows.save(tmp_path, TICKER, digest, "s")["sha256"])

    monkeypatch.setattr(price_window, "atomic_write", slow)
    imports = [threading.Thread(target=save), threading.Thread(target=save)]
    imports[0].start()
    assert entered.wait(5)
    imports[1].start()
    imports[1].join(0.5)  # Unless the first import holds the lock, the second reaches the write by now.
    release.set()
    for thread in imports:
        thread.join(5)
    assert saved == [digest, digest] and len(writes) == 1


def test_preview_reads_what_the_two_history_requests_read_and_keeps_retry_after(tmp_path):
    app, headers = sourced(tmp_path)
    window = app.state.krellbot.prediction_transport
    assert call(app, PREVIEW, headers)[0] == 200
    history = FakeKalshi(*script())
    app.state.krellbot.prediction_transport = history
    span = f"start_ts={START}&end_ts={START + 240}"
    assert call(app, f"{BASE}/{TICKER}/history?resource=candles&period_minutes=1&{span}", headers)[0] == 200
    assert call(app, f"{BASE}/{TICKER}/history?resource=trades&{span}", headers)[0] == 200
    assert window.calls == history.calls
    busy = PredictionReadError(
        429, "prediction_rate_limited", "The provider is busy. Try again shortly.", retry_after=7
    )
    app.state.krellbot.prediction_transport = FakeKalshi(busy)
    status, response, body = call(app, PREVIEW, headers)
    assert status == 429 and response["retry-after"] == "7"
    assert body["error"]["code"] == "prediction_rate_limited"


def test_window_routes_refuse_a_foreign_origin_or_host_before_any_read(tmp_path):
    app, headers = sourced(tmp_path)
    fake = app.state.krellbot.prediction_transport
    digest = "a" * 64
    payload = json.dumps({"sha256": digest}).encode()
    for name, value in (("Origin", "http://evil.example"), ("Host", "evil.example")):
        changed = [(k, value if k == name else v) for k, v in headers]
        assert call(app, PREVIEW, changed)[0] == 403
        assert call(app, URL, changed, "POST", payload)[0] == 403
        assert call(app, f"{URL}/{digest}", changed)[0] == 403
    assert fake.calls == []
    assert not (tmp_path / "prediction-windows").exists()


def test_offline_preview_reads_only_the_local_fixture_and_labels_it(tmp_path, monkeypatch):
    app, headers = sourced(tmp_path)
    recorder = app.state.krellbot.prediction_transport
    assert call(app, PREVIEW, headers)[0] == 200
    responses = {
        BASE_URL + subpath + ("?" + urlencode(params) if params else ""): reply
        for (subpath, params), reply in zip(recorder.calls, script())
    }
    fixture = tmp_path / "markets" / "kalshi"
    fixture.mkdir(parents=True)
    (fixture / "fixture.json").write_text(json.dumps({"observed_at_ms": START * 1000, "responses": responses}))
    public = FakeKalshi()
    app.state.krellbot.prediction_transport = public
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    status, _, preview = call(app, PREVIEW, headers)
    assert status == 200 and preview["origin"] == "Fixture" and public.calls == []
    payload = json.dumps({"sha256": preview["sha256"]}).encode()
    assert call(app, URL, headers, "POST", payload)[0] == 200
    saved = json.loads((tmp_path / "prediction-windows" / f"{preview['sha256']}.json").read_bytes())
    assert saved["candles"]["origin"] == saved["trades"]["origin"] == "Fixture"


def test_imported_window_cannot_drive_book_replay_or_enter_the_observation_archive(tmp_path):
    import pytest

    from krellbot.predictions.replay import replay

    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    assert call(app, URL, headers, "POST", json.dumps({"sha256": digest}).encode())[0] == 200
    archived = json.loads((tmp_path / "prediction-windows" / f"{digest}.json").read_bytes())
    with pytest.raises(ValueError, match="Invalid recording format"):
        replay(archived, {})
    assert not (tmp_path / "markets").exists()

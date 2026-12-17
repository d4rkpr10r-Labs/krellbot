"""An event quote and its eligibility evidence must be published as one usable pair."""

import json
from decimal import Decimal

import pytest

from krellbot.application import global_loss

KEY = ("kalshi", "retained", "yes")
PRICE = Decimal("0.310")
UNKNOWN = ("unknown", None, None)


def _write(home, *, observed=100, close=180):
    global_loss.record_mark(home, *KEY, PRICE, 110, window=(0, close, observed))
    return global_loss._mark_path(home, KEY)


def _read(home, at=120):
    return global_loss.read_mark(home, *KEY, now_ms=at, age=300)


def test_quote_bytes_stay_stable_while_new_market_terms_shorten_lifetime(tmp_path):
    path = _write(tmp_path)
    original = b'{"at_ms": 110, "key": ["kalshi", "retained", "yes"], "price": "0.310"}'
    assert path.read_bytes() == original and _read(tmp_path, 159) == ("fresh", PRICE, 110)
    _write(tmp_path, observed=115, close=150)
    assert path.read_bytes() == original and _read(tmp_path, 149) == ("fresh", PRICE, 110)
    assert _read(tmp_path, 150) == UNKNOWN


@pytest.mark.parametrize("damage", ["mark", "clock", "missing", "old_proof"])
def test_modified_or_unpaired_evidence_needs_a_new_observation(tmp_path, damage):
    path = _write(tmp_path)
    proof = path.with_suffix(".window-v1")
    if damage == "mark":
        path.write_bytes(path.read_bytes().replace(b"0.310", b"0.410"))
    elif damage == "clock":
        proof.write_bytes(proof.read_bytes().replace(b"180", b"200"))
    elif damage == "missing":
        proof.unlink()
    else:
        old = proof.read_bytes()
        _write(tmp_path, observed=115, close=150)
        proof.write_bytes(old)
    assert _read(tmp_path) == UNKNOWN
    global_loss.record_mark(tmp_path, *KEY, PRICE, 109, window=(0, 200, 105))
    assert _read(tmp_path) == UNKNOWN
    global_loss.record_mark(tmp_path, *KEY, PRICE, 125, window=(0, 200, 124))
    assert _read(tmp_path, 126) == ("fresh", PRICE, 125)


@pytest.mark.parametrize("failure", [".json", ".window-v1"])
def test_interrupted_republication_cannot_reuse_identical_price_or_timestamp(tmp_path, monkeypatch, failure):
    path = _write(tmp_path)
    original = global_loss.atomic_write

    def interrupt(target, data, **kwargs):
        if target.suffix == failure:
            raise OSError("publication interrupted")
        original(target, data, **kwargs)

    monkeypatch.setattr(global_loss, "atomic_write", interrupt)
    with pytest.raises(OSError, match="publication interrupted"):
        _write(tmp_path, observed=115, close=150)
    assert json.loads(path.read_bytes())["price"] == str(PRICE)
    assert _read(tmp_path, 151) == UNKNOWN


def test_spot_price_still_has_only_one_file(tmp_path):
    key = ("coinbase", "ETH-USD", "spot")
    global_loss.record_mark(tmp_path, *key, PRICE, 110)
    path = global_loss._mark_path(tmp_path, key)
    assert list(path.parent.iterdir()) == [path]
    assert global_loss.read_mark(tmp_path, *key, now_ms=120, age=300) == ("fresh", PRICE, 110)


def test_admission_waits_for_a_pair_but_status_stays_read_only(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from krellbot.application import exposure

    pool = {
        "pool_id": "event:kalshi:test",
        "venue": KEY[0],
        "currency": "USD",
        "status": "recorded",
        "realized_after_fees": "0",
        "open_cost": "0.31",
        "positions": [{"market": KEY[1], "side": KEY[2], "quantity": "1", "status": "open"}],
    }
    monkeypatch.setattr(exposure, "paper_exposure", lambda *a, **kw: {"pools": [pool], "sources": {}})
    monkeypatch.setattr(global_loss.time, "time_ns", lambda: 120_000_000)
    global_loss.save(tmp_path, {"revision": 0, "limits": {"USD": "1"}, "max_age_seconds": 60})
    _write(tmp_path)
    between, waiting = Event(), Event()
    lock, publish = global_loss.home_file_lock, global_loss.atomic_write

    def pause(path, *args, **kwargs):
        if path.suffix == ".window-v1":
            between.set()
            assert waiting.wait(10)
        publish(path, *args, **kwargs)

    def check_lock(*args, **kwargs):
        if between.is_set():
            waiting.set()
        return lock(*args, **kwargs)

    monkeypatch.setattr(global_loss, "home_file_lock", check_lock)
    monkeypatch.setattr(global_loss, "atomic_write", pause)
    with ThreadPoolExecutor(max_workers=1) as executor:
        result = executor.submit(_write, tmp_path, observed=115, close=150)
        try:
            assert between.wait(10)
            assert global_loss.report(tmp_path)["usage"]["USD"]["state"] == "unknown"
            assert not waiting.is_set()
            assert global_loss.refusal(tmp_path) is None
            assert waiting.is_set()
        finally:
            waiting.set()
        result.result()


def test_unbudgeted_event_does_not_wait_on_an_unrelated_writer(tmp_path, monkeypatch):
    from krellbot.application import exposure

    pool = {"pool_id": "event:kalshi:test", "currency": "USD", "positions": [{"status": "open"}]}
    monkeypatch.setattr(exposure, "paper_exposure", lambda *a, **kw: {"pools": [pool], "sources": {}})
    global_loss.save(tmp_path, {"revision": 0, "limits": {"pUSD": "1"}, "max_age_seconds": 60})
    monkeypatch.setattr(global_loss, "home_file_lock", lambda *a: pytest.fail("no budget for this event"))
    assert global_loss.refusal(tmp_path) is None


@pytest.mark.parametrize("failure", [".json", ".window-v1"])
@pytest.mark.parametrize("delayed", [112, 115])
def test_interrupted_shorter_session_cannot_be_extended_by_delayed_terms(tmp_path, monkeypatch, failure, delayed):
    _write(tmp_path)
    original = global_loss.atomic_write

    def interrupt(target, data, **kwargs):
        if target.suffix == failure:
            raise OSError("interrupted cutoff")
        original(target, data, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(global_loss, "atomic_write", interrupt)
        with pytest.raises(OSError, match="interrupted cutoff"):
            _write(tmp_path, observed=115, close=150)

    # Depth advanced, but the longer session was sampled before (or at)
    # the interrupted correction. It cannot authorize a price beyond 150.
    global_loss.record_mark(tmp_path, *KEY, PRICE, 120, window=(0, 180, delayed))
    assert _read(tmp_path, 151) == UNKNOWN
    global_loss.record_mark(tmp_path, *KEY, PRICE, 155, window=(0, 180, 152))
    assert _read(tmp_path, 156) == ("fresh", PRICE, 155)


def test_clock_staging_failure_withdraws_the_previous_cutoff(tmp_path, monkeypatch):
    _write(tmp_path)
    original = global_loss.atomic_write

    def full(target, data, **kwargs):
        if target.suffix == ".pending-v1":
            raise OSError("clock storage unavailable")
        original(target, data, **kwargs)

    monkeypatch.setattr(global_loss, "atomic_write", full)
    with pytest.raises(OSError, match="clock storage unavailable"):
        _write(tmp_path, observed=115, close=150)
    assert _read(tmp_path, 151) == UNKNOWN
    monkeypatch.setattr(global_loss, "atomic_write", original)
    for observed in (112, 115):
        global_loss.record_mark(tmp_path, *KEY, PRICE, 120, window=(0, 180, observed))
        assert _read(tmp_path, 151) == UNKNOWN
    global_loss.record_mark(tmp_path, *KEY, PRICE, 155, window=(0, 180, 152))
    assert _read(tmp_path, 156) == ("fresh", PRICE, 155)


def test_interruption_at_proof_retirement_already_blocks_delayed_terms(tmp_path, monkeypatch):
    path = _write(tmp_path)
    original = type(path).unlink

    def retire(target, *args, **kwargs):
        original(target, *args, **kwargs)
        if target == path.with_suffix(".window-v1"):
            raise InterruptedError("proof retired")

    with monkeypatch.context() as patch:
        patch.setattr(type(path), "unlink", retire)
        with pytest.raises(InterruptedError, match="proof retired"):
            _write(tmp_path, observed=115, close=150)
    global_loss.record_mark(tmp_path, *KEY, PRICE, 120, window=(0, 180, 112))
    assert _read(tmp_path, 151) == UNKNOWN
    global_loss.record_mark(tmp_path, *KEY, PRICE, 155, window=(0, 180, 152))
    assert _read(tmp_path, 156) == ("fresh", PRICE, 155)


def test_interrupted_fallback_respects_the_newer_of_two_failed_clocks(tmp_path, monkeypatch):
    path = _write(tmp_path)
    pending = path.with_suffix(".pending-v1")
    pending.write_bytes(b"110")
    write = global_loss.atomic_write
    unlink = type(path).unlink

    def full(target, data, **kwargs):
        if target == pending:
            raise OSError("clock storage unavailable")
        write(target, data, **kwargs)

    def stop(target, *args, **kwargs):
        if target == pending:
            raise InterruptedError("before removal")
        unlink(target, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(global_loss, "atomic_write", full)
        patch.setattr(type(path), "unlink", stop)
        with pytest.raises(InterruptedError, match="before removal"):
            _write(tmp_path, observed=115, close=150)
    global_loss.record_mark(tmp_path, *KEY, PRICE, 120, window=(0, 180, 112))
    assert _read(tmp_path, 151) == UNKNOWN

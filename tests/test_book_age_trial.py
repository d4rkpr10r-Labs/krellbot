"""Offline transport comparisons never qualify the real workstation."""

import hashlib
import json
import socket

import pytest

NOW = 1_800_000_000_000


def _sample(i, **changes):
    row = {
        "provider": "kalshi",
        "key": "PRIVATE-MARKET",
        "identity": "f" * 64,
        "mode": "compare",
        "rest": 120,
        "stream": 10,
        "at_ms": NOW - (30 - i) * 1000,
        "fallback": False,
    }
    return row | changes


def test_offline_trial_runs_all_four_decoders_and_revokes_on_disconnect(home, monkeypatch):
    from bench.book_age import synthetic

    def refused(*args, **kwargs):
        pytest.fail("Offline trial tried to contact a network")

    monkeypatch.setattr(socket.socket, "connect", refused)
    before = set(home.rglob("*"))
    result = synthetic()
    assert result == synthetic()
    assert result["source"] == "synthetic"
    assert set(home.rglob("*")) == before
    paired = result["paired"]
    assert paired["unobserved"] == []
    assert {r["provider"] for r in paired["groups"]} == {"coinbase", "kraken", "kalshi", "polymarket"}
    for row in paired["groups"]:
        assert row["pairs"] == 30 and row["would_select"] == "stream"
        assert row["rest"] == {"attempts": 30, "unknown": 0, "p95_ms": 120}
        # Polymarket ages use the older native leg, not local receipt time.
        poly = row["provider"] == "polymarket"
        assert row["scope"] == ("provider_time" if poly else "local_receipt")
        assert row["stream"] == {"attempts": 30, "unknown": 0, "p95_ms": 40 if poly else 10}
    assert len(result["after_disconnect"]["groups"]) == 4
    for row in result["after_disconnect"]["groups"]:
        assert row["pairs"] == 0 and row["would_select"] == "rest"
        assert row["fallbacks"] == 1 and row["rest"]["attempts"] == 31
        assert row["stream"] == {"attempts": 31, "unknown": 1, "p95_ms": None}


def test_import_keeps_source_home_and_automatic_choice_untouched(home, capsys):
    from bench.book_age import main
    from krellbot.application.observation_measurements import report

    path = home / "private-name.json"
    rows = [_sample(i) for i in range(30)] + [_sample(30, identity="b" * 64, stream=None)]
    blob = json.dumps(rows).encode()
    path.write_bytes(blob)
    before = set(home.rglob("*"))
    assert main(["--recording", str(path), "--as-of-ms", str(NOW)]) == 0
    out = capsys.readouterr().out
    assert all(token not in out for token in ("PRIVATE-MARKET", "private-name", str(home), "f" * 64))
    result = json.loads(out)
    assert result["source"] == "unverified_local_recording" and not result["selection_applied"]
    snap = result["snapshot"]
    assert snap["recording_sha256"] == hashlib.sha256(blob).hexdigest()
    assert snap["unobserved"] == ["coinbase", "kraken", "polymarket"]
    good, gap = sorted(snap["groups"], key=lambda r: -r["pairs"])
    assert good["pairs"] == 30 and good["would_select"] == "stream"
    assert gap["pairs"] == 0 and gap["would_select"] == "rest" and gap["stream"]["p95_ms"] is None
    assert path.read_bytes() == blob and set(home.rglob("*")) == before
    assert report(home, NOW)["items"] == []


@pytest.mark.parametrize("as_of", [NOW - 1001, NOW + 86_400_000])
def test_future_and_expired_samples_never_promote_a_stream(as_of):
    from bench.book_age import replay

    row = replay(json.dumps([_sample(i) for i in range(30)]).encode(), as_of)["groups"][0]
    assert row["would_select"] == "rest" and row["pairs"] == 0
    assert row["paired_p95_ms"] == {"rest": None, "stream": None}


@pytest.mark.parametrize(
    "data",
    [
        b"x" * (1_048_576 + 1),
        b"[" * 1200,
        b'[{"key":"private-note","key":"other"}]',
        json.dumps([_sample(0, rest=True)]).encode(),
        json.dumps([_sample(0, credentials="private-note")]).encode(),
        json.dumps([_sample(0, mode="rest")]).encode(),
        json.dumps([_sample(0, fallback=True)]).encode(),
        json.dumps([_sample(0)] * 2049).encode(),
    ],
    ids=["oversized", "depth", "duplicate", "bool_age", "private", "impossible_stream", "fallback", "row_count"],
)
def test_broken_or_impossible_rows_refused_without_private_values(home, capsys, data):
    from bench.book_age import main

    path = home / "private-path"
    path.write_bytes(data)
    assert main(["--recording", str(path), "--as-of-ms", str(NOW)]) == 2
    out, err = capsys.readouterr()
    assert not out and "private" not in err and str(home) not in err and "recording" in err.lower()


def test_empty_recording_carries_no_default_observations():
    from bench.book_age import replay

    snap = replay(b"[]", NOW)
    assert snap["groups"] == [] and len(snap["unobserved"]) == 4


def test_invalid_replay_clock_does_not_echo_raw_input(capsys):
    from bench.book_age import main

    with pytest.raises(SystemExit) as err:
        main(["--recording", "private-file", "--as-of-ms", "private-input"])
    assert err.value.code == 2
    out, log = capsys.readouterr()
    assert not out and "private" not in log


def test_comparison_breaks_are_kept_even_if_later_pairs_are_faster():
    from bench.book_age import replay

    rows = [_sample(i) for i in range(30)]
    rows[7]["stream"] = None
    row = replay(json.dumps(rows).encode(), NOW)["groups"][0]
    assert row["would_select"] == "rest" and row["pairs"] == 22
    assert row["stream"] == {"unknown": 1, "p95_ms": None, "attempts": 30}
    assert row["paired_p95_ms"] == {"rest": 120, "stream": 10}

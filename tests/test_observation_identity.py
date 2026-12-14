"""A recent timestamp cannot stand in for a verifiable recording and token pair."""

import pytest

from krellbot.application.capture import CaptureService, observation_age
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import change_watchlist
from krellbot.predictions.replay import capture
from tests.test_observation_capture import NOW, sample
from tests.test_polymarket_public_binary_markets import Transport


def _watch(home, provider, market):
    change_watchlist(home, {"action": "save", "provider": provider, "market_id": market, "title": "Watched contract"})


def _polymarket(home, monkeypatch, version="v1"):
    monkeypatch.setattr("time.time_ns", lambda: NOW * 1_000_000)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    fake = Transport()
    if version == "v2":
        fake.row.update(version="v2", positionIds=fake.row.pop("clobTokenIds"))
    return capture(home, "polymarket", "123", transport=fake)


@pytest.fixture(
    params=[
        "missing_format",
        "missing_source",
        "unsupported_version",
        "other_provider_source",
        "extra_field",
        "missing_identity",
        "duplicate_tokens",
        "wrong_market",
        "invalid_condition",
        "overflow",
        "book_mismatch",
    ]
)
def malformed(tmp_path, monkeypatch, request):
    fault = request.param
    record = sample("KX-0", NOW)
    if fault in ("missing_format", "missing_source"):
        del record[fault.removeprefix("missing_")]
    elif fault == "unsupported_version":
        record["format"] = "krellbot.prediction-recording.v999"
    elif fault == "other_provider_source":
        record["source"] = "Polymarket public data"
    elif fault == "extra_field":
        record["unknown"] = True
    else:
        record = _polymarket(tmp_path, monkeypatch)
        frame = record["observations"][0]
        if fault == "book_mismatch":
            frame["book"]["instrument"]["yes_asset_id"] = "77"
        else:
            # An invalid mapping can agree byte for byte on market and book.
            for row in (frame, frame["book"]):
                identity = row["instrument"]
                if fault == "missing_identity":
                    row["instrument"] = None
                elif fault == "duplicate_tokens":
                    identity["yes_asset_id"] = identity["no_asset_id"]
                elif fault == "wrong_market":
                    identity["market_id"] = "777"
                elif fault == "invalid_condition":
                    identity["condition_id"] = "0x123"
                elif fault == "overflow":
                    identity["no_asset_id"] = str(2**256)
    return record


def test_bad_identity_at_capture_spends_one_attempt_and_records_only_a_gap(tmp_path, malformed):
    provider, market = malformed["provider"], malformed["market_id"]
    _watch(tmp_path, provider, market)
    service = CaptureService(tmp_path, reader=lambda *_: malformed, clock_ms=lambda: NOW)
    result = service.run_once({provider: 1})
    assert result["attempts"][provider] == result["gaps"] == 1
    assert result["captured"] == 0
    (row,) = service.store.history(provider, market)
    assert row["sample"] is None and row["gap"] == "read_failed"
    assert observation_age(tmp_path, service.store, NOW)["unknown"] == 1
    assert not (tmp_path / "ops.sqlite").exists()


def test_invalid_latest_identity_prevents_partial_or_fallback_percentile(tmp_path, malformed, monkeypatch):
    provider, market = malformed["provider"], malformed["market_id"]
    _watch(tmp_path, provider, market)
    _watch(tmp_path, "kalshi", "KX-1")
    previous = _polymarket(tmp_path, monkeypatch) if provider == "polymarket" else sample(market, NOW)
    previous["observations"][0]["captured_at_ms"] = NOW - 1
    previous["observations"][0]["market"]["observed_at_ms"] = NOW - 1
    previous["observations"][0]["book"]["observed_at_ms"] = NOW - 1
    store = ObservationStore(tmp_path)
    for data in (previous, sample("KX-1", NOW - 500), malformed):
        assert store.append(
            data["provider"],
            data["market_id"],
            sample=data,
            observed_ms=data["observations"][0]["captured_at_ms"],
            next_due_ms=NOW + 15_000,
            expires_ms=None,
            rules_digest=None,
        )
    reopened = ObservationStore(tmp_path, read_only=True)
    assert observation_age(tmp_path, reopened, NOW) == {
        "watched": 2,
        "ages_ms": [500],
        "p95_ms": None,
        "unknown": 1,
        "shortfall": 1,
    }
    assert [row["sample"] for row in reopened.history(provider, market)] == [previous, malformed]


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_legacy_fixture_and_public_binary_identities_keep_their_age_after_restart(tmp_path, monkeypatch, version):
    _watch(tmp_path, "kalshi", "KX-0")
    _watch(tmp_path, "polymarket", "123")
    records = {"kalshi": sample("KX-0", NOW - 400), "polymarket": _polymarket(tmp_path, monkeypatch, version)}
    service = CaptureService(tmp_path, reader=lambda _, provider, __: records[provider], clock_ms=lambda: NOW)
    assert service.run_once({"kalshi": 1, "polymarket": 1})["captured"] == 2
    reopened = CaptureService(tmp_path)
    assert observation_age(tmp_path, reopened.store, NOW) == {
        "watched": 2,
        "ages_ms": [300, 400],
        "p95_ms": 400,
        "unknown": 0,
        "shortfall": 0,
    }
    for provider, record in records.items():
        assert reopened.recording(provider, record["market_id"]) == record


def test_capture_requires_a_single_frame_array_before_storage(tmp_path):
    record = sample("KX-0", NOW)
    record["observations"] = tuple(record["observations"])
    _watch(tmp_path, "kalshi", "KX-0")
    service = CaptureService(tmp_path, reader=lambda *_: record, clock_ms=lambda: NOW)
    assert service.run_once({"kalshi": 1})["gaps"] == 1


def test_valid_recording_without_a_book_remains_history_with_unknown_age(tmp_path):
    record = sample("KX-0", NOW)
    record["source"] = "Kalshi public data"
    record["observations"][0]["book"] = None
    _watch(tmp_path, "kalshi", "KX-0")
    service = CaptureService(tmp_path, reader=lambda *_: record, clock_ms=lambda: NOW)
    assert service.run_once({"kalshi": 1})["captured"] == 1
    assert service.recording("kalshi", "KX-0") == record
    assert observation_age(tmp_path, service.store, NOW)["unknown"] == 1

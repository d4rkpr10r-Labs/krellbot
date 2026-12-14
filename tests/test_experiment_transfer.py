"""Only pinned synthetic material can cross the workstation boundary as attachments."""

import json

import pytest

from krellbot.application import experiment_transfer as transfer
from krellbot.application.experiment_verifier import record, verify
from krellbot.research import experiment_manifest as manifest
from tests.test_experiment_manifest import options, sample
from tests.test_experiment_verifier import data, seal, spot
from tests.test_prediction_exact_replay import exact, tape
from tests.test_research_trace_fills import _pack


def test_pinned_synthetic_pack_and_candles_verify_without_any_files_or_arming(tmp_path):
    pack, data = transfer.sample()
    assert len(data["candles"]) == 50
    body = record(tmp_path / "source", pack, data, starting_cash="10000", costs=options(False))
    raw = transfer.export(body)
    assert b"rehearsal-sma-cross" in raw and b'"candles":' in raw
    assert b'"note"' not in raw
    draft = transfer.inspect(raw)
    assert draft["status"] == "draft" and draft["embedded"] is True
    restored, source = transfer.attach(raw)
    assert (restored, source) == (body, data)
    fresh = tmp_path / "fresh"
    assert verify(fresh, restored, source)["status"] == "verified"
    assert not fresh.exists()


def test_embedded_by_digest_never_by_label_filename_or_fixture_claim(tmp_path):
    pack, source = transfer.sample()
    source["candles"][0]["volume"] = "777.1"
    body = record(tmp_path, pack, source, starting_cash="10000", costs=options(False))
    raw = transfer.export(body)
    assert not transfer.inspect(raw)["embedded"]
    assert b"777.1" not in raw and b"rehearsal-sma-cross" not in raw
    assert transfer.attach(raw, pack=pack, data=source) == (body, source)


@pytest.mark.parametrize("event", (False, True))
def test_private_text_detached_even_when_it_is_valid_pack_metadata(event, tmp_path):
    pack = exact()["pack"] if event else _pack()
    source = tape() if event else data()
    planted = "Bearer PrivateSecret /Users/private/cache.csv"
    if event:
        pack["forecast"]["source"] = planted
        body = record(tmp_path, pack, source)
    else:
        pack.update(author="PrivateSecret", origin=planted, label="personal notes")
        body = record(tmp_path, pack, source, starting_cash="10000", costs=options(False))
    raw = transfer.export(body)
    overview = transfer.inspect(raw)
    assert overview["status"] == "draft" and overview["embedded"] is False
    assert overview["pack_sha256"] == manifest.digest(pack)
    assert overview["input_sha256"] == manifest.digest(source)
    for value in (
        "PrivateSecret",
        "private",
        "personal notes",
        "Bearer",
        "/Users/",
        "Fixture",
        "observations",
        "candles",
    ):
        assert value not in raw.decode() and value not in str(overview)
    for invalid in ({}, {"pack": pack}, {"data": source}, {"pack": {}, "data": source}, {"pack": pack, "data": {}}):
        with pytest.raises(ValueError):
            transfer.attach(raw, **invalid)
    restored, attached = transfer.attach(raw, pack=pack, data=source)
    assert restored == body and attached == source
    assert verify(tmp_path / "other", restored, attached)["status"] == "verified"


def test_resealed_fake_embedded_pack_or_data_refused_without_executing(tmp_path):
    pack, source = transfer.sample()
    raw = transfer.export(record(tmp_path, pack, source, starting_cash="10000", costs=options(False)))
    marker = tmp_path / "pwn"
    payload = f"__import__('pathlib').Path({str(marker)!r}).touch()"
    for key in ("pack", "data"):
        doc = json.loads(raw)
        doc["example"][key]["script"] = payload
        del doc["transfer_sha256"]
        doc["transfer_sha256"] = manifest.digest(doc)
        with pytest.raises(ValueError) as error:
            transfer.inspect(json.dumps(doc).encode())
        assert "pathlib" not in str(error.value)
    assert not marker.exists()


def test_import_is_inert_duplicate_safe_and_rejects_scripts_and_path_fields(tmp_path, monkeypatch):
    def blocked(*_args, **_kwargs):
        pytest.fail("import must never evaluate an indicator")

    monkeypatch.setattr("krellbot.backtest.engine.run_series", blocked)
    body = sample(False)
    raw = transfer.export(body)
    assert transfer.inspect(raw)["status"] == "draft"
    for bad in (
        raw + b"{}",
        raw.replace(b'"format":', b'"format":"x","format":'),
        raw.replace(b'"example":', b'"credentials":"private","example":'),
        raw.replace(b'"example":', b'"script":"private","example":'),
        raw.replace(b'"status":', b'"path":"private","status":'),
        raw.replace(b'"reason":', b'"notes":"private","reason":'),
        raw.replace(b'"waiting"', b'"filled"'),
    ):
        with pytest.raises(ValueError) as caught:
            transfer.inspect(bad)
        assert "private" not in str(caught.value)


def test_no_secrets_smuggled_by_a_valid_but_unrecognized_status_code(tmp_path):
    body = spot(tmp_path, data())
    body["sequence"][0]["reason"] = "private_secret"
    with pytest.raises(ValueError):
        transfer.export(seal(body))


def test_detached_preview_rejects_resealed_non_integer_or_out_of_order_evidence(tmp_path):
    raw = transfer.export(spot(tmp_path, data()))
    for bad in (1.0, 7200000):
        doc = json.loads(raw)
        draft = doc["draft"]
        draft["sequence"][1]["at_ms"] = bad
        draft["sequence_sha256"] = manifest.digest(draft["sequence"])
        del doc["transfer_sha256"]
        doc["transfer_sha256"] = manifest.digest(doc)
        with pytest.raises(ValueError):
            transfer.inspect(json.dumps(doc).encode())

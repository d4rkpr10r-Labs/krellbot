"""A draft carries an experiment without its private inputs. Only the shipped synthetic rehearsal travels whole.

All candles and books are synthetic test data, not market data.
"""

import json
import socket
import sys
import tracemalloc
from decimal import ROUND_FLOOR, Context, Inexact, Rounded, localcontext
from importlib import resources
from types import SimpleNamespace

import pytest

from krellbot.application import experiment_transfer as transfer
from krellbot.application import rehearsal
from krellbot.application.experiment_verifier import record, verify
from krellbot.pack.model import Candle
from krellbot.research import experiment_manifest as manifest
from tests.test_experiment_manifest import options, sample
from tests.test_experiment_verifier import (
    HOUR,
    candles,
    event_cases,
    halting_pack,
    lock,
    nothing_runs,
    recorded,
    spot,
)
from tests.test_prediction_exact_replay import exact, tape
from tests.test_research_trace_fills import _pack

FIXED = {
    "Invalid experiment draft bytes.",
    "Invalid experiment draft.",
    "Invalid experiment draft window.",
    "Experiment draft hash mismatch.",
    "Unrecognized embedded example.",
}


def reseal(doc):
    """The transfer digest recomputed and nothing checked, as a sender who edits a draft would.

    The draft's own sequence digest stays as it was, so a test that edits a step meets that check too.
    """
    doc.pop("transfer_sha256", None)
    doc["transfer_sha256"] = manifest.digest(doc)
    return json.dumps(doc).encode()


def parsed(*_args, **_kwargs):
    pytest.fail("parsed before it was bounded")


def refused(raw):
    with pytest.raises(ValueError) as caught:
        transfer.inspect(raw)
    assert str(caught.value) in FIXED
    return str(caught.value)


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


def test_the_embedded_example_is_mains_shipped_rehearsal_at_its_pinned_digests():
    pack, data = transfer.sample()
    assert pack == rehearsal.load_sample_pack()
    assert [Candle.from_dict(row) for row in data["candles"]] == rehearsal.load_sample_candles()
    assert (pack["id"], data["venue"], data["pair"]) == (
        rehearsal.SAMPLE_PACK_ID,
        rehearsal.SAMPLE_VENUE,
        rehearsal.SAMPLE_PAIR,
    )
    assert (
        (manifest.digest(pack), manifest.digest(data))
        == transfer.SAMPLE_SHA256
        == (
            "1e3ffc957c892a4ce1d39c924cb9ca6857b2ccb1327e71601f75b0047e353710",
            "87dfe8c786fa09e7f76e263081bbd29a2a06e8ba04004af96f34d38ea49f3fee",
        )
    )


def test_changed_rehearsal_resources_are_refused_and_line_endings_are_not_a_change(tmp_path, monkeypatch):
    body = record(tmp_path / "source", *transfer.sample(), starting_cash="10000", costs=options(False))
    shipped = resources.files("krellbot.application.rehearsal_resources")
    folder = tmp_path / "resources"
    folder.mkdir()
    for name in ("rehearsal_pack.json", "candles.json"):
        (folder / name).write_bytes(shipped.joinpath(name).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    monkeypatch.setattr(transfer, "resources", SimpleNamespace(files=lambda _package: folder))
    assert transfer.inspect(transfer.export(body))["embedded"] is True
    changed = json.loads((folder / "candles.json").read_bytes())
    changed["candles"][-1]["volume"] = "1201"
    (folder / "candles.json").write_text(json.dumps(changed), encoding="utf-8")
    for call in (transfer.sample, lambda: transfer.export(body)):
        with pytest.raises(ValueError, match="^Unrecognized sample resources[.]$"):
            call()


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
    source = tape() if event else candles()
    planted = "Bearer PrivateSecret /Users/private/cache.csv zzsecret_code_token"
    if event:
        pack["forecast"]["source"] = planted
        body = record(tmp_path, pack, source)
        names = (pack["market"]["market_id"],)
    else:
        pack.update(author="PrivateSecret", origin=planted, label="personal notes", id="zzsecret-code-token")
        body = record(tmp_path, pack, source, starting_cash="10000", costs=options(False))
        names = ("kraken", "SUIUSD", pack["id"])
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
        "zzsecret",
        *names,
    ):
        assert value not in raw.decode() and value not in str(overview)
    for invalid in ({}, {"pack": pack}, {"data": source}, {"pack": {}, "data": source}, {"pack": pack, "data": {}}):
        with pytest.raises(ValueError):
            transfer.attach(raw, **invalid)
    restored, attached = transfer.attach(raw, pack=pack, data=source)
    assert restored == body and attached == source
    assert verify(tmp_path / "other", restored, attached)["status"] == "verified"


@pytest.mark.parametrize("kind", ["halt", "unfunded"])
def test_spot_runs_with_a_protection_halt_or_an_unfunded_buy_travel_and_reattach(tmp_path, kind):
    if kind == "halt":
        pack, (body, data) = halting_pack(), recorded(tmp_path / "source", "spot")
    else:
        pack, data = _pack(), candles()
        body = record(tmp_path / "source", pack, data, starting_cash="0.000001", costs=options(False))
    assert {"locked" if kind == "halt" else "unfunded"} <= {row["status"] for row in body["sequence"]}
    restored, attached = transfer.attach(transfer.export(body), pack=pack, data=data)
    assert (restored, attached) == (body, data)
    assert verify(tmp_path / "fresh", restored, attached)["status"] == "verified"


@pytest.mark.parametrize("case", ["settlement", "levels", "queue", "fees_refused", "book_refused"])
def test_every_recorded_event_case_travels_and_reattaches(tmp_path, case):
    strategy, data, execution = event_cases()[case]
    body = record(tmp_path / "source", strategy["pack"], data, execution=execution)
    restored, attached = transfer.attach(transfer.export(body), pack=strategy["pack"], data=data)
    assert (restored, attached) == (body, data)
    assert verify(tmp_path / "fresh", restored, attached)["status"] == "verified"


def test_resealed_fake_embedded_pack_or_data_refused_without_executing(tmp_path):
    pack, source = transfer.sample()
    raw = transfer.export(record(tmp_path, pack, source, starting_cash="10000", costs=options(False)))
    marker = tmp_path / "pwn"
    payload = f"__import__('pathlib').Path({str(marker)!r}).touch()"
    for key in ("pack", "data"):
        doc = json.loads(raw)
        doc["example"][key]["script"] = payload
        assert refused(reseal(doc)) == "Unrecognized embedded example."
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
    for field in ("credentials", "path", "notes"):
        doc = json.loads(raw)
        doc["draft"]["sequence"][0][field] = "private"
        assert refused(reseal(doc)) == "Invalid experiment draft."
        doc = json.loads(raw)
        doc["draft"]["input"][field] = "private"
        assert refused(reseal(doc)) == "Invalid experiment draft."


def test_detached_preview_rejects_resealed_non_integer_or_out_of_order_evidence(tmp_path):
    raw = transfer.export(spot(tmp_path, candles()))
    for bad, message in ((1.0, "Invalid experiment draft."), (7200000, "Invalid experiment draft window.")):
        doc = json.loads(raw)
        doc["draft"]["sequence"][1]["at_ms"] = bad
        assert refused(reseal(doc)) == message


def deep(levels):
    value = {}
    for _ in range(levels):
        value = {"x": value}
    return value


@pytest.mark.parametrize("which", ["pack", "data"])
@pytest.mark.parametrize("bad", ["set", "nan", "deep"])
def test_attachments_that_are_not_json_are_refused_with_fixed_words(tmp_path, which, bad):
    bad = deep(100_000) if bad == "deep" else {"x": {1} if bad == "set" else float("nan")}
    data = candles()
    raw = transfer.export(spot(tmp_path, data))
    attachments = {"pack": _pack(), "data": data, which: bad}
    with pytest.raises(ValueError, match="^Choose the original pack and input data[.]$"):
        transfer.attach(raw, **attachments)


def test_reattachment_needs_both_exact_digests_then_the_full_manifest_checks(tmp_path):
    data = candles()
    body = spot(tmp_path, data)
    raw = transfer.export(body)
    other = _pack()
    other["label"] = "another revision"
    moved = candles()
    moved["candles"][2]["close"] = "101"
    for pack, source in ((other, data), (_pack(), moved), (data, _pack())):
        with pytest.raises(ValueError, match="^The original pack or data hash does not match[.]$"):
            transfer.attach(raw, pack=pack, data=source)
    # Both digests match, but the draft's costs no longer seal the original experiment.
    doc = json.loads(raw)
    doc["draft"]["costs"]["fee_bps"] = 41
    forged = reseal(doc)
    assert transfer.inspect(forged)["status"] == "draft"
    with pytest.raises(ValueError, match="^Invalid experiment document[.]$"):
        transfer.attach(forged, pack=_pack(), data=data)
    assert transfer.attach(raw, pack=_pack(), data=data) == (body, data)


def test_a_reattached_run_still_meets_the_receiving_homes_holdout_lock(tmp_path, monkeypatch):
    data = candles()
    raw = transfer.export(spot(tmp_path / "producer", data))
    receiver = tmp_path / "receiver"
    lock(receiver, 1, 100 * HOUR)
    body, attached = transfer.attach(raw, pack=_pack(), data=data)
    nothing_runs(monkeypatch)
    result = verify(receiver, body, attached)
    assert (result["status"], result["reason"]) == ("refused", "holdout_overlap")
    assert result["index"] is result["expected"] is result["actual"] is None


def test_inspecting_and_reattaching_write_nothing_run_nothing_and_stay_offline(tmp_path, monkeypatch):
    rehearsal_pack, rehearsal_data = transfer.sample()
    drafts = [
        (transfer.export(spot(tmp_path / "producer", candles())), {"pack": _pack(), "data": candles()}),
        (
            transfer.export(record(tmp_path / "producer", exact()["pack"], tape())),
            {"pack": exact()["pack"], "data": tape()},
        ),
        (
            transfer.export(
                record(
                    tmp_path / "producer", rehearsal_pack, rehearsal_data, starting_cash="10000", costs=options(False)
                )
            ),
            {},
        ),
    ]
    env_home = tmp_path / "env-home"
    env_home.mkdir()
    monkeypatch.setenv("KRELLBOT_HOME", str(env_home))

    def offline(*_args, **_kwargs):
        raise AssertionError("network used")

    monkeypatch.setattr(socket.socket, "connect", offline)
    monkeypatch.setattr(socket, "create_connection", offline)
    monkeypatch.setattr("urllib.request.build_opener", offline)
    nothing_runs(monkeypatch)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    for raw, attachments in drafts:
        assert transfer.inspect(raw)["status"] == "draft"
        transfer.attach(raw, **attachments)
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    assert not (tmp_path / "producer").exists() and list(env_home.iterdir()) == []


@pytest.mark.parametrize("kind", ["spot", "event"])
def test_drafts_ignore_the_callers_decimal_settings_and_line_endings(tmp_path, kind):
    body, data = recorded(tmp_path / "source", kind)
    pack = body["pack"]
    raw = transfer.export(body)
    overview = transfer.inspect(raw)
    with localcontext(Context(prec=3, rounding=ROUND_FLOOR, traps=[Inexact, Rounded])):
        assert transfer.export(body) == raw
        assert transfer.inspect(raw) == overview
        assert transfer.attach(raw, pack=pack, data=data) == (body, data)
    crlf = json.dumps(json.loads(raw), indent=1).replace("\n", "\r\n").encode()
    assert transfer.inspect(crlf) == overview
    assert transfer.attach(crlf, pack=pack, data=data) == (body, data)


def test_hostile_bytes_are_bounded_before_parsing(tmp_path, monkeypatch):
    raw = transfer.export(spot(tmp_path, candles()))
    deep_data = b'},"data":' + b"[" * 9 + b"1" + b"]" * 9 + b"}"
    hostile = (
        raw.decode(),
        raw + b" " * manifest.MAX_BYTES,
        # Only the count stops this one: it nests two deep.
        b"[" + b"[]," * manifest._MAX_CONTAINERS + b"[]]",
        raw.replace(b'"example":null', b'"example":' + b"[" * 100_000 + b"]" * 100_000),
        # One level past the limit.
        raw.replace(b'"example":null', b'"example":' + b"[" * 6 + b"]" * 6),
        # Closing brackets behind an escaped quote are still inside the string.
        raw.replace(b'"example":null', b'"example":{"pack":{"x":"\\"]]]]]]]]]]"' + deep_data),
        # So are closing brackets in a string that crosses the count's chunks.
        raw.replace(b'"example":null', b'"example":{"pack":{"x":"' + b"]" * 2 * transfer._CHUNK + b'"' + deep_data),
    )
    monkeypatch.setattr(transfer, "json", SimpleNamespace(loads=parsed))
    for bad in hostile:
        assert refused(bad) == "Invalid experiment draft bytes."
    monkeypatch.undo()
    # At the limit, and brackets inside strings, are not too deep.
    for fine in (
        b"[" * 5 + b"]" * 5,
        b'{"pack":{"x":"[[[[[[[[\\"[[[["},"data":{}}',
        b'{"pack":{"x":"' + b"[" * 2 * transfer._CHUNK + b'"},"data":{}}',
    ):
        assert refused(raw.replace(b'"example":null', b'"example":' + fine)) == "Experiment draft hash mismatch."


def test_the_nesting_count_holds_one_chunk_not_a_piece_per_string(monkeypatch):
    # Strings with escaped quotes, then nesting one level past the limit at the very end.
    raw = b'{"a":[' + b'"\\"x",' * (1 << 18) + b'1],"b":' + b"[" * 6 + b"]" * 6 + b"}"
    monkeypatch.setattr(transfer, "json", SimpleNamespace(loads=parsed))
    tracing = tracemalloc.is_tracing()
    if not tracing:
        tracemalloc.start()
    tracemalloc.reset_peak()
    base = tracemalloc.get_traced_memory()[0]
    try:
        assert refused(raw) == "Invalid experiment draft bytes."
        peak = tracemalloc.get_traced_memory()[1] - base
    finally:
        if not tracing:
            tracemalloc.stop()
    # Two copies without escapes and one chunk's pieces fit. A piece per string takes about 30 times the input.
    assert peak < 2 * len(raw) + (4 << 20)


def test_each_draft_rule_refuses_what_only_it_can_see(tmp_path):
    raw = transfer.export(spot(tmp_path / "spot", candles()))
    pack, data = transfer.sample()
    embedded = transfer.export(record(tmp_path / "rehearsal", pack, data, starting_cash="10000", costs=options(False)))

    def edited(source, change):
        doc = json.loads(source)
        change(doc)
        return reseal(doc)

    cases = {
        "format": (raw, lambda doc: doc.update(format="krellbot.experiment-transfer.v2"), "Invalid experiment draft."),
        "extra field": (raw, lambda doc: doc.update(note="x"), "Invalid experiment draft."),
        "step count": (raw, lambda doc: doc["draft"]["input"].update(count=7), "Invalid experiment draft."),
        "first time": (raw, lambda doc: doc["draft"]["input"].update(first_ms=1), "Invalid experiment draft window."),
        "last time": (
            raw,
            lambda doc: doc["draft"]["input"].update(last_ms=doc["draft"]["input"]["last_ms"] + HOUR),
            "Invalid experiment draft window.",
        ),
        "step digest": (
            raw,
            lambda doc: doc["draft"]["sequence"][0].update(cash="9999"),
            "Experiment draft hash mismatch.",
        ),
        "example field": (embedded, lambda doc: doc["example"].update(note="x"), "Unrecognized embedded example."),
        "example list": (embedded, lambda doc: doc.update(example=["pack", "data"]), "Unrecognized embedded example."),
        "example on another draft": (
            raw,
            lambda doc: doc.update(example={"pack": pack, "data": data}),
            "Unrecognized embedded example.",
        ),
    }
    assert transfer.inspect(raw)["count"] == 6
    for name, (source, change, message) in cases.items():
        assert refused(edited(source, change)) == message, name
    for extra in ({"pack": pack}, {"data": data}, {"pack": pack, "data": data}):
        with pytest.raises(ValueError, match="^Use the embedded example without extra attachments[.]$"):
            transfer.attach(embedded, **extra)


def test_integers_stop_at_fifteen_digits(tmp_path):
    pack, data = transfer.sample()
    raw = transfer.export(record(tmp_path, pack, data, starting_cash="10000", costs=options(False)))
    first = b'"ts_ms":1735689600000,'
    assert raw.count(first) == 1
    assert refused(raw.replace(first, b'"ts_ms":173568960000000,')) == "Experiment draft hash mismatch."
    assert refused(raw.replace(first, b'"ts_ms":1735689600000000,')) == "Invalid experiment draft."


@pytest.mark.parametrize("unlimited", [False, True])
def test_hostile_values_are_refused_with_fixed_words_on_any_interpreter(tmp_path, unlimited):
    raw = transfer.export(spot(tmp_path, candles()))
    text = raw.decode()
    count = '"count":' + text.split('"count":', 1)[1].split(",", 1)[0]
    hostile = {
        "giant integer": text.replace(count, '"count":' + "9" * 50_000).encode(),
        "long time": raw.replace(b'"at_ms":0,', b'"at_ms":1000000000000000,'),
        "nan": text.replace(count, '"count":NaN').encode(),
        "infinity": text.replace(count, '"count":-Infinity').encode(),
        "huge float": text.replace(count, '"count":1e999').encode(),
        "fraction": text.replace(count, count + ".0").encode(),
        "surrogate bytes": raw.replace(b'"status":"observed"', b'"status":"\xed\xa0\x80"', 1),
        "utf-16": text.encode("utf-16"),
        "byte order mark": b"\xef\xbb\xbf" + raw,
        "duplicate key": raw.replace(b'"draft":', b'"draft":null,"draft":'),
        "trailing data": raw + b"{}",
    }
    doc = json.loads(raw)
    doc["draft"]["sequence"][0]["status"] = "\ud800"
    hostile["lone surrogate"] = reseal(doc)
    previous = None
    if unlimited:
        if not hasattr(sys, "set_int_max_str_digits"):
            pytest.skip("This interpreter has no integer digit limit to lift.")
        # Python's own integer digit limit is a setting. The draft's is not.
        previous = sys.get_int_max_str_digits()
        sys.set_int_max_str_digits(0)
    try:
        for name, bad in hostile.items():
            assert bad != raw, name
            assert refused(bad) == "Invalid experiment draft.", name
    finally:
        if previous is not None:
            sys.set_int_max_str_digits(previous)

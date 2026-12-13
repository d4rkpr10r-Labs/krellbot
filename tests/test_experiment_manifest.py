"""A portable manifest commits to the full declarative pack and the ordered evidence."""

import hashlib
import json
from pathlib import Path

import pytest

from krellbot.research import experiment_manifest as manifest
from tests.test_prediction_exact_replay import exact
from tests.test_research_trace_fills import _pack


def options(event):
    if event:
        return {"fill_model": "prediction-paper-ioc-v1", "fee_model": "kalshi-fees-2026-11-30", "execution": None}
    return {
        "fill_model": "next_open",
        "fee_model": "spot-taker-bps-v1",
        "fee_bps": 40,
        "slippage_bps": 5,
        "slippage_mult": "1",
    }


def row(at):
    return {
        "at_ms": at,
        "status": "waiting",
        "reason": "awaiting_post_intent_book",
        "intent": None,
        "limit": None,
        "requested": None,
        "stop": None,
        "fills": [],
        "quantity": "0",
        "cash": "4.2",
        "fees": "0",
        "payout": "0",
    }


def sample(event=True):
    pack = exact()["pack"] if event else _pack()
    return manifest.build(
        pack=pack,
        provider=pack["market"]["provider"] if event else "kraken",
        market_id=pack["market"]["market_id"] if event else "SUIUSD",
        input_sha256="a" * 64,
        starting_cash="4.2",
        costs=options(event),
        sequence=[row(1000), row(2000)],
        ledger_sha256="b" * 64,
    )


@pytest.mark.parametrize("event", [False, True])
def test_schema_lock_pack_bytes_and_ordered_hashes_are_deterministic(event):
    document = sample(event)
    encoded = manifest.encode(document)
    assert manifest.decode(encoded) == document
    assert encoded == manifest.encode(sample(event))
    assert document["format"] == "krellbot.experiment.v1"
    assert (
        document["engine"]["uv_lock_sha256"]
        == hashlib.sha256((Path(__file__).parents[1] / "uv.lock").read_bytes()).hexdigest()
    )
    assert document["sequence_sha256"] == manifest.digest(document["sequence"])
    assert document["input"]["count"] == 2 and document["input"]["first_ms"] == 1000
    assert document["pack_sha256"] == manifest.digest(document["pack"])
    if event:
        assert document["pack"] == exact()["pack"] and document["pack_sha256"] == exact()["pack_revision"]
    else:
        assert document["pack"] == _pack()
    assert not any(k in document for k in ("recording", "bars", "account", "path"))
    document["sequence"][0]["status"] = "refused"
    with pytest.raises(ValueError, match="sequence"):
        manifest.encode(document)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("engine", {"version": "future"}),
        ("input", {"path": "private"}),
        ("pack", {"id": "abc", "public_label": "legacy"}),
        ("manifest_sha256", "0" * 64),
        ("initial_state", {"cash": "1"}),
        ("costs", {"plugin": "private"}),
        ("sequence", []),
        ("sequence_sha256", "b" * 64),
        ("ledger_sha256", "oops"),
        ("unexpected", "private"),
    ],
)
def test_missing_tampered_and_extended_manifest_fields_refuse_without_echo(field, value):
    body = sample()
    body[field] = value
    with pytest.raises(ValueError) as caught:
        manifest.decode(json.dumps(body).encode())
    assert "private" not in str(caught.value)


@pytest.mark.parametrize(
    "invalid",
    [
        "boolean_ts",
        "float_ts",
        "unknown_model",
        "wrong_unit",
        "wrong_market",
        "negative_cash",
        "missing_decision",
        "unsafe_pack",
        "overlap",
        "reordered",
        "bad_version",
        "unbound_queue",
    ],
)
def test_resealing_does_not_bypass_semantic_checks(invalid):
    body = sample()
    if invalid == "boolean_ts":
        body["sequence"][0]["at_ms"] = True
    elif invalid == "float_ts":
        body["sequence"][0]["at_ms"] = 1000.0
    elif invalid == "unknown_model":
        body["costs"]["fill_model"] = "execute_python"
    elif invalid == "wrong_unit":
        body["costs"]["fee_model"] = "polymarket-usdc-taker-v1"
    elif invalid == "wrong_market":
        body["input"]["market_id"] = "ELSE"
    elif invalid == "negative_cash":
        body["sequence"][0]["cash"] = "-1"
    elif invalid == "missing_decision":
        del body["sequence"][0]["reason"]
    elif invalid == "unsafe_pack":
        body["pack"]["hook"] = "print('secret')"
    elif invalid == "overlap":
        body["holdout"] = {"from_ms": 1500, "to_ms": 3000, "lock_sha256": "e" * 64}
    elif invalid == "reordered":
        body["sequence"].reverse()
    elif invalid == "bad_version":
        body["pack"]["schema_version"] = 2.0
    else:
        body["costs"]["execution"] = {"latency_ms": 10, "queue_ahead": "9"}
    body["pack_sha256"] = manifest.digest(body["pack"])
    body["sequence_sha256"] = manifest.digest(body["sequence"])
    del body["manifest_sha256"]
    body["manifest_sha256"] = manifest.digest(body)
    with pytest.raises(ValueError):
        manifest.decode(json.dumps(body).encode())


def test_reject_ambiguous_or_unbounded_documents():
    raw = manifest.encode(sample())
    for invalid in (raw.replace(b'"cash":', b'"cash":"2","cash":'), raw + b"{}", b"null", b"\xff"):
        with pytest.raises(ValueError):
            manifest.decode(invalid)


def test_portable_schema_validates_without_python_regex_extensions():
    from jsonschema import Draft202012Validator

    Draft202012Validator.check_schema(manifest.SCHEMA)
    assert r"\Z" not in json.dumps(manifest.SCHEMA)
    body = sample()
    body["sequence"][0]["status"] += "\n"
    assert not Draft202012Validator(manifest.SCHEMA).is_valid(body)


@pytest.mark.parametrize(("event", "side"), [(True, "sell"), (False, "buy_yes")])
def test_fill_side_belongs_to_market_class(event, side):
    body = sample(event)
    body["sequence"][1]["fills"] = [{"side": side, "quantity": "1", "price": "0.5", "fee": "0", "is_stop": False}]
    body["sequence_sha256"] = manifest.digest(body["sequence"])
    del body["manifest_sha256"]
    body["manifest_sha256"] = manifest.digest(body)
    with pytest.raises(ValueError):
        manifest.decode(json.dumps(body).encode())

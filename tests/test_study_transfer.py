"""A detached BTC study draft reproduces every ordered decision at another home, or names the first that differs."""

import json
from copy import deepcopy
from decimal import ROUND_UP, Inexact, Rounded, localcontext

import pytest
from jsonschema import validators

from krellbot.application import study_transfer as transfer
from krellbot.application.experiment_verifier import ExperimentRefused
from krellbot.application.forecast_scores import SEED
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockKey, holdout_locks_path, record_holdout_lock
from tests.test_btc_events import DECISION, NOW
from tests.test_cross_market_study import case, pending, stream
from tests.test_forecast_split import locked_registry
from tests.test_prediction_run_recovery import fixture as recovery_fixture

fixture = recovery_fixture

PACK_ID = "operator-private-pack"
# Text that only the original cases hold.
PRIVATE = (PACK_ID, "Private source note", "/home/operator/private index", "KXBTC", "station", "public data", "UTC")


def inputs():
    """A spot fill, a missing spot input, and a contract with no final yet."""
    one = case()
    one["pack"]["id"] = PACK_ID
    one["pack"]["forecast"]["source"] = "Private source note"
    one["mapping"]["reference"] = "/home/operator/private index"
    two = case("no", spot=stream(), market="KXBTC-SECOND")
    three = case(recording=pending()["recording"], market="KXBTC-OPEN")
    return [one, two, three]


@pytest.fixture(scope="module")
def raw(tmp_path_factory):
    return transfer.export(tmp_path_factory.mktemp("source"), inputs())


def reseal(draft):
    draft = {key: value for key, value in draft.items() if key != "transfer_sha256"}
    return manifest.canonical({**draft, "transfer_sha256": manifest.digest(draft)})


def statuses(row, mode):
    return [step["status"] for step in row["executions"][mode]["sequence"]]


def named(result):
    return tuple(result[key] for key in ("status", "group", "index", "alternative", "step"))


def nothing_runs(monkeypatch):
    monkeypatch.setattr(transfer, "study", lambda *_: pytest.fail("a study ran"))


def test_a_draft_holds_no_input_and_reverifies_every_fill_and_skip_in_a_fresh_home(tmp_path, raw):
    for text in PRIVATE:
        assert text.encode() not in raw
    base = str(tmp_path.parent)
    assert base.encode() not in raw and json.dumps(base)[1:-1].encode() not in raw
    draft = json.loads(raw)
    assert set(draft) == {
        "format",
        "engine",
        "decisions",
        "effects",
        "coverage",
        "common",
        "study_sha256",
        "transfer_sha256",
    }
    assert "python" not in draft["engine"]
    for row in draft["decisions"]:
        assert set(row) == {*transfer._KEPT, "decision_sha256"}
    one, two, three = draft["decisions"]
    assert [row["input_sha256"] for row in draft["decisions"]] == [manifest.digest(item) for item in inputs()]
    assert (one["effect"], two["effect"], two["reason"], three["effect"]) == (
        "helped",
        "skipped",
        "no_available_close",
        "unknown",
    )
    assert statuses(one, "spot") == ["waiting", "filled", "settled"]
    assert statuses(one, "market") == ["no_trade", "no_trade", "refused"]
    fill = {"side": "buy_yes", "quantity": "2", "price": "0.5", "fee": "0.035", "is_stop": False}
    assert one["executions"]["spot"]["sequence"][1]["fills"] == [fill]
    skipped = two["executions"]["spot"]
    assert (skipped["status"], skipped["reason"], skipped["sequence"]) == ("skipped", "no_available_close", [])
    assert len(three["executions"]["removed"]["sequence"]) == 2
    assert draft["common"]["n"] == 1 and draft["effects"] == {"helped": 1, "skipped": 1, "unknown": 1}
    assert transfer.inspect(raw) == {
        "status": "draft",
        "count": 3,
        "study_sha256": draft["study_sha256"],
        "inputs": [row["input_sha256"] for row in draft["decisions"]],
        "blocked": [],
    }
    home = tmp_path / "fresh"
    result = transfer.verify(home, raw, inputs())
    assert result == {
        "status": "verified",
        "group": None,
        "index": None,
        "alternative": None,
        "step": None,
        "expected": None,
        "actual": None,
        "decisions": 3,
        "fills": 2,
        "not_run": 1,
        "study_sha256": draft["study_sha256"],
    }
    assert not (home / "ops.sqlite").exists() and not holdout_locks_path(home).exists()


def forge(draft, damage):
    rows = draft["decisions"]
    one, two, three = (row["executions"] for row in rows)
    if damage == "fill":
        one["spot"]["sequence"][1]["fills"][0]["fee"] = "0.004"
    elif damage == "skip":
        two["spot"]["reason"] = "stale_close"
    elif damage == "missing step":
        one["spot"]["sequence"].pop()
    elif damage == "extra step":
        three["spot"]["sequence"].append(dict(three["spot"]["sequence"][-1], at_ms=NOW + 5000))
    elif damage == "cash":
        one["removed"]["sequence"][2]["cash"] = "9"
    elif damage == "ledger":
        one["spot"]["ledger_sha256"] = "0" * 64
    elif damage == "costs":
        one["market"]["costs"]["fee_model"] = "unknown"
    elif damage == "forecast":
        rows[0]["probabilities"]["spot"] = "0.6"
    elif damage == "clock":
        rows[1]["decision_ms"] += 1
    elif damage == "outcome":
        rows[1]["target_yes"] = "1"
    elif damage == "effect":
        rows[0]["effect"] = "failed"
    else:
        rows[0]["decision_sha256"] = "0" * 64
    return reseal(draft)


@pytest.mark.parametrize(
    ("damage", "group", "index", "alternative", "step"),
    [
        ("fill", "fill", 0, "spot", 1),
        ("skip", "run", 1, "spot", None),
        ("missing step", "count", 0, "spot", 2),
        ("extra step", "count", 2, "spot", 2),
        ("cash", "cash", 0, "removed", 2),
        ("ledger", "ledger", 0, "spot", None),
        ("costs", "replay", 0, "market", None),
        ("forecast", "forecast", 0, "spot", None),
        ("clock", "clock", 1, None, None),
        ("outcome", "outcome", 1, None, None),
        ("effect", "effect", 0, None, None),
        ("claimed digest", "evidence", 0, None, None),
    ],
)
def test_a_resealed_fabrication_names_its_case_alternative_and_step_and_a_rerun_shows_both(
    tmp_path, raw, damage, group, index, alternative, step
):
    genuine = json.loads(raw)
    forged = forge(json.loads(raw), damage)
    transfer.inspect(forged)
    result = transfer.verify(tmp_path, forged, inputs())
    assert named(result) == ("mismatch", group, index, alternative, step)
    assert result["expected"] != result["actual"]
    check = transfer.rerun(tmp_path, forged, inputs(), index)
    assert named(check) == named(result)
    assert check["draft"] == json.loads(forged)["decisions"][index]
    assert check["local"] == genuine["decisions"][index]
    assert not any(text in json.dumps(check) for text in PRIVATE)


def test_the_first_difference_is_found_in_case_then_alternative_then_step_order(tmp_path, raw):
    draft = json.loads(raw)
    draft["decisions"][1]["probabilities"]["market"] = "0.4"
    draft["decisions"][0]["executions"]["removed"]["sequence"][2]["payout"] = "1"
    draft["decisions"][0]["executions"]["spot"]["sequence"][2]["payout"] = "1"
    result = transfer.verify(tmp_path, reseal(draft), inputs())
    assert named(result) == ("mismatch", "settlement", 0, "spot", 2)


@pytest.mark.parametrize(
    ("group", "change"),
    [
        ("effects", lambda d: d["effects"].update(helped=2)),
        ("coverage", lambda d: d["coverage"]["spot"].update(ran=3)),
        ("common", lambda d: d["common"]["scores"]["spot"].update(brier="0.01")),
        ("study", lambda d: d.update(study_sha256="0" * 64)),
    ],
)
def test_fabricated_aggregates_never_verify_and_a_one_case_rerun_says_it_cannot_check_them(
    tmp_path, raw, group, change
):
    draft = json.loads(raw)
    change(draft)
    forged = reseal(draft)
    result = transfer.verify(tmp_path, forged, inputs())
    assert (result["status"], result["group"], result["index"]) == ("mismatch", group, None)
    check = transfer.rerun(tmp_path, forged, inputs(), 0)
    assert check["status"] == "decision_reproduced" and group in check["unchecked"]
    assert check["unchecked"] == ["other_decisions", "effects", "coverage", "common", "study"]


def test_a_one_case_rerun_studies_that_case_alone_and_gives_the_decision_the_whole_study_gives(
    tmp_path, raw, monkeypatch
):
    real, calls = transfer.study, []
    monkeypatch.setattr(transfer, "study", lambda home, cases: calls.append(cases) or real(home, cases))
    rows = json.loads(raw)["decisions"]
    for index, item in enumerate(inputs()):
        calls.clear()
        check = transfer.rerun(tmp_path, raw, inputs(), index)
        assert (check["status"], check["index"], check["group"]) == ("decision_reproduced", index, None)
        assert check["local"] == check["draft"] == rows[index]
        assert calls == [[item]]
    calls.clear()
    for bad in (-1, 3, True, 1.0, None, "0"):
        with pytest.raises(ValueError):
            transfer.rerun(tmp_path, raw, inputs(), bad)
    assert transfer.inspect(raw)["count"] == 3 and not calls


def test_the_engine_and_every_input_are_checked_before_anything_runs(tmp_path, raw, monkeypatch):
    nothing_runs(monkeypatch)
    cases = inputs()
    for result in (transfer.verify(tmp_path, raw, cases[::-1]), transfer.rerun(tmp_path, raw, cases[::-1], 2)):
        assert (result["status"], result["group"], result["index"]) == ("mismatch", "input", 0)
        assert result["expected"] == manifest.digest(cases[0]) and result["actual"] == manifest.digest(cases[2])
    result = transfer.verify(tmp_path, raw, cases[:2])
    assert (result["group"], result["expected"], result["actual"]) == ("cases", 3, 2)
    changed = deepcopy(cases)
    changed[1]["decision_ms"] += 1
    assert transfer.verify(tmp_path, raw, changed)["index"] == 1
    for field in ("version", "uv_lock_sha256"):
        draft = json.loads(raw)
        draft["engine"][field] = "9.9.9" if field == "version" else "0" * 64
        result = transfer.verify(tmp_path, reseal(draft), cases)
        assert (result["group"], result["expected"]) == ("engine", draft["engine"])
    for bad in (None, tuple(cases), {"cases": cases}, [*cases[:2], {"set": {1}}], [*cases[:2], float("nan")]):
        with pytest.raises(ValueError) as caught:
            transfer.verify(tmp_path, raw, bad)
        assert type(caught.value) is ValueError


def test_the_python_version_is_not_part_of_the_engine_a_draft_names(tmp_path, raw, monkeypatch):
    engine = manifest.engine_identity()
    monkeypatch.setattr(manifest, "engine_identity", lambda: {**engine, "python": "3.10"})
    assert transfer.verify(tmp_path, raw, inputs())["status"] == "verified"
    draft = json.loads(raw)
    draft["engine"]["python"] = "3.13"
    with pytest.raises(ValueError):
        transfer.inspect(reseal(draft))


def edit(raw, old, new):
    assert raw.count(old) >= 1
    return raw.replace(old, new, 1)


def resealed(raw, change):
    draft = json.loads(raw)
    change(draft)
    return reseal(draft)


def spot_run(draft, row=0):
    return draft["decisions"][row]["executions"]["spot"]


HOSTILE = {
    "not bytes": lambda raw: raw.decode(),
    "bytearray": bytearray,
    "truncated": lambda raw: raw[:-1],
    "trailing data": lambda raw: raw + b"{}",
    "repeated key": lambda raw: b'{"format":"krellbot.btc-study-transfer.v1",' + raw[1:],
    "NaN": lambda raw: edit(raw, b'"seed":4703', b'"seed":NaN'),
    "Infinity": lambda raw: edit(raw, b'"seed":4703', b'"seed":Infinity'),
    "minus Infinity": lambda raw: edit(raw, b'"seed":4703', b'"seed":-Infinity'),
    "overflowing number": lambda raw: edit(raw, b'"seed":4703', b'"seed":1e999'),
    "escaped lone surrogate": lambda raw: resealed(raw, lambda d: d["decisions"][0].update(reason="\ud800")),
    "lone surrogate key": lambda raw: resealed(raw, lambda d: d["effects"].update({"\udc00": 1})),
    "surrogate bytes": lambda raw: edit(raw, b'"helped"', b'"\xed\xa0\x80"'),
    "boolean time": lambda raw: resealed(raw, lambda d: d["decisions"][0].update(decision_ms=True)),
    "float time": lambda raw: resealed(raw, lambda d: d["decisions"][0].update(decision_ms=float(DECISION))),
    "numeric amount": lambda raw: resealed(raw, lambda d: spot_run(d)["sequence"][0].update(cash=4.2)),
    "padded amount": lambda raw: resealed(raw, lambda d: spot_run(d)["sequence"][0].update(cash="4.20")),
    "path field": lambda raw: resealed(raw, lambda d: spot_run(d, 1).update(path="/tmp/input")),
    "private field": lambda raw: resealed(raw, lambda d: d["decisions"][0].update(market_id="KXBTC-TEST")),
    "unknown effect": lambda raw: resealed(raw, lambda d: d["decisions"][0].update(effect="profitable")),
    "idle run with steps": lambda raw: resealed(raw, lambda d: spot_run(d, 1).update(sequence=spot_run(d)["sequence"])),
    "unordered steps": lambda raw: resealed(raw, lambda d: spot_run(d)["sequence"].reverse()),
    "repeated case": lambda raw: resealed(raw, lambda d: d["decisions"].__setitem__(1, d["decisions"][0])),
    "no decisions": lambda raw: resealed(raw, lambda d: d.update(decisions=[])),
    "blocked with no reason": lambda raw: resealed(raw, lambda d: d["decisions"][0].update(effect="blocked")),
    "broken seal": lambda raw: edit(raw, b'"helped"', b'"failed"'),
    "deep nesting": lambda raw: b'{"format":' + b"[" * 20_000 + b"]" * 20_000 + b"}",
    "too many containers": lambda raw: b"[" * (transfer._MAX_CONTAINERS + 1),
}


@pytest.mark.parametrize("name", HOSTILE)
def test_an_untrusted_draft_is_refused_with_a_plain_error_before_anything_runs(tmp_path, raw, monkeypatch, name):
    hostile = HOSTILE[name](raw)
    nothing_runs(monkeypatch)
    for read in (
        lambda: transfer.inspect(hostile),
        lambda: transfer.verify(tmp_path, hostile, inputs()),
        lambda: transfer.rerun(tmp_path, hostile, inputs(), 0),
    ):
        with pytest.raises(ValueError) as caught:
            read()
        error = caught.value
        assert type(error) is ValueError and error.__cause__ is None
        assert error.__context__ is None or error.__suppress_context__
        assert str(tmp_path) not in str(error)


def test_a_draft_over_the_byte_limit_is_refused_before_it_is_parsed(raw, monkeypatch):
    at_limit = raw + b"\n" * (transfer.MAX_BYTES - len(raw))
    assert transfer.inspect(at_limit) == transfer.inspect(raw)
    monkeypatch.setattr(transfer.json, "loads", lambda *_a, **_k: pytest.fail("parsed"))
    with pytest.raises(ValueError):
        transfer.inspect(at_limit + b"\n")


def many_keys(raw):
    draft = json.loads(raw)
    draft["coverage"]["market"]["no_forecast"] = {f"a{index}": 1 for index in range(transfer._MAX_SEPARATORS // 2)}
    return reseal(draft)


def many_items(raw):
    return edit(raw, b'"decisions":[', b'"decisions":[' + b"0," * transfer._MAX_SEPARATORS)


def many_containers(raw):
    return edit(raw, b'"decisions":[', b'"decisions":[' + b"[]," * (transfer._MAX_CONTAINERS - raw.count(b"[")))


@pytest.mark.parametrize("build", [many_keys, many_items, many_containers])
def test_a_draft_over_the_key_item_or_container_count_is_refused_before_it_is_parsed(raw, monkeypatch, build):
    hostile = build(raw)
    assert len(hostile) <= transfer.MAX_BYTES
    monkeypatch.setattr(transfer.json, "loads", lambda *_a, **_k: pytest.fail("parsed"))
    with pytest.raises(ValueError):
        transfer.inspect(hostile)


def test_a_count_map_over_its_limit_is_refused_before_any_of_its_keys_is_read(raw, monkeypatch):
    read = []
    checker = type(transfer._VALIDATOR)

    def watched(keyword):
        def check(validator, value, instance, schema):
            if isinstance(instance, dict) and len(instance) > schema.get("maxProperties", len(instance)):
                read.append(keyword)
            return checker.VALIDATORS[keyword](validator, value, instance, schema)

        return check

    spy = validators.extend(
        checker, {keyword: watched(keyword) for keyword in ("propertyNames", "additionalProperties")}
    )
    monkeypatch.setattr(transfer, "_VALIDATOR", spy(transfer.SCHEMA))
    draft = json.loads(raw)
    draft["coverage"]["spot"]["not_run"] = {f"a{index}": 1 for index in range(transfer.MAX_CASES + 1)}
    with pytest.raises(ValueError):
        transfer.inspect(reseal(draft))
    assert not read
    draft["coverage"]["spot"]["not_run"] = {f"a{index}": 1 for index in range(transfer.MAX_CASES)}
    transfer.inspect(reseal(draft))
    assert not read


def longest_draft():
    """A draft at every limit of the schema: each string at its longest, each list and map at its fullest."""
    code, amount, score, digest = "z" * 128, "9" * 36 + "." + "9" * 60, "-" + "9" * 127, "f" * 64
    last, modes = manifest._ms["maximum"], ("market", "spot", "removed")
    fill = {"side": "buy_yes", "quantity": amount, "price": amount, "fee": amount, "is_stop": False}
    steps = [
        {
            "at_ms": at_ms,
            **{key: code for key in ("status", "reason", "intent")},
            **{key: amount for key in ("limit", "requested", "stop", "cash", "quantity", "fees", "payout")},
            "fills": [fill] * manifest.MAX_EVENT_FILLS,
        }
        for at_ms in (last - 2, last - 1, last)
    ]
    run = {
        "status": "ran",
        "reason": None,
        "probability_yes": amount,
        "pack_sha256": digest,
        "input_sha256": digest,
        "costs": {
            "fill_model": "prediction-paper-queue-v1",
            "fee_model": "polymarket-usdc-taker-v1",
            "execution": {"queue_ahead": "9999999.99", "latency_ms": 60000},
        },
        "sequence": steps,
        "sequence_sha256": digest,
        "ledger_sha256": digest,
    }
    decisions = [
        {
            "decision_ms": last,
            "as_of_ms": last,
            "input_sha256": f"{index:064x}",
            "probabilities": {mode: "0." + "9" * 18 for mode in modes},
            "executions": {mode: run for mode in modes},
            "outcome": code,
            "target_yes": "1",
            "effect": "unchanged",
            "reason": code,
            "decision_sha256": digest,
        }
        for index in range(transfer.MAX_CASES)
    ]
    counts = {f"{code[:125]}{index:03d}": transfer.MAX_CASES for index in range(transfer.MAX_CASES)}
    total = transfer.MAX_CASES
    coverage = {"decisions": total, "forecasts": total, "resolved": total, "no_forecast": counts, "ran": total}
    means = {key: score for key in ("brier", "paired_brier", "midpoint_brier", "difference")}
    scores = {
        **{key: total for key in ("n", "paired", "unmatched", "clusters")},
        **means,
        "seed": SEED,
        "interval": [score, score],
        "deciles": [{"n": total, "forecast": score, "observed": score}] * 10,
        "spreads": [{"n": total, "brier": score, "midpoint_brier": score}] * 10,
    }
    effects = ("blocked", "failed", "helped", "skipped", "too_late", "unchanged", "unknown")
    return reseal(
        {
            "format": transfer.FORMAT,
            "engine": {"version": "9" * 124 + ".9.9", "uv_lock_sha256": digest},
            "decisions": decisions,
            "effects": {effect: total for effect in effects},
            "coverage": {mode: {**coverage, "not_run": counts} for mode in modes},
            "common": {"n": total, "scores": {mode: scores for mode in modes}},
            "study_sha256": digest,
        }
    )


def test_a_draft_at_every_schema_limit_is_read_within_the_byte_and_count_limits():
    longest = longest_draft()
    assert len(longest) <= transfer.MAX_BYTES
    # Built by hand, it reaches the limits the reader derives from the schema.
    assert longest.count(b"{") + longest.count(b"[") == transfer._MAX_CONTAINERS
    assert longest.count(b":") == transfer._MAX_KEYS
    assert longest.count(b":") + longest.count(b",") <= transfer._MAX_SEPARATORS
    assert transfer.inspect(longest)["count"] == transfer.MAX_CASES


def lock(home, pack_id):
    record_holdout_lock(
        home,
        HoldoutLockKey(pack_id, "kraken", "BTCUSD", "1h"),
        holdout_from_ms=NOW - 10,
        holdout_to_ms=NOW + 1000,
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )


def blocked(index, reason):
    return {
        "status": "blocked",
        "group": None,
        "index": index,
        "alternative": None,
        "step": None,
        "expected": None,
        "actual": None,
        "reason": reason,
    }


def test_a_receiving_holdout_lock_blocks_its_case_and_carries_no_result(tmp_path, raw):
    lock(tmp_path, PACK_ID)
    assert transfer.verify(tmp_path, raw, inputs()) == blocked(0, "holdout_overlap")
    assert transfer.rerun(tmp_path, raw, inputs(), 0) == blocked(0, "holdout_overlap")
    assert transfer.rerun(tmp_path, raw, inputs(), 1)["status"] == "decision_reproduced"


def test_a_decision_the_sender_blocked_is_shown_before_sharing_and_unverifiable_at_every_home(tmp_path, monkeypatch):
    lock(tmp_path, PACK_ID)
    sent = transfer.export(tmp_path, inputs())
    row = json.loads(sent)["decisions"][0]
    assert (row["effect"], row["reason"], row["outcome"]) == ("blocked", "holdout_overlap", None)
    assert {(run["status"], run["probability_yes"], len(run["sequence"])) for run in row["executions"].values()} == {
        ("blocked", None, 0)
    }
    assert transfer.inspect(sent)["blocked"] == [0]
    homes = (tmp_path, tmp_path / "unlocked")
    for home in homes:
        assert transfer.rerun(home, sent, inputs(), 1)["status"] == "decision_reproduced"
    nothing_runs(monkeypatch)
    claim = {**blocked(0, "holdout_overlap"), "status": "unverifiable"}
    for home in homes:
        assert transfer.verify(home, sent, inputs()) == claim
        assert transfer.rerun(home, sent, inputs(), 0) == claim
        assert named(transfer.verify(home, sent, inputs()[::-1])) == ("mismatch", "input", 0, None, None)


def test_a_forecast_the_receiving_home_withholds_blocks_its_case_and_the_split_is_untouched(tmp_path, fixture):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    before = (tmp_path / "ops.sqlite").read_bytes()
    cases = [case(market="TRAIN"), case(market="TEST")]
    raw = transfer.export(tmp_path / "source", cases)
    assert transfer.verify(tmp_path / "unlocked", raw, cases)["status"] == "verified"
    assert transfer.verify(tmp_path, raw, cases) == blocked(1, "forecast_withheld")
    assert transfer.rerun(tmp_path, raw, cases, 1) == blocked(1, "forecast_withheld")
    assert transfer.rerun(tmp_path, raw, cases, 0)["status"] == "decision_reproduced"
    assert (tmp_path / "ops.sqlite").read_bytes() == before


def test_an_unreadable_receiving_store_refuses_with_no_path_or_result(tmp_path, raw):
    path = holdout_locks_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{")
    for result in (transfer.verify(tmp_path, raw, inputs()), transfer.rerun(tmp_path, raw, inputs(), 1)):
        assert (result["status"], result["reason"], result["index"]) == ("refused", "holdout_locks_unreadable", None)
        assert str(tmp_path) not in json.dumps(result) and "draft" not in result
    with pytest.raises(ExperimentRefused):
        transfer.export(tmp_path, inputs())


def test_results_do_not_depend_on_the_callers_decimal_context_or_windows_newlines(tmp_path, raw):
    expected = transfer.verify(tmp_path / "plain", raw, inputs())
    with localcontext() as context:
        context.prec, context.rounding = 3, ROUND_UP
        context.traps[Inexact] = context.traps[Rounded] = True
        assert transfer.export(tmp_path / "hostile", inputs()) == raw
        assert transfer.verify(tmp_path / "hostile", raw, inputs()) == expected
        assert transfer.rerun(tmp_path / "hostile", raw, inputs(), 0)["status"] == "decision_reproduced"
    windows = json.dumps(json.loads(raw), indent=2).replace("\n", "\r\n").encode()
    cases = tmp_path / "cases.json"
    cases.write_bytes(json.dumps(inputs(), indent=2).replace("\n", "\r\n").encode())
    assert b"\r\n" in windows and b"\r\n" in cases.read_bytes()
    assert transfer.inspect(windows) == transfer.inspect(raw)
    assert transfer.verify(tmp_path / "windows", windows, json.loads(cases.read_bytes())) == expected

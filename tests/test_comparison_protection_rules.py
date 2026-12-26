"""Paper and the replay name the entry protection that held an entry, with the settings the armed pack gave it.

Every candle is synthetic fixture data and every fill a local simulation: none of it is live results or market
performance.
"""

import dataclasses
import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config
from krellbot.application import paper_replay_compare as compare
from krellbot.application.paper_replay_compare import CODE_TEXT, GATE_TEXT, MODEL_DIFFERENCES, UNKNOWN_CODE_TEXT
from krellbot.backtest import engine as backtest_engine
from krellbot.data.cache import write_cache
from tests import test_daily_loss_limit_holds_entries as fixture
from tests.test_paper_vs_replay_attribution import _tree
from tests.test_spot_protections import RULES, pack

# Bar 1 buys with its stop at 6, bar 3's low of 4 fills it, bar 4 and bar 6 signal an entry.
CLOSES = ("10", "12", "12", "5", "12", "10", "12", "12")
HELD = 4
# What the armed pack set for each rule in ``RULES``, in the words a held entry shows. Each rule holds entries on
# the bar of the last close and the next ``lock_bars`` bars (``domain.protections.assess``).
LOCK = "holds new entries on the bar the last trade closed on and the next 2 bars when "
SETTINGS = {
    "cooldown": "holds new entries on the bar each trade closed on and the next 2 bars",
    "stoploss_guard": LOCK + "at least 1 of the last 3 trades ended at a stop",
    "drawdown_lock": (
        LOCK + "the last 5 trades' net results, added up in order from zero, end at least 10% of starting capital "
        "(1000 basis points) below their highest running total"
    ),
    "low_profit_lock": LOCK + "the net result on the last trade is below 0.1% of starting capital (10 basis points)",
}
UNKNOWN_SETTINGS = (
    "Paper's record for this bar does not show that it checked these settings, so the settings it used are unknown."
)


def _armed_settings(*names: str) -> str:
    return "As armed, this strategy " + "; ".join(SETTINGS[name] for name in names) + "."


def _engine_reports(monkeypatch: pytest.MonkeyPatch) -> dict[int, dict]:
    """The backtest engine's own protection report for each bar it steps, by the bar's time."""
    reports: dict[int, dict] = {}
    assess = backtest_engine.assess

    def recorded(*args, **kwargs):
        reports[kwargs["bar_ms"]] = report = assess(*args, **kwargs)
        return report

    monkeypatch.setattr(backtest_engine, "assess", recorded)
    return reports


def _protected_run(home: Path, rules: dict, *, ticked_with: dict | None = None) -> None:
    """Arm the protected pack, then run real paper ticks over ``CLOSES``, the pack file holding ``ticked_with``.

    A tick reads the pack file as it finds it. The file is put back to the armed bytes before any comparison.
    """
    armed = fixture._arm(home)
    pack_path = Path(armed.pack_path)
    pack_path.write_text(json.dumps(pack(**rules)), encoding="utf-8")
    armed_bytes = pack_path.read_bytes()
    armed.pack_sha256 = hashlib.sha256(armed_bytes).hexdigest()
    config.save_config(home, config.Config(armed=[armed]))
    if ticked_with is not None:
        pack_path.write_text(json.dumps(pack(**ticked_with)), encoding="utf-8")
    write_cache(home, "kraken", fixture.PAIR, "1h", fixture._bars(*CLOSES))
    for i in range(1, len(CLOSES)):
        fixture._Paper(home).tick(*CLOSES[: i + 1], at=fixture.T0 + i * 3600)
    pack_path.write_bytes(armed_bytes)


def _paged(home: Path) -> dict:
    body = compare.project_replay_compare(
        home, venue="kraken", pair=fixture.PAIR, page=compare.ComparisonPage(0, len(CLOSES))
    )
    assert body is not None and body["status"] == "compared", body and body["unavailable"]
    return body


def _row(body: dict, index: int) -> dict:
    (row,) = [row for row in body["bars"] if row["bar_ts"] == index * fixture.H]
    return row


def _held(body: dict) -> list[dict]:
    return body["comparison"]["refusals"]["items"]


def _paper(code: str | None, *, action: str = "none", ref: str | None = None) -> compare._PaperBar:
    detail = {"intent_refused": code} if code else {}
    if ref is not None:
        detail["protection_ref"] = ref
    fill = {"kind": "entry", "coid": "c", "price": "12", "qty": "1"} if action == "entered" else None
    return compare._PaperBar("entry", detail, position="flat", action=action, fill=fill)


def _replay_held(held_by: str | None) -> compare._ReplayBar:
    return compare._ReplayBar(signal="entry", position="flat", stop=None, held_by=held_by)


def _replay_entered() -> compare._ReplayBar:
    fill = {"kind": "entry", "price": "12", "qty": "1", "bar_ts": (HELD + 1) * fixture.H}
    return compare._ReplayBar(signal="entry", position="flat", stop=None, action="entered", fill=fill)


# ---- the replay names the engine's own hold -------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(RULES))
def test_the_replay_names_the_protection_that_held_its_entry(name: str) -> None:
    bars = fixture._bars(*CLOSES)

    replay = compare._replay(pack(**{name: RULES[name]}), bars, 0, starting_cash=fixture.STARTING_CASH, fee_bps=40)

    assert replay[HELD * fixture.H].held_by == name
    # The lock is over by bar 6, and the replay buys there.
    assert replay[6 * fixture.H].held_by is None and replay[6 * fixture.H].action == "entered"
    # Without protections the same bar buys, and nothing held it.
    unprotected = pack(**{name: RULES[name]})
    del unprotected["risk"]["protections"]
    plain = compare._replay(unprotected, bars, 0, starting_cash=fixture.STARTING_CASH, fee_bps=40)
    assert plain[HELD * fixture.H].held_by is None and plain[HELD * fixture.H].action == "entered"


def test_a_stop_on_the_bar_comes_before_a_protection_that_held_the_same_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    reports = _engine_reports(monkeypatch)
    # Bar 1 buys with its stop at 6; bar 3 crosses back above 11 while its low of 4 fills that stop.
    bars = fixture._bars("10", "12", "10", "12", "12")
    bars[3] = dataclasses.replace(bars[3], low=Decimal(4))

    replay = compare._replay(pack(cooldown=RULES["cooldown"]), bars, 0, starting_cash=fixture.STARTING_CASH, fee_bps=40)

    # The stop's own close starts the cooldown on that bar, and the replay names the stop.
    assert reports[3 * fixture.H]["reason"] == "cooldown"
    assert (replay[3 * fixture.H].signal, replay[3 * fixture.H].held_by) == ("entry", "stop_bar")


def test_the_dataset_s_last_bar_comes_before_a_protection_that_held_the_same_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports = _engine_reports(monkeypatch)
    bars = fixture._bars(*CLOSES[: HELD + 1])

    replay = compare._replay(pack(cooldown=RULES["cooldown"]), bars, 0, starting_cash=fixture.STARTING_CASH, fee_bps=40)

    assert reports[HELD * fixture.H]["reason"] == "cooldown"
    assert (replay[HELD * fixture.H].signal, replay[HELD * fixture.H].held_by) == ("entry", "dataset_ends")


# ---- both runs held it under one rule -------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(RULES))
def test_an_entry_both_runs_held_under_one_protection_is_one_decision_with_both_holds_named(
    home: Path, name: str
) -> None:
    _protected_run(home, {name: RULES[name]})
    before = _tree(home)

    body = _paged(home)

    assert _tree(home) == before
    row = _row(body, HELD)
    assert (row["class"], row["side"], row["replay"]["held_by"]) == ("match", "paper", name)
    assert row["attribution"]["gate"] == row["attribution"]["decision"] == "same"
    assert body["counts"]["signal_gated"] == 0
    first = body["comparison"]["first_divergence"]
    assert first is None or first["bar_ts"] != HELD * fixture.H
    # Each side names the rule and the settings the armed pack gave it.
    text = CODE_TEXT[name] + " " + _armed_settings(name)
    items = [(i["index"], i["class"], i["source"], i["code"], i["rule"], i["text"]) for i in _held(body)]
    index = body["comparison"]["page"]["start"] + body["bars"].index(row)
    assert items == [
        (index, "match", "paper", name, "intent_refused", text),
        (index, "match", "replay", name, "protections", text),
    ]
    refusals = [(m["source"], m["action"], m["rule"], m["text"]) for m in row["markers"] if m["kind"] == "refusal"]
    assert refusals == [("paper", name, "intent_refused", text), ("replay", name, "protections", text)]
    assert row["reason"] == row["gate"]["text"] == text


def test_the_newest_bars_view_corrects_only_what_was_wrong_on_a_bar_both_runs_held(home: Path) -> None:
    _protected_run(home, {"cooldown": RULES["cooldown"]})

    body = compare.project_replay_compare(home, venue="kraken", pair=fixture.PAIR)

    assert body is not None and "comparison" not in body
    row = _row(body, HELD)
    # It read signal_gated with no replay hold, as if only paper had held the entry.
    assert (row["class"], row["side"], row["reason_code"]) == ("match", "paper", "gated")
    assert row["reason"] == GATE_TEXT["intent_refused"]
    assert row["gate"] == {"code": "intent_refused", "journaled": "cooldown", "text": GATE_TEXT["intent_refused"]}
    assert row["replay"]["held_by"] == "cooldown" and "markers" not in row
    # The backtest's entry gates are the pack's protections, not none.
    (declared,) = [d for d in MODEL_DIFFERENCES if d["id"] == "entry_gates"]
    (shown,) = [d for d in body["model_differences"] if d["id"] == "entry_gates"]
    assert declared["backtest"] == "No gate holds an entry."
    # Paper counts this pack's earlier paper runs on this market too; the replay starts with no trades at the arm.
    assert shown == {
        **declared,
        "paper": declared["paper"] + " The pack's entry protections hold entries too. They count every closed "
        "paper trade of this pack on this market, earlier runs included.",
        "backtest": "Only the pack's entry protections hold an entry. They count only the replay's own closed "
        "trades, and the replay starts with none at the arm.",
    }
    assert [d for d in body["model_differences"] if d["id"] != "entry_gates"] == [
        d for d in MODEL_DIFFERENCES if d["id"] != "entry_gates"
    ]


@pytest.mark.parametrize("record", ["edited pack file", "no record of the settings"])
def test_settings_a_tick_cannot_show_it_checked_read_as_unknown(home: Path, record: str) -> None:
    cooldown = {"cooldown": RULES["cooldown"]}
    if record == "edited pack file":
        # The file was edited after the arm and put back. The guard never fires first, so the tick still says cooldown.
        _protected_run(
            home, cooldown, ticked_with={**cooldown, "stoploss_guard": {**RULES["stoploss_guard"], "stops": 3}}
        )
    else:
        _protected_run(home, cooldown)
        (path,) = sorted((home / "journal").glob("*.jsonl"))
        lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        for line in lines:
            line.get("detail", {}).pop("protection_ref", None)
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")

    body = _paged(home)

    row = _row(body, HELD)
    paper, replay = _held(body)
    assert (paper["source"], paper["text"]) == ("paper", CODE_TEXT["cooldown"] + " " + UNKNOWN_SETTINGS)
    # The replay ran the armed bytes, so its settings are known.
    assert (replay["source"], replay["text"]) == ("replay", CODE_TEXT["cooldown"] + " " + _armed_settings("cooldown"))
    assert row["reason"] == paper["text"] and row["class"] == "match"


# ---- one run held it ------------------------------------------------------------------------------------------------


def test_an_entry_only_the_replay_s_protection_held_is_a_gate_difference_on_the_replay() -> None:
    held = _replay_held("cooldown")

    row = compare._classify(HELD * fixture.H, _paper(None, action="entered"), held, tf_ms=fixture.H)

    # It read unknown, as if the dataset had ended on this bar.
    assert (row["class"], row["side"], row["reason_code"]) == ("signal_gated", "replay", "gated")
    assert row["gate"] == {"code": "protections", "journaled": None, "text": GATE_TEXT["protections"]}
    assert row["reason"] == GATE_TEXT["protections"]
    rules = {"version": 1, "cooldown": RULES["cooldown"]}
    (hold,) = compare._refusals(_paper(None, action="entered"), held, compare._ArmedRules(rules, "ref"))
    assert hold == {
        "source": "replay",
        "signal": "entry",
        "action": "cooldown",
        "rule": "protections",
        "text": CODE_TEXT["cooldown"] + " " + _armed_settings("cooldown"),
    }


@pytest.mark.parametrize(
    ("paper", "replay"),
    [
        ("cooldown", None),
        ("stoploss_guard", "cooldown"),
        # Evidence the rules could not be checked never agrees with a lock.
        ("protection_unavailable", "protection_unavailable"),
        ("closed_trade_unverified", "cooldown"),
    ],
)
def test_an_entry_paper_held_under_a_rule_the_replay_did_not_apply_stays_paper_s_gate(
    paper: str, replay: str | None
) -> None:
    held = _replay_held(replay) if replay else _replay_entered()

    row = compare._classify(HELD * fixture.H, _paper(paper), held, tf_ms=fixture.H)

    assert (row["class"], row["side"]) == ("signal_gated", "paper")
    assert row["gate"]["code"] == "intent_refused" and row["gate"]["journaled"] == paper
    holds = [(h["source"], h["action"]) for h in compare._refusals(_paper(paper), held)]
    assert holds == [("paper", paper), *([("replay", replay)] if replay else [])]


@pytest.mark.parametrize(
    ("field", "rule", "code"),
    [
        # A protection's name in a field that cannot record it is an unknown code there.
        ("metadata_refusal", "instrument_metadata", "cooldown"),
        ("entry_skipped", "entry_skipped", "cooldown"),
        # A code this build does not know, in the field that records the protections.
        ("intent_refused", "intent_refused", "cooldown_v2"),
    ],
)
def test_an_unknown_code_never_reads_as_the_protection_the_replay_applied(field: str, rule: str, code: str) -> None:
    paper = compare._PaperBar("entry", {field: code, "protection_ref": "ref"}, position="flat", action="none")
    held = _replay_held("cooldown")
    armed = compare._ArmedRules({"version": 1, "cooldown": RULES["cooldown"]}, "ref")

    row = compare._classify(HELD * fixture.H, paper, held, tf_ms=fixture.H)
    holds = compare._refusals(paper, held, armed)

    assert (row["class"], row["side"], row["gate"]["journaled"]) == ("signal_gated", "paper", code)
    assert holds[0] == {
        "source": "paper",
        "signal": "entry",
        "action": "unknown",
        "rule": rule,
        "text": UNKNOWN_CODE_TEXT,
    }
    assert [h["source"] for h in holds] == ["paper", "replay"]


def test_an_entry_both_runs_held_on_the_bar_their_stops_filled_is_one_decision() -> None:
    paper = _paper("same_bar_stop")
    paper.stops = [{"price": "5", "qty": "1", "trigger": "6", "trigger_bar_ts": 3 * fixture.H}]
    replay = compare._ReplayBar(signal="entry", position="flat", stop={"price": "5", "qty": "1"}, held_by="stop_bar")

    row = compare._classify(3 * fixture.H, paper, replay, tf_ms=fixture.H)

    assert (row["class"], row["side"], row["gate"]["journaled"]) == ("match", "paper", "same_bar_stop")
    holds = [(h["source"], h["action"], h["text"]) for h in compare._refusals(paper, replay)]
    assert holds == [
        ("paper", "same_bar_stop", CODE_TEXT["same_bar_stop"]),
        ("replay", "stop_bar", CODE_TEXT["stop_bar"]),
    ]


# ---- the settings behind each hold ----------------------------------------------------------------------------------


@pytest.mark.parametrize("code", ["protection_unavailable", "closed_trade_unverified", "protection_state_unreadable"])
def test_a_hold_on_unavailable_protection_evidence_names_every_armed_setting(code: str) -> None:
    rules = {"version": 1, **RULES}
    armed = compare._ArmedRules(rules, "ref")

    (named,) = compare._refusals(_paper(code, ref="ref"), _replay_entered(), armed)
    (unknown,) = compare._refusals(_paper(code, ref="another"), _replay_entered(), armed)

    order = ("cooldown", "stoploss_guard", "drawdown_lock", "low_profit_lock")
    assert named["text"] == CODE_TEXT[code] + " " + _armed_settings(*order)
    assert unknown["text"] == CODE_TEXT[code] + " " + UNKNOWN_SETTINGS


def test_a_hold_with_no_setting_behind_it_keeps_its_own_sentence() -> None:
    armed = compare._ArmedRules({"version": 1, "cooldown": RULES["cooldown"]}, "ref")
    paper = _paper("same_bar_stop", ref="ref")

    (hold,) = compare._refusals(paper, _replay_entered(), armed)
    (paused,) = compare._refusals(
        compare._PaperBar("entry", {"entries_paused": True}, position="flat", action="none"), None, armed
    )

    assert hold["text"] == CODE_TEXT["same_bar_stop"]
    assert paused["text"] == CODE_TEXT["entries_paused"]


@pytest.mark.parametrize(
    ("name", "rule", "words"),
    [
        ("cooldown", {"lock_bars": 1}, "holds new entries on the bar each trade closed on and the next bar"),
        ("stoploss_guard", {"lock_bars": 6, "trades": 1, "stops": 1}, "when the last trade ended at a stop"),
        ("stoploss_guard", {"lock_bars": 6, "trades": 5, "stops": 2}, "when at least 2 of the last 5 trades ended"),
        (
            "drawdown_lock",
            {"lock_bars": 24, "trades": 1, "max_drawdown_bps": 1},
            "when the net result on the last trade is a loss of at least 0.01% of starting capital (1 basis point)",
        ),
        ("drawdown_lock", {"lock_bars": 24, "trades": 10, "max_drawdown_bps": 10000}, "100% of starting capital"),
        (
            "low_profit_lock",
            {"lock_bars": 8, "trades": 4, "min_profit_bps": -15},
            (
                "when 4 trades or more have closed and the net results of the last 4 add up to less than "
                "-0.15% of starting capital (-15 basis points)"
            ),
        ),
        ("low_profit_lock", {"lock_bars": 8, "trades": 4, "min_profit_bps": 0}, "0% of starting capital (0 basis"),
    ],
)
def test_settings_read_exactly_as_the_engine_applies_them(name: str, rule: dict, words: str) -> None:
    armed = compare._ArmedRules({"version": 1, name: rule}, "ref")

    (hold,) = compare._refusals(_paper(name, ref="ref"), _replay_entered(), armed)

    assert hold["text"].startswith(CODE_TEXT[name] + " As armed, this strategy holds new entries on the bar ")
    assert words in hold["text"] and hold["text"].endswith(".")


def test_settings_written_as_whole_decimals_read_as_the_same_numbers() -> None:
    # The pack schema accepts 2.0 where it asks for a whole number, and the engine reads it as 2.
    rules = {
        "version": 1,
        "cooldown": {"lock_bars": 2.0},
        "stoploss_guard": {"lock_bars": 2, "trades": 3.0, "stops": 1},
    }
    armed = compare._ArmedRules(rules, "ref")

    (cooldown,) = compare._refusals(_paper("cooldown", ref="ref"), _replay_entered(), armed)
    (guard,) = compare._refusals(_paper("stoploss_guard", ref="ref"), _replay_entered(), armed)

    assert cooldown["text"] == CODE_TEXT["cooldown"] + " " + _armed_settings("cooldown")
    assert guard["text"] == CODE_TEXT["stoploss_guard"] + " " + _armed_settings("stoploss_guard")

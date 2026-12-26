"""The C-09 study kit: scoring, consent, saved files and an answer key that matches today's app.

Every session here is made up to exercise the rules. None is a study result.
"""

import ast
import json
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

from scripts import comprehension as study

ROOT = Path(__file__).parents[1]
GUIDE = ROOT / "docs/n1/studies/comprehension.md"
APP = ROOT / "frontend/src"

# Every label the kit tells someone to press, the shipped source that renders it and the pattern found there.
PRESSED = {
    "Let’s go": ("features/onboarding/FirstRunWizard.tsx", r'primaryLabel: "Let’s go"'),
    "Skip setup": ("features/onboarding/FirstRunWizard.tsx", r">\s*Skip setup\s*<"),
    "Workspace": ("shell/Navigation.tsx", r'label: "Workspace"'),
    "Run": ("shell/Navigation.tsx", r'label: "Run"'),
    "Try a stop example": ("shell/AppHome.tsx", r'"Try a stop example"'),
    "Stop distance": ("features/onboarding/GuidedSpot.tsx", r"<label>Stop distance\s"),
    "Reset stop distance": ("features/onboarding/GuidedSpot.tsx", r">Reset stop distance</button>"),
    "Prediction paper runs": ("features/markets/PaperMarkets.tsx", r">Prediction paper runs</button>"),
    "Why is the paper run waiting?": (
        "features/markets/EventWaitGuide.tsx",
        r"<summary>Why is the paper run waiting\?<",
    ),
    "Example venue": ("features/markets/EventWaitGuide.tsx", r">Example venue\s"),
    "Kalshi": ("features/markets/client.ts", r'kalshi: "Kalshi"'),
    "Polymarket": ("features/markets/client.ts", r'polymarket: "Polymarket"'),
    "Replay the repeated book": ("features/markets/EventWaitGuide.tsx", r'"Replay the repeated book"'),
    "Replay a later book": ("features/markets/EventWaitGuide.tsx", r'"Replay a later book"'),
    "Restart the example": ("features/markets/EventWaitGuide.tsx", r'"Restart the example"'),
}


def cents(value):
    return str(Decimal(value).quantize(Decimal("0.01"), ROUND_HALF_UP))


def guide():
    return " ".join(GUIDE.read_text(encoding="utf-8").split())


def session(code, **change):
    attempts = [
        {"path": path, "elapsed_ms": 299_999, "unaided": True, "parts": [True] * 3} for path in study.order(code)
    ]
    row = {"protocol": study.VERSION, "code": code, "consented": True, "attempts": attempts}
    row.update(change)
    row["digest"] = study.digest(row)
    return row


def save(folder, rows):
    for row in rows:
        (folder / f"{row['code']}.json").write_text(json.dumps(row), encoding="utf-8")


def report(folder, capsys):
    status = study.main(["report", str(folder)])
    out, err = capsys.readouterr()
    return status, out, err


def answers(monkeypatch, replies, prompts=None):
    replies = iter(replies)

    def reply(prompt=""):
        if prompts is not None:
            prompts.append(prompt)
        try:
            return next(replies)
        except StopIteration:
            raise KeyboardInterrupt from None  # Ctrl-C once the given replies run out

    monkeypatch.setattr("builtins.input", reply)


def task(*, on_time="yes", unaided="yes", parts=("yes", "yes", "yes")):
    # Show the task, stop the timer, then the moderator's answers in the order the script asks.
    return ["", "", on_time, unaided, *parts]


def test_a_path_is_met_only_by_eight_unaided_complete_answers_under_five_minutes(tmp_path, capsys):
    rows = [session(code) for code in study.CODES]
    for path in study.PATHS:
        tries = [a for row in rows for a in row["attempts"] if a["path"] == path]
        tries[0]["elapsed_ms"] = 300_000
        tries[1]["unaided"] = False
    rows = [session(row["code"], attempts=row["attempts"]) for row in rows]
    save(tmp_path, rows)
    assert report(tmp_path, capsys) == (
        0,
        (
            "Spot (stop example): 8 of 10 succeeded\n"
            "Kalshi (waiting example): 8 of 10 succeeded; 5 of 10 did it before the Polymarket task\n"
            "Polymarket (waiting example): 8 of 10 succeeded; 5 of 10 did it before the Kalshi task\n"
            "Met: each path needs at least 8 of 10.\n"
        ),
        "",
    )
    for broken in [{"elapsed_ms": None}, {"parts": [True, False, True]}, {"parts": [True, True, False]}]:
        attempts = [dict(a) for a in rows[2]["attempts"]]
        attempts[0].update(broken)
        save(tmp_path, [session(rows[2]["code"], attempts=attempts)])
        status, out, _ = report(tmp_path, capsys)
        assert status == 0 and f"{study.TITLES[attempts[0]['path']]}: 7 of 10" in out
        assert out.endswith("Not met: each path needs at least 8 of 10.\n")


def test_no_result_is_given_until_all_ten_people_have_saved_a_session(tmp_path, capsys):
    save(tmp_path, [session(code) for code in study.CODES[:-1]])
    status, out, err = report(tmp_path, capsys)
    assert (status, out) == (1, "")
    assert "9 of 10 sessions saved (missing P10)" in err and "No result" in err


@pytest.mark.parametrize(
    "damage",
    [
        lambda text, row: text.replace("299999", "199999", 1),  # hand-edited time
        lambda text, row: text[:-5],  # cut short
        lambda text, row: "\ufeff" + text,  # saved again by an editor that adds a byte order mark
        lambda text, row: text.replace('"consented": true', '"consented": true, "consented": true'),
        lambda text, row: json.dumps(session("P02")),  # another person's session under this name
        lambda text, row: json.dumps(session("P01", consented=False)),
        lambda text, row: json.dumps(session("P01", protocol="comprehension-v0")),
        lambda text, row: json.dumps(session("P01", name="Ada")),
        lambda text, row: json.dumps(session("P01", attempts=row["attempts"][::-1])),
        lambda text, row: json.dumps(session("P01", attempts=row["attempts"][:1])),
        lambda text, row: json.dumps(
            session("P01", attempts=[{**row["attempts"][0], "elapsed_ms": 0}] + row["attempts"][1:])
        ),
        lambda text, row: json.dumps(
            session("P01", attempts=[{**row["attempts"][0], "unaided": 1}] + row["attempts"][1:])
        ),
        lambda text, row: json.dumps(
            session("P01", attempts=[{**row["attempts"][0], "parts": [1, 1, 1]}] + row["attempts"][1:])
        ),
        lambda text, row: json.dumps(
            session("P01", attempts=[{**row["attempts"][0], "note": ""}] + row["attempts"][1:])
        ),
    ],
)
def test_a_damaged_changed_or_foreign_session_file_stops_the_report(damage, tmp_path, capsys):
    rows = [session(code) for code in study.CODES]
    save(tmp_path, rows)
    file = tmp_path / "P01.json"
    file.write_text(damage(json.dumps(rows[0], indent=2), rows[0]), encoding="utf-8")
    status, out, err = report(tmp_path, capsys)
    assert (status, out) == (1, "")
    assert err.startswith("P01.json cannot be used:") and "No result" in err


def test_nothing_is_timed_or_saved_without_consent(monkeypatch, tmp_path):
    monkeypatch.setattr(study, "clock", lambda: pytest.fail("timer started"))
    answers(monkeypatch, ["no"])
    study.collect("P01", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_stopping_or_declining_to_save_leaves_no_file(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(study, "clock", lambda: 0)
    answers(monkeypatch, ["consent", *task(), *task(), *task(), "no"])
    study.collect("P01", tmp_path)
    assert list(tmp_path.iterdir()) == []

    answers(monkeypatch, ["consent", *task()[:3]])  # Ctrl-C during the first task's grading
    assert study.main(["collect", "P01", str(tmp_path)]) == 1
    assert "Nothing was saved" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_a_saved_session_keeps_only_code_order_times_help_and_marks(monkeypatch, tmp_path, capsys):
    ticks = iter([0, 65_000_000_000, 0, 1, 0, 1])
    monkeypatch.setattr(study, "clock", lambda: next(ticks))
    graded = [*task(parts=("yes", "no", "yes")), *task(on_time="no", unaided="no"), *task(parts=("no", "no", "no"))]
    answers(monkeypatch, ["consent", *graded, "save"])
    study.collect("P02", tmp_path / "study")
    row = study.read(tmp_path / "study" / "P02.json")
    study.validate(row, "P02")
    assert row["attempts"] == [
        {"path": "kalshi", "elapsed_ms": 65_000, "unaided": True, "parts": [True, False, True]},
        {"path": "polymarket", "elapsed_ms": None, "unaided": False, "parts": [True, True, True]},
        {"path": "spot", "elapsed_ms": 1, "unaided": True, "parts": [False, False, False]},
    ]
    assert row.keys() == {"protocol", "code", "consented", "attempts", "digest"}
    # Each code saves once, and a second session is refused before anyone is timed.
    monkeypatch.setattr(study, "clock", lambda: pytest.fail("timer started"))
    assert study.main(["collect", "P02", str(tmp_path / "study")]) == 1
    assert "already exists" in capsys.readouterr().err


def test_session_files_must_stay_outside_the_checkout(monkeypatch, tmp_path):
    monkeypatch.setattr(study, "CHECKOUT", tmp_path)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("session started"))
    for folder in (tmp_path, tmp_path / "study"):
        with pytest.raises(ValueError, match="outside"):
            study.collect("P01", folder)


def test_task_orders_are_spread_as_evenly_as_ten_people_allow():
    orders = [study.order(code) for code in study.CODES]
    assert set(orders) == set(study.ORDERS)
    assert sorted(orders.count(o) for o in study.ORDERS) == [1, 1, 2, 2, 2, 2]
    assert [sum(o[0] == path for o in orders) for path in study.PATHS] == [4, 3, 3]
    assert sum(o.index("kalshi") < o.index("polymarket") for o in orders) == 5


def test_every_label_the_kit_says_to_press_is_in_the_shipped_app():
    quoted = {label for path in study.PATHS for label in re.findall(r"'([^']+)'", study.card(path))}
    bold = {
        " ".join(label.split()) for label in re.findall(r"\*\*(.+?)\*\*", GUIDE.read_text(encoding="utf-8"), re.DOTALL)
    }
    assert quoted | bold | {"Kalshi", "Polymarket"} <= PRESSED.keys()
    assert "Choose Kalshi as" in study.card("kalshi") and "Choose Polymarket as" in study.card("polymarket")
    assert bold == PRESSED.keys()
    for label, (file, pattern) in PRESSED.items():
        assert re.search(pattern, (APP / file).read_text(encoding="utf-8")), f"{label!r} is no longer in {file}"


def test_answer_key_matches_the_shipped_stop_example():
    saved = json.loads((APP / "features/onboarding/ethStopExample.json").read_text(encoding="utf-8"))
    bar, candles = saved["bar"], saved["candles"]
    original = next(d for d in saved["distances"] if d["atr"] == saved["original_atr"])
    widest = next(d for d in saved["distances"] if d["atr"] == 7)
    ratcheted, static = original["ratcheted_v1"], original["static_v1"]
    key = guide()
    assert f"At {saved['original_atr']} × ATR, the original distance" in key
    assert (ratcheted["first_stop"]["index"], static["first_stop"]["index"]) == (bar, bar + 1)
    assert f"Ratcheted v1 sold on bar {bar} at about {cents(ratcheted['first_stop']['price'])} USD" in key
    assert f"Static v1 sold on bar {bar + 1} at about {cents(static['first_stop']['price'])} USD" in key
    assert (
        f"Bar {bar} opened at {cents(candles[str(bar)]['open'])}, below the ratcheted stop near {cents(ratcheted['stop'])}"
        in key
    )
    assert (
        f"static stop near {cents(static['stop'])} stayed below bar {bar}'s low of {cents(candles[str(bar)]['low'])}"
        in key
    )
    assert f"Bar {bar + 1} opened at {cents(candles[str(bar + 1)]['open'])}" in key
    assert widest["ratcheted_v1"]["first_stop"]["index"] == widest["static_v1"]["first_stop"]["index"] == bar + 1
    assert f"At 7 × ATR both stops sold on bar {bar + 1}" in key


@pytest.mark.parametrize(
    ("provider", "venue", "unit"), [("kalshi", "Kalshi", "USD"), ("polymarket", "Polymarket", "pUSD")]
)
def test_answer_key_matches_a_replay_of_the_shipped_waiting_example(provider, venue, unit, tmp_path):
    from tests.test_markets_read_api import call
    from tests.test_markets_read_api import session as api_session
    from tests.test_ns06_api import _build_app
    from tests.test_prediction_record_replay import PATH

    example = json.loads((APP / "features/markets/waitExamples.json").read_text(encoding="utf-8"))[provider]
    app = _build_app(tmp_path)
    headers = api_session(app)
    accounts = []
    for count in (2, 3):
        recording = {**example["recording"], "observations": example["recording"]["observations"][:count]}
        status, _, result = call(app, PATH, headers, "POST", json.dumps({**example, "recording": recording}).encode())
        assert status == 200, result
        accounts.append((result["account"]["cash"], result["account"]["fees"]))
    assert accounts[0] == ("100", "0")
    assert f"| {venue} | {accounts[1][0]} {unit} | {accounts[1][1]} {unit} |" in guide()


def test_the_script_uses_only_the_standard_library_and_prints_plain_ascii(monkeypatch, tmp_path, capsys):
    source = Path(study.__file__).read_text(encoding="utf-8")
    imported = {
        (node.module if isinstance(node, ast.ImportFrom) else alias.name).split(".")[0]
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.Import, ast.ImportFrom)) and getattr(node, "level", 0) == 0
        for alias in node.names
    }
    assert imported <= set(sys.stdlib_module_names)
    prompts = []
    monkeypatch.setattr(study, "clock", lambda: 0)
    answers(monkeypatch, ["consent", *task(), *task(), *task(), "save"], prompts)
    study.collect("P01", tmp_path)
    shown = "".join(prompts) + capsys.readouterr().out
    assert all(study.card(path) in shown for path in study.PATHS)
    assert shown.isascii()

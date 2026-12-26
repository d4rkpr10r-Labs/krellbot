"""The C-11 trial kit: setup, counterbalancing, consent, saved files and per-competitor scoring.

Every setup and session here is made up to exercise the rules. None is a trial result, and none
says anything about any competing tool.
"""

import ast
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from scripts import competitive_trial as trial
from scripts import comprehension as c09

TOOL = {"jesse-or-freqtrade": "Freqtrade", "bot-for-kalshi": "Bot for Kalshi", "homerun": "Homerun"}


def filled():
    setup = trial.template()
    setup["krellbot_build"] = "made-up build"
    for slot, entry in setup["slots"].items():
        entry.update(tool=TOOL[slot], version="made-up version", start=f"Open the {slot} run.", card=f"{slot} task")
        entry["key"] = ["made-up key"] * 3
    return setup


def folder_with(tmp_path, setup=None):
    (tmp_path / trial.SETUP).write_text(json.dumps(filled() if setup is None else setup), encoding="utf-8")
    return tmp_path


def session(code, **change):
    attempts = [
        {
            "slot": slot,
            "tool": tool,
            "elapsed_ms": 150_000 if tool == "krellbot" else 200_000,
            "unaided": True,
            "parts": [True] * 3,
        }
        for slot, tool in trial.order(code)
    ]
    row = {
        "protocol": trial.VERSION,
        "code": code,
        "setup": c09.digest(filled()),
        "consented": True,
        "attempts": attempts,
    }
    row.update(change)
    row["digest"] = c09.digest(row)
    return row


def cohort():
    return [session(code) for code in trial.CODES]


def tries(rows, slot, tool):
    return [a for row in rows for a in row["attempts"] if (a["slot"], a["tool"]) == (slot, tool)]


def save(folder, rows):
    for row in rows:
        row["digest"] = c09.digest(row)
        (folder / f"{row['code']}.json").write_text(json.dumps(row), encoding="utf-8")


def report(folder, capsys):
    status = trial.main(["report", str(folder)])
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


def test_each_competitor_is_met_only_by_a_median_at_least_25_percent_lower_with_no_accuracy_loss(tmp_path, capsys):
    folder = folder_with(tmp_path)
    rows = cohort()
    save(folder, rows)
    status, out, err = report(folder, capsys)
    assert (status, err) == (0, "")
    assert out.count("Met: needs at least 25% lower and no count lower.") == 3
    assert out.startswith(
        "Krellbot spot task vs Freqtrade made-up version:\n"
        "  median 150000 ms vs 200000 ms, Krellbot 25.0% lower\n"
        "  fully correct 12 vs 12 of 12; parts 1-3 [12, 12, 12] vs [12, 12, 12]\n"
        "  Met: needs at least 25% lower and no count lower.\n"
    )
    # Half a millisecond short of 25% is not met and is never shown as 25%.
    for i, attempt in enumerate(sorted(tries(rows, "homerun", "krellbot"), key=id)):
        attempt["elapsed_ms"] = 100_000 if i < 5 else 150_000 if i == 5 else 150_001 if i == 6 else 200_000
    save(folder, rows)
    status, out, _ = report(folder, capsys)
    homerun = out[out.index("vs Homerun") :]
    assert status == 0
    assert "median 150000.5 ms vs 200000 ms, Krellbot 24.9% lower" in homerun
    assert "Not met: needs at least 25% lower" in homerun
    assert out.count("  Met:") == 2


def test_a_faster_krellbot_with_any_lower_count_of_correct_answers_is_not_met():
    rows = cohort()
    krellbot, competitor = tries(rows, "bot-for-kalshi", "krellbot"), tries(rows, "bot-for-kalshi", "competitor")
    for attempt in krellbot:
        attempt["elapsed_ms"] = 1_000
    assert trial.compare(krellbot, competitor)["met"]
    krellbot[0]["parts"][1] = False
    assert not trial.compare(krellbot, competitor)["met"]  # one fewer full answer
    competitor[0]["parts"][2] = False
    result = trial.compare(krellbot, competitor)
    assert result["correct"] == (11, 11) and not result["met"]  # same full count, but part 2 lower
    competitor[0]["parts"] = [True, False, True]
    assert trial.compare(krellbot, competitor)["met"]  # equal counts are no loss
    krellbot[1]["unaided"] = False
    result = trial.compare(krellbot, competitor)
    assert result["parts"][0] == [11, 10, 11] and not result["met"]  # a helped answer earns no part


def test_give_ups_help_wrong_answers_and_mistimed_tasks_count_as_the_full_limit():
    fast = {"elapsed_ms": 1, "unaided": True, "parts": [True] * 3}
    assert trial.counted_ms(fast) == 1
    for change in [
        {"unaided": False},
        {"parts": [True, True, False]},
        {"elapsed_ms": None},
        {"elapsed_ms": trial.LIMIT_MS},
        {"elapsed_ms": trial.LIMIT_MS + 5},
    ]:
        assert trial.counted_ms({**fast, **change}) == trial.LIMIT_MS
    rows = cohort()
    krellbot, competitor = tries(rows, "homerun", "krellbot"), tries(rows, "homerun", "competitor")
    for attempt in krellbot[:7]:
        attempt.update(elapsed_ms=1, unaided=False)
    assert trial.compare(krellbot, competitor)["medians"] == (2 * trial.LIMIT_MS, 400_000)
    assert not trial.compare(krellbot, competitor)["met"]
    for attempt in krellbot + competitor:
        attempt["parts"] = [False] * 3
    assert not trial.compare(krellbot, competitor)["met"]  # both at the limit shows nothing


def test_no_session_or_score_until_the_owner_fills_in_every_tool_version_task_and_key(monkeypatch, tmp_path, capsys):
    folder = tmp_path / "trial"
    assert trial.main(["setup", str(folder)]) == 0
    assert json.loads((folder / trial.SETUP).read_text(encoding="utf-8")) == trial.template()
    assert trial.main(["setup", str(folder)]) == 1  # never overwritten
    capsys.readouterr()
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("session started"))
    assert trial.main(["collect", "P01", str(folder)]) == 1
    err = capsys.readouterr().err
    for blank in [
        "krellbot_build",
        "jesse-or-freqtrade tool (Jesse or Freqtrade)",
        "homerun version",
        "bot-for-kalshi card",
        "homerun key part 3",
    ]:
        assert blank in err
    save(folder, cohort())
    status, out, err = report(folder, capsys)
    assert (status, out) == (1, "") and err.startswith("Fill in setup.json")
    for slot, tool in [("jesse-or-freqtrade", "Hummingbot"), ("homerun", "Kreo"), ("bot-for-kalshi", "")]:
        setup = filled()
        setup["slots"][slot]["tool"] = tool
        folder_with(folder, setup)
        status, _, err = report(folder, capsys)
        assert status == 1 and f"{slot} tool" in err
    setup = filled()
    setup["slots"]["homerun"]["key"][1] = "  "
    folder_with(folder, setup)
    assert report(folder, capsys)[2].strip().endswith("homerun key part 2.")
    for slot, entry in filled()["slots"].items():
        assert entry["tool"] in trial.TOOLS[slot]  # the made-up setup itself is accepted
    folder_with(folder)
    assert report(folder, capsys)[0] == 0


def test_no_result_is_given_until_all_twelve_people_have_saved_a_session(tmp_path, capsys):
    folder = folder_with(tmp_path)
    save(folder, cohort()[:-1])
    status, out, err = report(folder, capsys)
    assert (status, out) == (1, "")
    assert "11 of 12 sessions saved (missing P12)" in err and "No result" in err


@pytest.mark.parametrize(
    "damage",
    [
        lambda text, row: text.replace("150000", "100000", 1),  # hand-edited time
        lambda text, row: text[:-5],  # cut short
        lambda text, row: json.dumps(session("P02")),  # another person's session under this name
        lambda text, row: json.dumps(session("P01", consented=False)),
        lambda text, row: json.dumps(session("P01", name="Ada")),
        lambda text, row: json.dumps(session("P01", setup=c09.digest(trial.template()))),  # another setup
        lambda text, row: json.dumps(session("P01", attempts=row["attempts"][::-1])),
        lambda text, row: json.dumps(
            session("P01", attempts=[{**row["attempts"][0], "note": ""}] + row["attempts"][1:])
        ),
        lambda text, row: json.dumps(  # a C-09 session file
            {"protocol": c09.VERSION, "code": "P01", "consented": True, "attempts": [], "digest": ""}
        ),
    ],
)
def test_a_damaged_changed_or_foreign_session_file_stops_the_report(damage, tmp_path, capsys):
    folder = folder_with(tmp_path)
    rows = cohort()
    save(folder, rows)
    (folder / "P01.json").write_text(damage(json.dumps(rows[0], indent=2), rows[0]), encoding="utf-8")
    status, out, err = report(folder, capsys)
    assert (status, out) == (1, "")
    assert err.startswith("P01.json cannot be used:") and "No result" in err


def test_changing_the_setup_after_sessions_stops_the_report(tmp_path, capsys):
    folder = folder_with(tmp_path)
    save(folder, cohort())
    setup = filled()
    setup["slots"]["jesse-or-freqtrade"]["tool"] = "Jesse"
    folder_with(folder, setup)
    status, out, err = report(folder, capsys)
    assert (status, out) == (1, "")
    assert "P01.json cannot be used: it was timed under a different setup.json" in err


def test_nothing_is_timed_or_saved_without_consent(monkeypatch, tmp_path):
    folder = folder_with(tmp_path)
    monkeypatch.setattr(c09, "clock", lambda: pytest.fail("timer started"))
    answers(monkeypatch, ["no"])
    trial.collect("P01", folder)
    assert [p.name for p in folder.iterdir()] == [trial.SETUP]


def test_stopping_or_declining_to_save_leaves_no_file(monkeypatch, tmp_path, capsys):
    folder = folder_with(tmp_path)
    monkeypatch.setattr(c09, "clock", lambda: 0)
    answers(monkeypatch, ["consent", *task() * 6, "no"])
    trial.collect("P01", folder)
    assert [p.name for p in folder.iterdir()] == [trial.SETUP]

    answers(monkeypatch, ["consent", *task(), *task()[:3]])  # Ctrl-C during the second task's grading
    assert trial.main(["collect", "P01", str(folder)]) == 1
    assert "Nothing was saved" in capsys.readouterr().err
    assert [p.name for p in folder.iterdir()] == [trial.SETUP]


def test_a_saved_session_keeps_only_code_order_setup_times_help_and_marks(monkeypatch, tmp_path, capsys):
    folder = folder_with(tmp_path)
    ticks = iter([0, 65_000_000_000, 0, 1] + [0, 1] * 4)
    monkeypatch.setattr(c09, "clock", lambda: next(ticks))
    graded = [*task(parts=("yes", "no", "yes")), *task(on_time="no", unaided="no"), *task() * 4]
    prompts = []
    answers(monkeypatch, ["consent", *graded, "save"], prompts)
    trial.collect("P02", folder)
    shown = "".join(prompts) + capsys.readouterr().out
    row = c09.read(folder / "P02.json")
    trial.validate(row, "P02", c09.digest(filled()))
    assert row.keys() == {"protocol", "code", "setup", "consented", "attempts", "digest"}
    assert [(a["slot"], a["tool"]) for a in row["attempts"]] == trial.order("P02")
    assert row["attempts"][:2] == [
        {
            "slot": "jesse-or-freqtrade",
            "tool": "krellbot",
            "elapsed_ms": 65_000,
            "unaided": True,
            "parts": [True, False, True],
        },
        {
            "slot": "jesse-or-freqtrade",
            "tool": "competitor",
            "elapsed_ms": None,
            "unaided": False,
            "parts": [True, True, True],
        },
    ]
    # Krellbot tasks are the C-09 tasks, word for word; competitor tasks are the owner's.
    for slot, path in trial.PATHS.items():
        assert f"Krellbot. {c09.start(path)}" in shown and c09.card(path) in shown
        assert f"{TOOL[slot]}. Open the {slot} run." in shown and f"\n{slot} task\n" in shown
    assert "or at 10 minutes" in shown
    monkeypatch.setattr(c09, "clock", lambda: pytest.fail("timer started"))
    assert trial.main(["collect", "P02", str(folder)]) == 1
    assert "already exists" in capsys.readouterr().err


def test_trial_files_must_stay_outside_the_checkout(monkeypatch, tmp_path):
    monkeypatch.setattr(c09, "CHECKOUT", tmp_path)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("session started"))
    for folder in (tmp_path, tmp_path / "trial"):
        with pytest.raises(ValueError, match="outside"):
            trial.collect("P01", folder)
        with pytest.raises(ValueError, match="outside"):
            trial.start_setup(folder)
    assert list(tmp_path.iterdir()) == []


def test_tool_and_slot_orders_are_balanced_across_twelve_people():
    orders = [trial.order(code) for code in trial.CODES]
    slot_orders = [tuple(slot for slot, _ in tasks[::2]) for tasks in orders]
    assert Counter(slot_orders) == {o: 2 for o in trial.ORDERS}
    assert Counter(o[0] for o in slot_orders) == {slot: 4 for slot in trial.SLOTS}
    for tasks in orders:
        assert len(tasks) == 6 and set(tasks) == {(s, t) for s in trial.SLOTS for t in ("krellbot", "competitor")}
        assert all(tasks[i][0] == tasks[i + 1][0] for i in (0, 2, 4))
    for slot in trial.SLOTS:
        firsts = [tasks[tasks.index((slot, "krellbot")) - 1] != (slot, "competitor") for tasks in orders]
        assert sum(firsts) == 6
        for position in range(3):
            met_there = [f for f, o in zip(firsts, slot_orders) if o[position] == slot]
            assert len(met_there) == 4 and sum(met_there) == 2
    # Krellbot's two waiting tasks share one screen; each comes first for half the people.
    assert sum(o.index("bot-for-kalshi") < o.index("homerun") for o in slot_orders) == 6


def test_the_guide_states_the_numbers_the_script_uses():
    text = " ".join((Path(__file__).parents[1] / "docs/n1/studies/competitive-trial.md").read_text("utf-8").split())
    assert f"under {trial.LIMIT_MS:,} ms" in text and f"counts as {trial.LIMIT_MS:,} ms" in text
    assert f"{trial.CODES[0]} to {trial.CODES[-1]}" in text and "twelve" in text and len(trial.CODES) == 12
    assert all(f"`{slot}`" in text for slot in trial.SLOTS) and "`Jesse` or `Freqtrade`" in text
    assert "at most 75% of the other tool's" in text


def test_the_script_uses_only_the_standard_library_and_runs_as_a_plain_script(tmp_path):
    source = Path(trial.__file__).read_text(encoding="utf-8")
    imported = {
        (node.module if isinstance(node, ast.ImportFrom) else alias.name).split(".")[0]
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.Import, ast.ImportFrom)) and getattr(node, "level", 0) == 0
        for alias in node.names
    }
    assert imported <= set(sys.stdlib_module_names) | {"comprehension"}
    done = subprocess.run(
        [sys.executable, trial.__file__, "report", str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (done.returncode, done.stdout) == (1, "")
    assert "No setup.json in" in done.stderr

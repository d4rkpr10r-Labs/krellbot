"""Both study timers wipe the moderator's grades off a real terminal before the participant's next task.

Every session here is made up and drives the scripts with synthetic answers. None is a study result.
"""

import io
import json
import os
import select
import subprocess
import sys
import types
from pathlib import Path

import pytest

from scripts import competitive_trial as trial
from scripts import comprehension as c09

ROOT = Path(__file__).parents[1]
CLEAR = "\x1b[H\x1b[2J\x1b[3J"
GRADE = "[yes/no]"
NEXT_TASK = "Press Enter to show the task and start the timer."
SAVE = "Type save only if they agree to keep this session."


def setup_folder(folder):
    setup = trial.template()
    setup["krellbot_build"] = "made-up build"
    for slot, entry in setup["slots"].items():
        name = entry["tool"] or "Freqtrade"
        entry.update(tool=name, version="made-up version", start=f"Open the {slot} run.", card=f"{slot} task")
        entry["key"] = ["made-up key"] * 3
    folder.mkdir(parents=True, exist_ok=True)
    (folder / trial.SETUP).write_text(json.dumps(setup), encoding="utf-8")
    return folder


KITS = {
    "comprehension": (c09, lambda folder: folder, len(c09.order("P01"))),
    "competitive": (trial, setup_folder, len(trial.order("P01"))),
}


def grades_seen_before(text, marker, wipe):
    """For each place the marker appears, whether a grade is still on screen there (since the last wipe)."""
    seen, at = [], text.find(marker)
    while at != -1:
        seen.append(GRADE in text[:at].rsplit(wipe, 1)[-1])
        at = text.find(marker, at + 1)
    return seen


def assert_no_grade_shows_with_the_next_task(text, tasks, wipe):
    assert grades_seen_before(text, NEXT_TASK, wipe) == [False] * tasks
    assert grades_seen_before(text, SAVE, wipe) == [False]
    assert text.count(wipe) == tasks
    assert text.count(GRADE) == 5 * tasks  # every grade was asked, and shown while it was typed


def replies(tasks):
    task = [
        (NEXT_TASK, ""),
        ("Press Enter at the first final answer", ""),
        ("not early by mistake? [yes/no] ", "yes"),
        ("nothing pressed for them? [yes/no] ", "no"),
        ("Part 1 fully correct by the answer key? [yes/no] ", "yes"),
        ("Part 2 fully correct by the answer key? [yes/no] ", "no"),
        ("Part 3 fully correct by the answer key? [yes/no] ", "yes"),
    ]
    return [("Type consent only if they agree.", "consent"), *task * tasks, (SAVE, "no")]


@pytest.mark.parametrize("kit", KITS)
def test_on_a_real_terminal_no_task_appears_below_an_earlier_grade(kit, tmp_path):
    pty = pytest.importorskip("pty")  # POSIX pseudo-terminal; Windows is covered by the fake below
    module, prepare, tasks = KITS[kit]
    folder = prepare(tmp_path / "study")
    env = {**os.environ, "KRELLBOT_HOME": str(tmp_path / "home"), "PYTHONDONTWRITEBYTECODE": "1"}
    master, slave = pty.openpty()
    process = subprocess.Popen(
        [sys.executable, module.__file__, "collect", "P01", str(folder)],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        cwd=ROOT,
        env=env,
    )
    os.close(slave)
    shown = b""
    try:
        position = 0
        for expected, reply in replies(tasks):
            while expected.encode() not in shown[position:]:
                ready, _, _ = select.select([master], [], [], 60)
                assert ready, f"no prompt {expected!r} after:\n{shown.decode(errors='replace')}"
                shown += os.read(master, 65536)
            position = shown.index(expected.encode(), position) + len(expected)
            os.write(master, reply.encode() + b"\n")  # typed only once its prompt is on screen
        assert process.wait(timeout=60) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(master)
    text = shown.decode("ascii").replace("\r\n", "\n")
    assert_no_grade_shows_with_the_next_task(text, tasks, CLEAR)
    # The terminal still echoes each grade as it is typed, so the moderator can see and correct it.
    assert text.count(f"{GRADE} yes\n") + text.count(f"{GRADE} no\n") == 5 * tasks
    assert not list(folder.glob("P01.json"))


class Stream(io.StringIO):
    def __init__(self, tty):
        super().__init__()
        self.tty = tty

    def isatty(self):
        return self.tty


def scripted(monkeypatch, *, stdin_tty, stdout_tty, tasks):
    """A terminal stand-in: each prompt and the moderator's echoed answer land on one shared screen."""
    screen = Stream(stdout_tty)
    monkeypatch.setattr(sys, "stdin", Stream(stdin_tty))
    monkeypatch.setattr(sys, "stdout", screen)
    answers = iter(replies(tasks))

    def typed(prompt=""):
        screen.write(prompt)
        expected, reply = next(answers)
        assert expected in prompt
        screen.write(reply + "\n")
        return reply

    monkeypatch.setattr("builtins.input", typed)
    monkeypatch.setattr(c09, "clock", lambda: 0)
    return screen


def windows(monkeypatch, screen, status):
    commands = []

    def system(command):
        commands.append(command)
        screen.write("<cls>")
        return status

    monkeypatch.setattr(c09, "os", types.SimpleNamespace(name="nt", system=system), raising=False)
    return commands


@pytest.mark.parametrize("kit", KITS)
def test_a_windows_console_is_cleared_with_cls_before_the_next_task(kit, monkeypatch, tmp_path):
    module, prepare, tasks = KITS[kit]
    folder = prepare(tmp_path / "study")
    screen = scripted(monkeypatch, stdin_tty=True, stdout_tty=True, tasks=tasks)
    commands = windows(monkeypatch, screen, 0)
    module.collect("P01", folder)
    assert commands == ["cls"] * tasks
    assert "\x1b" not in screen.getvalue()
    assert_no_grade_shows_with_the_next_task(screen.getvalue(), tasks, "<cls>")


def test_a_windows_console_that_cannot_clear_tells_the_moderator_before_the_next_task(monkeypatch, tmp_path):
    screen = scripted(monkeypatch, stdin_tty=True, stdout_tty=True, tasks=3)
    windows(monkeypatch, screen, 1)
    c09.collect("P01", tmp_path / "study")
    warning = "The screen was not cleared. Clear it before the next task.\n"
    for shown in screen.getvalue().split(NEXT_TASK)[1:]:
        assert shown.index(warning) > shown.rindex(GRADE)
    assert "\x1b" not in screen.getvalue()


@pytest.mark.parametrize("stdin_tty, stdout_tty", [(False, False), (True, False), (False, True)])
@pytest.mark.parametrize("kit", KITS)
def test_piped_or_redirected_sessions_print_nothing_new(kit, stdin_tty, stdout_tty, monkeypatch, tmp_path):
    module, prepare, tasks = KITS[kit]
    folder = prepare(tmp_path / "study")
    screen = scripted(monkeypatch, stdin_tty=stdin_tty, stdout_tty=stdout_tty, tasks=tasks)
    monkeypatch.setattr(c09, "os", types.SimpleNamespace(name="nt", system=pytest.fail), raising=False)
    module.collect("P01", folder)
    assert "\x1b" not in screen.getvalue() and "not cleared" not in screen.getvalue()
    assert grades_seen_before(screen.getvalue(), NEXT_TASK, CLEAR)[1:] == [True] * (tasks - 1)

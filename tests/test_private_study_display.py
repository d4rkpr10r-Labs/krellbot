"""Scripted display tests. No participant responses are used."""

import io
import sys

import pytest

from scripts import competitive_trial, comprehension

ENTER = "\x1b[?1049h"
LEAVE = "\x1b[?1049l"


class Terminal(io.StringIO):
    def isatty(self):
        return True


def terminal(monkeypatch, answers, term="xterm-256color"):
    monkeypatch.setenv("TERM", term)
    monkeypatch.delenv("WT_SESSION", raising=False)
    output = Terminal()
    monkeypatch.setattr(sys, "stdout", output)
    monkeypatch.setattr(sys, "stdin", Terminal())
    responses = iter(answers)

    def scripted(prompt):
        output.write(prompt)
        answer = next(responses)
        if isinstance(answer, BaseException):
            raise answer
        output.write(answer + "\n")
        return answer

    def hidden(prompt):
        output.write(prompt)
        answer = next(responses)
        if isinstance(answer, BaseException):
            raise answer
        output.write("\n")
        return answer

    monkeypatch.setattr("getpass.getpass", hidden)
    monkeypatch.setattr("builtins.input", scripted)
    return output


@pytest.mark.parametrize("kit", [comprehension, competitive_trial])
def test_next_prompt_never_shares_the_grade_buffer_and_time_stops_first(monkeypatch, tmp_path, kit):
    tasks = kit.order("P01")
    responses = ["consent"] + ["", "", "", "yes", "no", "yes", "yes"] * len(tasks) + ["save"]
    output = terminal(monkeypatch, responses)
    times = iter([0, 299_999_000_000] * len(tasks))

    def timer():
        assert output.getvalue().count(ENTER) == output.getvalue().count(LEAVE)
        assert not output.getvalue().endswith("Press Enter for private grading. \n")
        output.write("CLOCK")
        return next(times)

    monkeypatch.setattr(comprehension, "clock", timer)
    dest = tmp_path / "test.json"
    kit.collect("P01", dest)
    visible, *screens = output.getvalue().split(ENTER)
    assert len(screens) == len(tasks)
    for private in screens:
        grades, next_shared = private.split(LEAVE)
        assert "Unaided?" in grades and grades.count("fully correct?") == 3
        assert "CLOCK" not in grades
        assert grades.endswith("\x1b[2J\x1b[H")
        visible += next_shared
    assert "Unaided?" not in visible and "fully correct?" not in visible
    assert visible.count("CLOCK") == len(tasks) * 2
    assert visible.count("CLOCKTiming stopped.") == len(tasks)
    for task in tasks:
        assert kit.card(task) in visible
    row = comprehension.read(dest)
    comprehension.validate(row, version=kit.VERSION, sequence=kit.order)
    for item in row["attempts"]:
        assert item["unaided"] and item["elapsed_ms"] == 299_999
        assert item["parts"] == [False, True, True]


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt(), EOFError()])
def test_withdrawal_while_grading_restores_the_public_screen_and_writes_nothing(monkeypatch, tmp_path, interrupt):
    output = terminal(monkeypatch, ["consent", "", "", "", "yes", interrupt])
    ticks = iter([0, 1])
    monkeypatch.setattr(comprehension, "clock", lambda: next(ticks))
    with pytest.raises(type(interrupt)):
        comprehension.collect("P02", tmp_path / "test.json")
    assert output.getvalue().endswith("\x1b[2J\x1b[H" + LEAVE)
    assert not list(tmp_path.iterdir())


def test_basic_terminal_does_not_echo_grades_or_print_control_codes(monkeypatch):
    output = terminal(monkeypatch, ["", "", ""], term="dumb")
    answers = iter(["invalid", "yes", "yes", "no", "yes"])
    monkeypatch.setattr("getpass.getpass", lambda prompt: next(answers))
    ticks = iter([0, 1])
    monkeypatch.setattr(comprehension, "clock", lambda: next(ticks))
    result = comprehension.attempt("spot", "Synthetic task")
    assert result["elapsed_ms"] == 1 and result["parts"] == [True, False, True]
    assert "\x1b" not in output.getvalue() and "invalid" not in output.getvalue()


def test_unavailable_hidden_input_fails_before_ordinary_echo(monkeypatch):
    import getpass
    import warnings

    terminal(monkeypatch, ["", "", ""], term="dumb")
    ticks = iter([0, 1])
    monkeypatch.setattr(comprehension, "clock", lambda: next(ticks))

    def fallback(prompt):
        warnings.warn("would echo", getpass.GetPassWarning)
        pytest.fail("fallback echoed private input")

    monkeypatch.setattr(getpass, "getpass", fallback)
    with pytest.raises(ValueError, match="private"):
        comprehension.attempt("spot", "Synthetic task")


def test_redirected_output_cannot_disable_grade_privacy_for_a_human_terminal(monkeypatch):
    terminal(monkeypatch, ["", "", ""])
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    answers = iter(["no", "yes", "no", "yes"])
    monkeypatch.setattr("getpass.getpass", lambda prompt: next(answers))
    ticks = iter([0, 1])
    monkeypatch.setattr(comprehension, "clock", lambda: next(ticks))
    result = comprehension.attempt("spot", "Synthetic task")
    assert result["unaided"] is False and result["parts"] == [True, False, True]


def test_disabled_alternate_buffer_cannot_expose_yes_no_answers(monkeypatch):
    output = terminal(monkeypatch, ["", "", ""])
    answers = iter(["yes", "yes", "no", "yes"])
    monkeypatch.setattr("getpass.getpass", lambda prompt: next(answers))
    ticks = iter([0, 1])
    monkeypatch.setattr(comprehension, "clock", lambda: next(ticks))
    result = comprehension.attempt("spot", "Synthetic task")
    assert result["unaided"] and result["parts"] == [True, False, True]
    assert "yes\n" not in output.getvalue() and "no\n" not in output.getvalue()

"""The forward paper panel has its own plain words for every refusal code the forward paper route can answer."""

import json
import re
from pathlib import Path

from krellbot.api import grid

PANEL = Path(__file__).parents[1] / "frontend/src/features/strategies/ForwardAccount.tsx"
ENGINE = Path(__file__).parents[1] / "src/krellbot/application/forward.py"
LITERAL = r'"(?:[^"\\\n]|\\.)*"'


def _route_codes():
    """What the route can answer after the session gate: its request checks, the plan check and the engine's refusals.

    A start names no kind, so the plan check refuses as a grid, basket or margin plan, and reads as a grid's.
    """
    codes = {grid._NOT_FOUND[1], grid._INVALID_REQUEST[1], grid._TOO_LARGE[1], grid._FORWARD_COMMAND[1]}
    codes |= {grid._REFUSALS[kind][0][1] for kind in ("grid", "basket", "margin")}
    codes.add(grid._REFUSALS["grid"][1][1])
    return codes | set(grid._FORWARD_REFUSALS)


def _text(expression, constants):
    """One entry's whole words: string literals joined by `+` over any number of lines, or a constant's name."""
    expression = expression.strip().removesuffix(",").strip()
    if expression in constants:
        return constants[expression]
    assert re.fullmatch(rf"{LITERAL}(?:\s*\+\s*{LITERAL})*", expression), expression
    return "".join(json.loads(part) for part in re.findall(LITERAL, expression))


def _panel_words():
    source = PANEL.read_text(encoding="utf-8")
    declared = re.findall(rf"^const (\w+) = ({LITERAL});$", source, re.MULTILINE)
    constants = {name: json.loads(value) for name, value in declared}
    (table,) = re.findall(r"const REFUSALS: Record<string, string> = \{\n(.*?)\n\};", source, re.DOTALL)
    parts = re.split(r"^  (\w+): ", table, flags=re.MULTILINE)
    assert parts[0] == "", parts[0]
    return {code: _text(expression, constants) for code, expression in zip(parts[1::2], parts[2::2], strict=True)}


def test_every_engine_refusal_has_a_route_answer():
    raised = set(re.findall(r'Refusal\("(\w+)"\)', ENGINE.read_text(encoding="utf-8")))
    assert raised and raised <= set(grid._FORWARD_REFUSALS)


def test_the_panel_words_exactly_the_codes_the_route_can_answer():
    words = _panel_words()
    assert set(words) == _route_codes()
    # Read whole, every entry is one or more complete sentences, however many lines it takes.
    assert words["forward_history_full"].startswith("This bar would take the account past its size limits")
    assert words["recording_too_large"] == "Use at most 1 MiB in all. Send fewer bars."
    assert all(text.endswith(".") and "  " not in text for text in words.values()), words
    # Each in the panel's own words, never left to the route's message.
    route = {message for _, _, message in (grid._NOT_FOUND, grid._INVALID_REQUEST, grid._FORWARD_COMMAND)}
    route |= {message for _, message in grid._FORWARD_REFUSALS.values()}
    assert not set(words.values()) & route

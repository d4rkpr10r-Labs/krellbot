"""The maker account panel has its own plain words for every code the forward maker route can answer."""

import json
import re
from pathlib import Path

from krellbot.api import grid

PANEL = Path(__file__).parents[1] / "frontend/src/features/paper/MakerAccount.tsx"
ENGINE = Path(__file__).parents[1] / "src/krellbot/application/forward_maker.py"
LITERAL = r'"(?:[^"\\\n]|\\.)*"'


def _route_codes():
    """What the route can answer after the session gate: its two request checks and the engine's refusals."""
    return {grid._MAKER_REQUEST[1], grid._MAKER_TOO_LARGE[1]} | {code for _, code, _ in grid._MAKER_REFUSALS.values()}


def _text(expression, constants):
    """One entry's whole words: string literals joined by `+` over any number of lines, or a constant's name."""
    expression = expression.strip().removesuffix(",").strip()
    if expression in constants:
        return constants[expression]
    assert re.fullmatch(rf"{LITERAL}(?:\s*\+\s*{LITERAL})*", expression), expression
    return "".join(json.loads(part) for part in re.findall(LITERAL, expression))


def _panel_words():
    source = PANEL.read_text(encoding="utf-8")
    declared = re.findall(rf"^const (\w+) =\s*({LITERAL}(?:\s*\+\s*{LITERAL})*);$", source, re.MULTILINE)
    constants = {name: _text(value, {}) for name, value in declared}
    (table,) = re.findall(r"const REFUSALS: Record<string, string> = \{\n(.*?)\n\};", source, re.DOTALL)
    parts = re.split(r"^  (\w+): ", table, flags=re.MULTILINE)
    assert parts[0] == "", parts[0]
    return {code: _text(expression, constants) for code, expression in zip(parts[1::2], parts[2::2], strict=True)}


def test_every_refusal_the_maker_commands_raise_has_a_route_answer():
    raised = set(re.findall(r'Refusal\("(\w+)"\)', ENGINE.read_text(encoding="utf-8")))
    assert raised and raised <= set(grid._MAKER_REFUSALS)


def test_the_panel_words_exactly_the_codes_the_route_can_answer():
    words = _panel_words()
    assert set(words) == _route_codes()
    # Read whole, every entry is one or more complete sentences, however many lines it takes.
    assert words["maker_history_full"].startswith("This account has read its limit of 10,000 books")
    assert all(text.endswith(".") and "  " not in text for text in words.values()), words
    # Each in the panel's own words, never left to the route's message.
    route = {message for _, _, message in (grid._MAKER_REQUEST, grid._MAKER_TOO_LARGE)}
    route |= {message for _, _, message in grid._MAKER_REFUSALS.values()}
    assert not set(words.values()) & route

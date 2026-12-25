"""A disputed final clock withholds the score, hides no later check and ignores every host Decimal setting."""

from decimal import ROUND_DOWN, ROUND_UP, DefaultContext, Inexact, Rounded, Subnormal, localcontext

import pytest

from krellbot.application.cross_market_study import study
from tests.test_btc_events import DECISION, NOW, frame
from tests.test_cross_market_study import case, final, statuses, tape


def disputed(*after):
    """A final settled before the cutoff, then whatever comes after it."""
    return case(recording=tape(frame(NOW), frame(NOW + 1000), final(frame(NOW + 2000), settled=DECISION), *after))


def test_clean_later_final_cannot_restore_disputed_credit(tmp_path):
    row = study(tmp_path, [disputed(final(frame(NOW + 3000)))])["decisions"][0]
    assert (row["outcome"], row["target_yes"], row["effect"]) == ("disputed_clock", None, "unknown")
    # The disputed finals never reach the replay, so nothing settles.
    assert statuses(row, "spot") == ["waiting", "filled"]


@pytest.mark.parametrize(
    "change",
    [
        lambda row: row["market"].update(rules_primary="Other terms"),
        lambda row: row.update(captured_at_ms="later"),
        lambda row: row["market"].update(observed_at_ms=NOW + 4000),
    ],
)
def test_disputed_final_does_not_hide_a_later_changed_or_malformed_reading(tmp_path, change):
    later = final(frame(NOW + 3000))
    change(later)
    with pytest.raises(ValueError):
        study(tmp_path, [disputed(later)])


def test_study_ignores_host_defaults_and_the_callers_decimal_context(tmp_path, monkeypatch):
    # A six-place prior makes the blend 0.4666665, so the replay's six-place rounding is exercised.
    item = case(prior="0.333333")
    expected = study(tmp_path, [item])
    spot = expected["decisions"][0]
    assert spot["probabilities"]["spot"] == "0.4666665"
    assert spot["executions"]["spot"]["probability_yes"] == "0.466666"
    monkeypatch.setattr(DefaultContext, "Emin", 0)
    monkeypatch.setattr(DefaultContext, "rounding", ROUND_DOWN)
    monkeypatch.setitem(DefaultContext.traps, Subnormal, True)
    for rounding in (ROUND_UP, ROUND_DOWN):
        with localcontext() as context:
            context.prec, context.rounding = 2, rounding
            context.traps[Inexact] = context.traps[Rounded] = True
            assert study(tmp_path, [item]) == expected

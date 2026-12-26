"""A restored home is confirmed only from a comparison that covers every live run on the venue.

Confirming clears the restore's entries pause on each live run of the venue
and removes its restore hold (``run.restored_home.confirm``). A config that
does not read entry by entry (``live_gate._config_arms``) could hide a live
run from the comparison, and a venue with no live run has nothing to compare,
so neither can be confirmed: the person is told why, nothing is saved, and the
hold stays. Once the config reads again, the run is still held, so a stale
restored record never sells the person's own coins.

In-memory venues and an isolated home; ``PAPER_ONLY_RELEASE`` stays True in
source and the live release is simulated in-process (``live_capable_release``).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import test_restored_home_holds_live_entries_until_confirmed as restore

from krellbot import config as kb_config
from krellbot.application import live_gate
from krellbot.config import load_config

pytestmark = pytest.mark.usefixtures("live_capable_release", "home")

KRAKEN = restore.KRAKEN
KRAKEN_PAIR = restore.KRAKEN_PAIR
OWNED = restore.OWNED
UNREAD = (
    "Krellbot cannot read every run saved in this home, so it cannot compare each live run on Kraken with the exchange."
)
UNREAD_VIEW = (
    f"This home was restored from a backup. {UNREAD} The restore cannot be confirmed until Krellbot can read them "
    "all, and new live buys on Kraken wait until then."
)
NO_RUN = "No live run on Kraken is saved in this home, so there is nothing to compare with the exchange."
NO_RUN_VIEW = (
    f"This home was restored from a backup. {NO_RUN} The restore cannot be confirmed, and no live run can be armed "
    "on Kraken while it holds."
)
NOTHING_CONFIRMED = " Nothing was confirmed."


def _restored(tmp_path_factory, monkeypatch) -> Path:
    """A live run that holds OWNED, saved and restored into a new home; the restore's kill switch released."""
    source = restore._saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: restore._arm(d, venue=KRAKEN)],
        records=[restore._entry_record(venue=KRAKEN)],
    )
    restored = restore._restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    return restored


def _rewrite(config: Path, change) -> None:
    data = json.loads(config.read_text(encoding="utf-8"))
    change(data)
    config.write_text(json.dumps(data), encoding="utf-8")


def _unread_live_run(data: dict) -> None:
    data["armed"][0]["armed_at_ts"] = "later"  # a field this build cannot read: the run is kept, unread


def _unread_run_beside(data: dict) -> None:
    data["armed"].append(5)


DAMAGED = [
    pytest.param(lambda config: config.write_bytes(b"{not json"), 0, id="config not JSON"),
    pytest.param(lambda config: config.write_bytes(b'{"armed": 5}'), 0, id="its runs are not a list"),
    pytest.param(lambda config: _rewrite(config, _unread_live_run), 0, id="a live run this build cannot read"),
    pytest.param(lambda config: _rewrite(config, _unread_run_beside), 1, id="beside a run this build cannot read"),
]


@pytest.mark.parametrize("damage, rows", DAMAGED)
def test_a_restored_home_whose_runs_cannot_all_be_read_cannot_be_confirmed(damage, rows, tmp_path_factory, monkeypatch):
    restored = _restored(tmp_path_factory, monkeypatch)
    config = restored / "config.json"
    readable = config.read_bytes()
    damage(config)
    damaged = config.read_bytes()
    # The exchange agrees with each run Krellbot can read.
    exchange = restore._Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[restore._own_stop()])

    view = restore._compare(restored, KRAKEN, exchange)
    result = restore._confirm(restored, KRAKEN, exchange, token=view["confirm_token"])

    assert len(view["arms"]) == rows
    assert (view["can_confirm"], view["message"]) == (False, UNREAD_VIEW)
    assert (result.ok, result.code, result.message) == (False, "restore_not_compared", UNREAD + NOTHING_CONFIRMED)
    assert config.read_bytes() == damaged, "nothing was saved"
    assert restore._hold(restored, KRAKEN) is not None

    # Once the config reads again, the run is still held, paused, and compared before anything sells.
    config.write_bytes(readable)
    assert [a.entries_paused for a in load_config(restored).armed] == [True]
    restore._live(restored, monkeypatch, venue=KRAKEN)
    # After the save, the run's stop sold its position: the account holds 5 of the person's own coins.
    venue = restore._Exchange(pair=KRAKEN_PAIR, base=OWNED)
    assert restore._tick(restored, KRAKEN, venue, restore.EXIT) == 0
    assert venue.sent() == [], "the stale restored record never sells or re-places a stop"
    assert restore._held(restored, restore.EXIT) == [("unmatched", "restore_unmatched")]


@pytest.mark.parametrize(
    "runs",
    [
        pytest.param(None, id="no config file"),
        pytest.param(b'{"armed": []}', id="no run"),
        pytest.param("paper", id="the run made a paper run"),
    ],
)
def test_a_held_venue_with_no_live_run_cannot_be_confirmed(runs, tmp_path_factory, monkeypatch):
    restored = _restored(tmp_path_factory, monkeypatch)
    config = restored / "config.json"
    if runs is None:
        config.unlink()
    elif runs == "paper":
        _rewrite(config, lambda data: data["armed"][0].update(mode="paper"))
    else:
        config.write_bytes(runs)
    exchange = restore._Exchange(pair=KRAKEN_PAIR)

    view = restore._compare(restored, KRAKEN, exchange)
    result = restore._confirm(restored, KRAKEN, exchange, token=view["confirm_token"])

    assert view["arms"] == []
    assert (view["can_confirm"], view["message"]) == (False, NO_RUN_VIEW)
    assert (result.ok, result.code, result.message) == (False, "restore_not_compared", NO_RUN + NOTHING_CONFIRMED)
    assert restore._hold(restored, KRAKEN) is not None
    restore._live(restored, monkeypatch, venue=KRAKEN)
    refused = live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_RESTORE_UNCONFIRMED), "no live run can be armed"


def test_confirm_saves_nothing_when_the_runs_stop_reading_while_it_saves(tmp_path_factory, monkeypatch):
    restored = _restored(tmp_path_factory, monkeypatch)
    exchange = restore._Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[restore._own_stop()])
    view = restore._compare(restored, KRAKEN, exchange)
    assert view["can_confirm"] is True, "the exchange agrees with the one live run"
    config = restored / "config.json"
    transaction = kb_config._paper_command_transaction

    def changed_meanwhile(home):
        _rewrite(config, _unread_run_beside)
        return transaction(home)

    with monkeypatch.context() as changing:
        changing.setattr(kb_config, "_paper_command_transaction", changed_meanwhile)
        result = restore._confirm(restored, KRAKEN, exchange, token=view["confirm_token"])

    assert (result.ok, result.code, result.message) == (False, "restore_not_compared", UNREAD + NOTHING_CONFIRMED)
    assert restore._hold(restored, KRAKEN) is not None
    assert [a.entries_paused for a in load_config(restored).armed] == [True], "nothing was saved"
    assert load_config(restored).unread == [5]

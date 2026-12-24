"""A newly recorded price reference and reconciliation hold can explain a later replay."""

import os
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config, journal
from krellbot.execution.obligations import ObligationsView
from krellbot.storage import paper_tick_evidence
from tests.test_comparison_attribution import _read
from tests.test_paper_vs_replay_attribution import (
    HEADER,
    J10_BARS,
    J10_ROWS,
    _arm_eth,
    _eth_engine_run,
    _flat_until_entry,
    _journal,
    _store_dataset,
    _tick_engine,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def _record(home: Path, index: int) -> dict:
    tick = next(
        tick
        for tick in journal.read_records_lenient(home)
        if tick["kind"] == "tick" and tick["bar_ts"] == J10_BARS[index]
    )
    (armed,) = config.load_config(home).armed
    return {**tick["detail"], **paper_tick_evidence.read(home, tick, armed.pack_sha256)}


def test_ticks_preserve_entry_and_sale_references_apart_from_simulated_prices(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    body = _read(home)
    assert body["comparison"]["first_divergence"]["index"] == 10
    for index in (4, 19):
        record = _record(home, index)
        assert record["reconcile_blocked"] is False
        reference = record["modeled_px"]
        assert Decimal(reference) == Decimal(J10_ROWS[index].split(",")[4])
        view = body["bars"][index]["paper"]
        assert view["modeled_px"] == reference
        assert view["reconcile_blocked"] is False
        assert view["fill"]["price"] != reference
    assert _record(home, 6).get("modeled_px") is None
    assert body["bars"][6]["paper"]["modeled_px"] is None


def test_actual_reconciliation_hold_is_named_even_after_the_obligation_clears(home: Path, monkeypatch) -> None:
    _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    for i in range(4):
        _tick_engine(home, "coinbase", HEADER, J10_ROWS[: i + 1])
    with monkeypatch.context() as patch:
        patch.setattr(ObligationsView, "blocks_entries", lambda self, *, venue, mode: mode == "paper")
        _tick_engine(home, "coinbase", HEADER, J10_ROWS[:5])
    record = _record(home, 4)
    assert record["reconcile_blocked"] is True
    assert record["entry_qty"] == "0" and not record["entry_coid"]
    bar = _read(home)["bars"][4]
    assert bar["class"] == "signal_gated"
    assert bar["gate"]["code"] == "reconciliation"
    assert bar["gate"]["journaled"] == "reconcile_blocked"
    assert bar["paper"]["reconcile_blocked"] is True
    assert bar["paper"]["modeled_px"] is None
    assert bar["attribution"]["gate"] == "different"


@pytest.mark.parametrize(
    "fields",
    [{}, {"reconcile_blocked": "yes", "modeled_px": "NaN"}, {"reconcile_blocked": True, "modeled_px": "3000"}],
)
def test_missing_and_malformed_historical_evidence_remains_unknown(home: Path, fields: dict) -> None:
    arm = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(arm, **fields))
    bar = _read(home)["bars"][4]
    assert bar["class"] == "unknown"
    assert bar["paper"]["reconcile_blocked"] is None
    assert bar["paper"]["modeled_px"] is None


def test_journal_is_unchanged_and_tampered_sidecars_stay_unknown(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    ticks = [row for row in journal.read_records_lenient(home) if row["kind"] == "tick"]
    assert all({"modeled_px", "reconcile_blocked"}.isdisjoint(tick["detail"]) for tick in ticks)
    files = list((home / "evidence" / "paper-ticks-v1").glob("*.json"))
    assert len(files) == len(ticks) == 24
    for path in files:
        path.write_bytes(path.read_bytes().replace(b'"reconcile_blocked":false', b'"reconcile_blocked":true'))
    bar = _read(home)["bars"][4]
    assert bar["paper"]["reconcile_blocked"] is None
    assert bar["paper"]["modeled_px"] is None


def test_sidecar_write_failure_cannot_change_a_tick(home: Path) -> None:
    (home / "evidence").write_text("not a directory", encoding="utf-8")
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    result = _read(home)
    assert result["counts"]["match"] == 23
    assert result["bars"][4]["paper"]["modeled_px"] is None


def test_references_are_found_whether_or_not_the_fill_model_sidecar_is_readable(home: Path) -> None:
    """The reader re-adds ``fill_model`` last and only when its sidecar verifies. The evidence key ignores both."""
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    with_model = _record(home, 4)
    assert "fill_model" in with_model
    for path in (home / "paper-fill-models").rglob("*"):
        if path.is_file():
            path.unlink()
    without_model = _record(home, 4)
    assert "fill_model" not in without_model
    assert {key: without_model[key] for key in ("reconcile_blocked", "modeled_px")} == {
        key: with_model[key] for key in ("reconcile_blocked", "modeled_px")
    }
    assert without_model["modeled_px"] is not None


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="this platform has no FIFOs")
def test_a_named_pipe_in_place_of_a_sidecar_is_unknown_and_never_waited_on(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    for path in (home / "evidence" / "paper-ticks-v1").glob("*.json"):
        path.unlink()
        os.mkfifo(path)
    bar = _read(home)["bars"][4]
    assert bar["paper"]["reconcile_blocked"] is None
    assert bar["paper"]["modeled_px"] is None

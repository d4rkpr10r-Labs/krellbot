"""Bound file opens across the two halves of a forecast comparison."""

import sqlite3

import pytest

from krellbot.application.forecast_scores import baseline, bind_benchmarks
from krellbot.application.observation_store import ObservationStore
from tests.test_forecast_split import event
from tests.test_observation_capture import NOW, sample


def test_split_reuses_and_releases_one_reader_after_schema_check(tmp_path, monkeypatch):
    store = ObservationStore(tmp_path)
    row = {**event("KX-0", NOW + 1000, NOW + 70_000), "as_of_ms": NOW + 500, "event_ticker": "KXTEST-26DEC"}
    store.append(
        "kalshi",
        "KX-0",
        sample=sample("KX-0", NOW),
        observed_ms=NOW,
        next_due_ms=NOW + 1,
        expires_ms=None,
        rules_digest=None,
    )
    expected = baseline(store, row)
    assert expected and expected["captured_at_ms"] == NOW
    split = {"train": [row.copy() for _ in range(32)], "test": [dict(row, as_of_ms=NOW - 1)]}
    readers = []
    connect = ObservationStore._connect

    def observe(self, *, read_only=False):
        assert read_only
        db = connect(self, read_only=read_only)
        readers.append(db)
        return db

    monkeypatch.setattr(ObservationStore, "_connect", observe)
    bind_benchmarks(tmp_path, split)
    assert all(r["baseline"] == expected for r in split["train"])
    assert split["test"][0]["baseline"] is None
    for reader in readers:
        with pytest.raises(sqlite3.ProgrammingError):
            reader.execute("SELECT 1")
    assert len(readers) <= 2


def test_missing_archive_stays_absent(tmp_path):
    split = {"train": [{}], "test": [{}]}
    bind_benchmarks(tmp_path, split)
    assert split == {"train": [{"baseline": None}], "test": [{"baseline": None}]}
    assert not ObservationStore.exists(tmp_path)

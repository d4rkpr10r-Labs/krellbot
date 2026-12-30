"""A refused store update leaves a local explanation without retaining the reply."""

import json

import pytest

from krellbot import journal
from tests import test_catalogue_serves_verified_cache_when_store_down as store_api

trusted = store_api.trusted


@pytest.mark.parametrize("cached", [False, True])
def test_operations_records_only_the_refusal_and_fallback(tmp_path, monkeypatch, trusted, cached):
    home = tmp_path / "workstation"
    other = tmp_path / "unrelated"
    monkeypatch.setenv("KRELLBOT_HOME", str(other))
    store = store_api._FakeStore(None)
    app, headers = store_api._app_with(home, store)
    if cached:
        store_api._keep_a_verified_copy(app, headers, store, trusted)
    before = store_api._snapshot(store_api._kept_files(home))
    store.answer = {"payload": "private reply", "sig": "invalid signature"}
    status, body = store_api._get(app, headers)
    if cached:
        assert status == 200 and body["stale"] and body["catalogue_version"] == "1"
    else:
        assert (status, body) == (502, {"detail": "catalogue signature rejected"})
    assert store_api._snapshot(store_api._kept_files(home)) == before
    assert journal.read_records_lenient(other) == []
    [row] = journal.browse(home, tail=10)
    assert row["kind"] == "catalogue"
    assert row["detail"] == {"code": "catalogue_update_rejected", "kept_copy": cached}
    assert row["summary"] == (
        "Catalogue update rejected. Showing the last verified list."
        if cached
        else "Catalogue update rejected. No verified list is available."
    )
    assert "private reply" not in json.dumps(row)
    assert "invalid signature" not in json.dumps(row)


def test_an_outage_is_not_a_rejected_update(home):
    app, headers = store_api._app_with(home, store_api._FakeStore(TimeoutError()))
    assert store_api._get(app, headers) == (502, {"detail": "catalogue unreachable"})
    assert not journal.read_records_lenient(home)


def test_journal_failure_cannot_hide_a_rejection(home, caplog):
    app, headers = store_api._app_with(home, store_api._FakeStore({"payload": "private reply", "sig": "bad"}))
    directory = home / "journal"
    if directory.is_dir():
        directory.rmdir()
    directory.write_text("occupied")
    assert store_api._get(app, headers) == (502, {"detail": "catalogue signature rejected"})
    assert "Could not record catalogue rejection" in caplog.text
    assert "private reply" not in caplog.text
    assert directory.read_text() == "occupied"


@pytest.mark.parametrize("extra", [{}, {"kept_copy": "false"}, {"kept_copy": 0}])
def test_incomplete_refusal_record_makes_no_claim_about_the_saved_copy(extra):
    record = {"kind": "catalogue", "detail": {"code": "catalogue_update_rejected", **extra}}
    assert journal.summarize_record(record) == "Catalogue update rejected."

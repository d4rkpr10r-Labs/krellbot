"""The fleet row names the library revision an armed run uses, by exact bytes.

``GET /api/v1/paper/fleet`` rows carry ``revision_id``: the saved library
revision whose stored bytes the armed record armed, or ``null``. A revision's
id is the sha256 of its stored canonical bytes, and the armed record keeps the
sha256 of the file it armed, so the two are equal only for exactly that
revision's bytes.

- A revision armed from the library is named.
- A different file with the same pack id, armed by path, is not, even while
  an older revision of that strategy is the only ``deployed`` one.
- The same bytes armed from a copy elsewhere are that revision, while the
  copy still holds them. The tick reads the armed file again each time
  without checking its digest, so a copy edited, or removed, after arming
  is not named.
- A stored revision whose bytes no longer hash to its id is not named.
- An armed record whose hash isn't a sha256 is never looked up.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from krellbot import config as kb_config
from krellbot.api.app import _fleet_revision_id
from krellbot.application.strategy import StrategyDraftService
from tests.test_fleet_armed_list import (
    _arm,
    _bootstrap_session_cookie,
    _get_fleet,
    _read_json,
    _session_headers,
    _write_pack,
)
from tests.test_ns06_api import _build_app

VENUE = "kraken"
PAIR = "SUIUSD"


def _pack(*, pack_id: str = "trend-follow", sma_len: int = 20) -> dict:
    return {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": pack_id,
        "author": "krellbot fleet revision tests",
        "timeframe": "1h",
        "indicators": {"sma": {"fn": "sma", "src": "close", "len": sma_len}},
        "entry": ["close", ">", "sma"],
        "exit": ["close", "<", "sma"],
        "risk": {"max_account_pct": 25, "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": VENUE, "pair": PAIR}],
    }


def _saved_revision(home: Path, pack: dict) -> str:
    service = StrategyDraftService(home=home)
    revision_id = service.create(pack)["revision_id"]
    service.validate(revision_id)
    return revision_id


def _fleet_rows(home: Path) -> list[dict]:
    token = f"boot-fleet-revision-{home.name}"
    app = _build_app(home, bootstrap_token=token)
    session_value = _bootstrap_session_cookie(app, token)
    status, _h, body, _c = _get_fleet(app, headers=_session_headers(session_value))
    assert status == 200, (status, body)
    return _read_json(body)["deployments"]


def test_a_revision_armed_from_the_library_is_named(home: Path) -> None:
    revision_id = _saved_revision(home, _pack())
    path, _pack_body = StrategyDraftService(home=home).pack_for_arm(revision_id)
    _arm(home, path, venue=VENUE, pair=PAIR)

    rows = _fleet_rows(home)

    assert [row["revision_id"] for row in rows] == [revision_id], rows


def test_another_file_with_the_same_pack_id_is_not_the_deployed_revision(home: Path) -> None:
    service = StrategyDraftService(home=home)
    deployed = _saved_revision(home, _pack(sma_len=20))
    service.mark_deployed(deployed)
    other = _write_pack(home, pack_id="trend-follow", venue=VENUE, pair=PAIR)
    _arm(home, other, venue=VENUE, pair=PAIR)

    rows = _fleet_rows(home)

    assert [(row["pack_id"], row["revision_id"]) for row in rows] == [("trend-follow", None)], rows
    owned = {summary["revision_id"]: summary["state"] for summary in service.list_owned_summaries()}
    assert owned == {deployed: "deployed"}, owned


def test_the_same_bytes_armed_from_a_copy_are_that_revision(home: Path) -> None:
    service = StrategyDraftService(home=home)
    revision_id = _saved_revision(home, _pack())
    copy = home / "packs" / "copied.json"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(service.canonical_bytes(revision_id))
    _arm(home, copy, venue=VENUE, pair=PAIR)

    rows = _fleet_rows(home)

    assert [row["revision_id"] for row in rows] == [revision_id], rows


def test_an_armed_copy_edited_after_arming_is_not_the_revision(home: Path) -> None:
    service = StrategyDraftService(home=home)
    revision_id = _saved_revision(home, _pack())
    copy = home / "packs" / "copied.json"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(service.canonical_bytes(revision_id))
    _arm(home, copy, venue=VENUE, pair=PAIR)
    copy.write_text(json.dumps(_pack(sma_len=50)), encoding="utf-8")

    rows = _fleet_rows(home)

    assert [row["revision_id"] for row in rows] == [None], rows
    assert service.canonical_bytes(revision_id) != copy.read_bytes()
    assert StrategyDraftService(home=home).exists(revision_id)


def test_an_armed_copy_removed_after_arming_is_not_the_revision(home: Path) -> None:
    service = StrategyDraftService(home=home)
    revision_id = _saved_revision(home, _pack())
    copy = home / "packs" / "copied.json"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(service.canonical_bytes(revision_id))
    _arm(home, copy, venue=VENUE, pair=PAIR)
    copy.unlink()

    rows = _fleet_rows(home)

    assert [row["revision_id"] for row in rows] == [None], rows


def test_a_stored_revision_whose_bytes_changed_is_not_named(home: Path) -> None:
    service = StrategyDraftService(home=home)
    revision_id = _saved_revision(home, _pack())
    path, _pack_body = service.pack_for_arm(revision_id)
    _arm(home, path, venue=VENUE, pair=PAIR)
    path.write_text(json.dumps(_pack(sma_len=50)), encoding="utf-8")

    rows = _fleet_rows(home)

    assert [row["revision_id"] for row in rows] == [None], rows


def test_an_armed_hash_that_is_not_a_sha256_is_never_looked_up(home: Path) -> None:
    revision_id = _saved_revision(home, _pack())

    for sha in ("", "../../config", revision_id.upper(), revision_id + "0", "g" * 64):
        record = kb_config.ArmedPack(
            pack_path=str(home / "packs" / "any.json"),
            pack_sha256=sha,
            pack_id="trend-follow",
            pack_version="1.0.0",
            venue=VENUE,
            pair=PAIR,
            cap=Decimal(25),
            stop=Decimal(5),
            mode="paper",
            starting_cash=Decimal(1000),
            requires_license=False,
            armed_at_ts=0,
        )
        assert _fleet_revision_id(home, record) is None, sha

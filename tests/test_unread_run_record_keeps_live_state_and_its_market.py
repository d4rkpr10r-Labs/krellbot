"""M46.K18. An unread arm is not evidence of spare capacity."""

import json
from decimal import Decimal

import pytest
from test_ns14_reservations import _write_pack

from krellbot import config, run
from krellbot.execution.reservations import would_over_reserve
from krellbot.storage import live_marker

MARKET = {"venue": "kraken", "pair": "SUIUSD"}
UNREAD = {**MARKET, "armed_at_ts": "soon"}
PAPER = {**MARKET, "mode": "paper", "starting_cash": "100", "cap": "60"}


def _store(home, entry):
    path = config.config_path(home)
    path.write_text(json.dumps({"armed": [entry]}), encoding="utf-8")
    return path.read_bytes()


@pytest.mark.parametrize("mode", ["paper", "live"])
def test_duplicate_refusal_precedes_sizing_and_live_gate(tmp_path, mode, capsys, monkeypatch):
    before = _store(tmp_path, UNREAD)
    pack = _write_pack(tmp_path, pack_id="unread-market")
    monkeypatch.setattr(run.live_gate, "check_live_send", lambda *a, **kw: pytest.fail("reached live gate"))
    assert run.arm_pack(pack, home=tmp_path, venue="kraken", mode=mode, paper_balance=Decimal(100)) == 1
    assert "already armed: kraken SUIUSD" in capsys.readouterr().out
    assert config.config_path(tmp_path).read_bytes() == before


@pytest.mark.parametrize("stale", [True, False])
def test_save_refuses_before_numbering(tmp_path, stale):
    empty = config.load_config(tmp_path)
    before = _store(tmp_path, UNREAD)
    cfg = empty if stale else config.load_config(tmp_path)
    cfg.armed.append(
        config.ArmedPack(
            **MARKET,
            pack_id="new",
            pack_version="1",
            pack_path="",
            pack_sha256="",
            cap=Decimal(10),
            stop=Decimal(1),
            mode="paper",
            starting_cash=Decimal(100),
            requires_license=False,
            armed_at_ts=1,
            arm_id=config.NEW_ARM_ID,
        )
    )
    with pytest.raises(config.ConfigConflict, match="kraken SUIUSD"):
        config.save_config(tmp_path, cfg)
    assert config.config_path(tmp_path).read_bytes() == before
    assert not (tmp_path / config.ARM_COUNT_FILENAME).exists()


@pytest.mark.parametrize(
    "entry,keep",
    [
        (None, True),
        (UNREAD, True),
        ({**UNREAD, "mode": "live"}, True),
        ({**UNREAD, "venue": None}, True),
        ({**UNREAD, "venue": " "}, True),
        ({**UNREAD, "venue": "coinbase"}, False),
        ({**UNREAD, "mode": "paper"}, False),
        (PAPER, False),
    ],
)
def test_settle_only_releases_a_provably_free_venue(tmp_path, entry, keep, monkeypatch):
    _store(tmp_path, entry)
    marker = live_marker.Marker("1.0.0", {"kraken": (live_marker.REASON_ARM,)})
    settled = []
    monkeypatch.setattr(live_marker, "read_marker", lambda home: marker)
    monkeypatch.setattr(live_marker, "settle", lambda home, venue, reasons: settled.append((venue, reasons)))
    run._settle_live_state(tmp_path, "kraken")
    assert settled == [("kraken", {live_marker.REASON_ARM} if keep else set())]


@pytest.mark.parametrize(
    "entry",
    [
        UNREAD,
        None,
        {**UNREAD, "mode": "paper", "starting_cash": None},
        *({**PAPER, key: value} for key in ("cap", "starting_cash") for value in ("NaN", "Infinity", "-1", "bad")),
    ],
)
def test_uncertain_reservation_refuses_added_exposure_without_mutation(tmp_path, entry):
    before = _store(tmp_path, entry)
    assert would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal(1))
    assert config.config_path(tmp_path).read_bytes() == before


def test_pool_boundary_and_live_exclusion(tmp_path):
    _store(tmp_path, PAPER)
    assert not would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal(40))
    assert would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal("40.01"))
    _store(tmp_path, {**UNREAD, "mode": "live"})
    assert not would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal(100))


@pytest.mark.parametrize("value", ["-1", "NaN", "sNaN", "Infinity"])
def test_invalid_proposal_is_refused_even_on_an_empty_home(tmp_path, value):
    assert would_over_reserve(tmp_path, new_starting_cash=Decimal(value), new_cap=Decimal(10))
    assert would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal(value))


def test_other_market_can_still_be_paused_and_removed(tmp_path):
    path = config.config_path(tmp_path)
    path.write_text(json.dumps({"armed": [UNREAD, {**PAPER, "pair": "ETHUSD"}]}), encoding="utf-8")
    cfg = config.load_config(tmp_path)
    cfg.armed[0].entries_paused = True
    config.save_config(tmp_path, cfg)
    saved = config.load_config(tmp_path)
    assert saved.armed[0].entries_paused
    assert saved.unread == [UNREAD]
    saved.armed.clear()
    config.save_config(tmp_path, saved)
    assert json.loads(path.read_text(encoding="utf-8"))["armed"] == [UNREAD]


def test_replacing_loaded_run_keeps_concurrent_other_market(tmp_path):
    from dataclasses import replace

    _store(tmp_path, PAPER)
    update = config.load_config(tmp_path)
    update.armed[0] = replace(update.armed[0], pack_version="2", stored=None, arm_id=config.NEW_ARM_ID)
    path = config.config_path(tmp_path)
    other = {**PAPER, "venue": "coinbase", "pair": "ETH-USD"}
    path.write_text(json.dumps({"armed": [PAPER, other]}), encoding="utf-8")
    config.save_config(tmp_path, update)
    saved = config.load_config(tmp_path)
    assert saved.armed[0].pack_version == "2"
    assert saved.armed[0].arm_id != config.NEW_ARM_ID
    assert json.loads(path.read_text(encoding="utf-8"))["armed"][1] == other


@pytest.mark.parametrize("venue", ["Kraken", "krkaen", "kraken "])
def test_unread_live_record_with_unknown_venue_keeps_marker(tmp_path, venue):
    _store(tmp_path, {**UNREAD, "venue": venue, "mode": "live"})
    assert run._may_have_live_arm(tmp_path, "kraken")


def test_paper_service_names_the_market_reserved_by_an_unread_live_run(tmp_path):
    from krellbot.application.paper import PaperService

    before = _store(tmp_path, {**UNREAD, "mode": "live"})
    pack = _write_pack(tmp_path, pack_id="reserved-market")
    result = PaperService(tmp_path).arm(pack, venue="kraken", mode="paper", paper_balance=Decimal(100))
    assert not result.ok
    assert result.code == "already_armed"
    assert config.config_path(tmp_path).read_bytes() == before


@pytest.mark.parametrize("venue", ["hyperliquid", "hollaex"])
def test_public_paper_market_is_a_known_other_venue(tmp_path, venue):
    _store(tmp_path, {**UNREAD, "venue": venue, "mode": "paper"})
    assert not run._may_have_live_arm(tmp_path, "kraken")


@pytest.mark.parametrize("raw", ["{", '{"armed": {}}'])
def test_corrupt_config_cannot_free_a_market_or_cash(tmp_path, raw):
    config.config_path(tmp_path).write_text(raw, encoding="utf-8")
    assert run._may_have_live_arm(tmp_path, "kraken")
    assert would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal(1))
    assert config.config_path(tmp_path).read_text(encoding="utf-8") == raw


def test_config_load_error_keeps_marker_and_holds_cash(tmp_path, monkeypatch):
    def failed_load(_home):
        raise OSError("unreadable")

    monkeypatch.setattr(config, "load_config", failed_load)
    assert run._may_have_live_arm(tmp_path, "kraken")
    assert would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal(1))


def test_readable_live_cash_is_excluded_from_the_paper_pool(tmp_path):
    _store(tmp_path, {**PAPER, "mode": "live", "starting_cash": "1000"})
    assert not would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal(100))
    assert would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal(101))


def test_unread_market_matches_both_exchange_and_pair(tmp_path):
    _store(tmp_path, UNREAD)
    cfg = config.load_config(tmp_path)
    assert config.unread_market(cfg, "kraken", "SUIUSD")
    assert not config.unread_market(cfg, "kraken", "ETHUSD")
    assert not config.unread_market(cfg, "coinbase", "SUIUSD")


@pytest.mark.parametrize("mode", [{"mode": "paper"}, {}])
@pytest.mark.parametrize("pair", ["SUIUSD", "ETHUSD"])
def test_unread_paper_record_names_only_the_market_it_holds(tmp_path, mode, pair):
    from krellbot.application.paper import PaperService

    before = _store(tmp_path, {**UNREAD, **mode})
    pack = _write_pack(tmp_path, pack_id="unread-market", pair=pair)
    result = PaperService(tmp_path).arm(pack, venue="kraken", mode="paper", paper_balance=Decimal(100))
    assert not result.ok
    assert result.code == ("already_armed" if pair == "SUIUSD" else "over_reserved")
    if pair == "SUIUSD":
        assert "kraken SUIUSD" in result.message
    assert result.revision_before == result.revision_after
    assert config.config_path(tmp_path).read_bytes() == before


@pytest.mark.parametrize(
    "legacy",
    [
        {"mode": "paper"},
        {"mode": "paper", "starting_cash": None},
        {"mode": "legacy", "starting_cash": "5000", "cap": "10"},
    ],
)
def test_readable_legacy_run_neither_blocks_nor_inflates_the_pool(tmp_path, legacy):
    from krellbot.execution.reservations import paper_account_cash, reserved_cash

    path = config.config_path(tmp_path)
    path.write_text(json.dumps({"armed": [PAPER, {"venue": "kraken", "pair": "ETHUSD", **legacy}]}), encoding="utf-8")
    before = path.read_bytes()
    assert paper_account_cash(tmp_path) == 100
    assert reserved_cash(tmp_path) == 60
    assert not would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal(40))
    assert would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal("40.01"))
    assert path.read_bytes() == before


def test_legacy_missing_cash_does_not_hide_nonfinite_paper_cap(tmp_path):
    _store(tmp_path, {**PAPER, "starting_cash": None, "cap": "NaN"})
    assert would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal(1))


def test_unvalidated_market_cannot_displace_cash_refusal(tmp_path):
    from krellbot.application.paper import PaperService

    before = _store(tmp_path, UNREAD)
    pack = _write_pack(tmp_path, pack_id="invalid-market")
    data = json.loads(pack.read_text(encoding="utf-8"))
    data["markets"] = [None]
    pack.write_text(json.dumps(data), encoding="utf-8")
    result = PaperService(tmp_path).arm(pack, venue="kraken", mode="paper", paper_balance=Decimal(100))
    assert not result.ok and result.code == "over_reserved"
    assert config.config_path(tmp_path).read_bytes() == before


@pytest.mark.parametrize("mode", ["paper", "live"])
def test_stale_save_preserves_an_unread_market_and_its_reservation_scope(tmp_path, mode, live_capable_release):
    from krellbot.application.paper import PaperService

    # Exercise the on-disk marker in a simulated live-capable build, without a venue adapter.
    live_marker.raise_marker(tmp_path, "kraken", {live_marker.REASON_ARM})
    healthy = {**PAPER, "pair": "ETHUSD"}
    _store(tmp_path, healthy)
    stale = config.load_config(tmp_path)
    stale.armed[0].entries_paused = True

    # Another writer records an arm after the editor read its snapshot.
    unread = {**UNREAD, "mode": mode, "operator_note": "preserve this field"}
    path = config.config_path(tmp_path)
    path.write_text(json.dumps({"armed": [healthy, unread]}), encoding="utf-8")
    config.save_config(tmp_path, stale)
    saved = config.load_config(tmp_path)
    assert saved.unread == [unread]
    assert [(arm.pair, arm.entries_paused) for arm in saved.armed] == [("ETHUSD", True)]
    before = path.read_bytes()

    pack = _write_pack(tmp_path, pack_id="reserved-market")
    result = PaperService(tmp_path).arm(pack, venue="kraken", mode="paper", paper_balance=Decimal(100))
    assert not result.ok
    assert result.code == "already_armed"
    assert result.revision_before == result.revision_after
    assert would_over_reserve(tmp_path, new_starting_cash=Decimal(100), new_cap=Decimal(40)) == (mode == "paper")

    run._settle_live_state(tmp_path, "kraken")
    marker = live_marker.read_marker(tmp_path)
    if mode == "live":
        assert isinstance(marker, live_marker.Marker)
        assert marker.venues == {"kraken": (live_marker.REASON_ARM,)}
    else:
        assert marker is None
    assert path.read_bytes() == before

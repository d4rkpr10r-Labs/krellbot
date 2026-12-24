"""Exchange-level mode exclusion at arm time, with local fixtures only."""

import json
from decimal import Decimal

import pytest
from fakes.live_grant import write_grant
from test_web_live_arm import PAIR, VENUE, _bootstrap, _build_app, _live_arm_payload, _post_json, _write_pack

from krellbot import cli, config, run
from krellbot.application.paper import PaperService


def _seed(home, mode, venue=VENUE, pair="ETHUSD"):
    entry = {
        "pack_id": "existing",
        "venue": venue,
        "pair": pair,
        "mode": mode,
        "starting_cash": "1000",
        "cap": "10",
        "armed_at_ts": 1,
    }
    path = config.config_path(home)
    path.write_text(json.dumps({"armed": [entry]}), encoding="utf-8")
    return path.read_bytes()


@pytest.mark.parametrize("pair", [PAIR, "ETHUSD"])
def test_paper_refusal_names_live_run_without_changing_revision(home, pair):
    before = _seed(home, "live", pair=pair)
    result = PaperService(home=home).arm(_write_pack(home), venue=VENUE, mode="paper", paper_balance=Decimal(1000))
    assert not result.ok and result.code == "already_armed"
    assert result.revision_after == result.revision_before
    assert f"Stop the live run existing on kraken {pair}" in result.message
    assert config.config_path(home).read_bytes() == before


def test_live_engine_refuses_before_key_access(home, monkeypatch, capsys):
    before = _seed(home, "paper")
    monkeypatch.setattr(run.live_gate, "check_live_send", lambda *a, **kw: pytest.fail("reached live gate"))
    assert run.arm_pack(_write_pack(home), home=home, mode="live", venue=VENUE) == 1
    assert "Stop the paper run existing on kraken ETHUSD" in capsys.readouterr().out
    assert config.config_path(home).read_bytes() == before


def test_web_names_the_conflicting_run_before_probing_keys(home, live_capable_release, monkeypatch):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=VENUE, pair=PAIR)
    before = _seed(home, "paper")
    app = _build_app(home)
    monkeypatch.setattr("krellbot.api.app._live_arm_key_probe", lambda *a: pytest.fail("key probe"))
    status, _, body, _ = _post_json(
        app, "/api/v1/commands", _live_arm_payload(_write_pack(home)), headers=_bootstrap(app)
    )
    result = json.loads(body)
    assert status == 403 and result["code"] == "live_arm_refused"
    assert "Stop the paper run existing on kraken ETHUSD" in result["message"] == result["detail"]
    assert config.config_path(home).read_bytes() == before


def test_other_exchange_live_run_does_not_block_paper(home):
    _seed(home, "live", venue="coinbase", pair="BTC-USD")
    result = PaperService(home=home).arm(_write_pack(home), venue=VENUE, mode="paper", paper_balance=Decimal(1000))
    assert result.ok
    assert {(a.venue, a.mode) for a in config.load_config(home).armed} == {("coinbase", "live"), ("kraken", "paper")}


def test_other_exchange_paper_run_does_not_bypass_live_gate(home, capsys):
    before = _seed(home, "paper", venue="coinbase", pair="BTC-USD")
    assert run.arm_pack(_write_pack(home), home=home, mode="live", venue=VENUE) == 1
    assert "live refused:" in capsys.readouterr().out
    assert config.config_path(home).read_bytes() == before


def test_conflict_that_appears_during_validation_is_rechecked(home, monkeypatch, capsys):
    def arriving_run(*args):
        _seed(home, "live")

    monkeypatch.setattr(run, "paper_cash_refusal", arriving_run)
    assert run.arm_pack(_write_pack(home), home=home, mode="paper", venue=VENUE, paper_balance=Decimal(1000)) == 1
    assert "Stop the live run existing on kraken ETHUSD" in capsys.readouterr().out
    assert [arm.mode for arm in config.load_config(home).armed] == ["live"]


def test_legacy_mixed_tick_still_refuses(home, capsys):
    _seed(home, "paper")
    path = config.config_path(home)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["armed"].append(dict(raw["armed"][0], pair=PAIR, mode="live"))
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert cli._tick_one_venue(home, VENUE, offline=home, fetch=None, transport=None) == 1
    assert "mixed paper and live arms; tick refused" in capsys.readouterr().out


def test_paper_elsewhere_allows_fully_gated_fake_live_arm(home, fresh_keyring, live_capable_release, monkeypatch):
    from test_web_live_arm import KRAKEN_TEST_KEY, KRAKEN_TEST_SECRET_B64, _enable_keys, _trade_only_transport

    _seed(home, "paper", venue="coinbase", pair="BTC-USD")
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=VENUE, pair=PAIR)
    fresh_keyring.set_password("krellbot:kraken", "key", KRAKEN_TEST_KEY)
    fresh_keyring.set_password("krellbot:kraken", "secret", KRAKEN_TEST_SECRET_B64)
    app = _build_app(home)
    transport = _trade_only_transport()
    _enable_keys(app, transport)
    status, _, body, _ = _post_json(
        app, "/api/v1/commands", _live_arm_payload(_write_pack(home)), headers=_bootstrap(app)
    )
    assert status == 200 and json.loads(body)["code"] == "armed"
    assert {(a.venue, a.mode) for a in config.load_config(home).armed} == {("coinbase", "paper"), ("kraken", "live")}
    assert not any("AddOrder" in call.url for call in transport.calls)


def test_paper_exits_must_finish_before_starting_live(home, capsys, monkeypatch):
    _seed(home, "paper")
    path = config.config_path(home)
    raw = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({"paper_exits_v1": raw["armed"]}), encoding="utf-8")
    monkeypatch.setattr(config, "_still_held", lambda home, record: True)
    assert run.arm_pack(_write_pack(home), home=home, mode="live", venue=VENUE) == 1
    assert "Wait for the managed paper exits for existing on kraken ETHUSD" in capsys.readouterr().out


def _pending_arm(home, mode, pair):
    snapshot = config.load_config(home)
    pack = _write_pack(home, pack_id="strategy-" + mode, pair=pair)
    terms = run.read_arm_terms(pack, venue=VENUE, mode=mode)
    assert not isinstance(terms, int)
    snapshot.armed.append(
        run.armed_record(
            pack, terms, venue=VENUE, mode=mode, paper_balance=Decimal(1000), requires_license=False, armed_at_ts=1
        )
    )
    return snapshot


@pytest.mark.parametrize(("first", "second"), [("live", "paper"), ("paper", "live")])
def test_stale_writer_cannot_mix_modes_across_pairs(home, first, second):
    # Both writers complete validation before either enters the config save lock.
    winner = _pending_arm(home, first, "ETHUSD")
    stale = _pending_arm(home, second, PAIR)
    config.save_config(home, winner)
    before = config.config_path(home).read_bytes()
    counter = home / config.ARM_COUNT_FILENAME
    last = counter.read_bytes()
    with pytest.raises(config.ConfigConflict) as exc:
        config.save_config(home, stale)
    assert (exc.value.venue, exc.value.pair) == (VENUE, PAIR)
    assert stale.armed[0].arm_id == config.NEW_ARM_ID
    assert counter.read_bytes() == last
    assert config.config_path(home).read_bytes() == before


def test_simultaneous_opposite_modes_commit_exactly_one_run(home):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    ready = Barrier(2)

    def commit(snapshot):
        ready.wait(timeout=10)
        try:
            config.save_config(home, snapshot)
        except config.ConfigConflict:
            return None
        return snapshot.armed[0].mode

    writers = [_pending_arm(home, "paper", PAIR), _pending_arm(home, "live", "ETHUSD")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(commit, writers))
    assert outcomes.count(None) == 1
    assert [a.mode for a in config.load_config(home).armed] == [mode for mode in outcomes if mode]
    assert (home / config.ARM_COUNT_FILENAME).read_text().strip() == "1"


def test_stale_writers_in_one_mode_keep_both_pairs(home):
    first = _pending_arm(home, "paper", "ETHUSD")
    second = _pending_arm(home, "paper", PAIR)
    config.save_config(home, first)
    config.save_config(home, second)
    assert {a.pair for a in config.load_config(home).armed} == {"ETHUSD", PAIR}


def test_mixed_batch_is_rejected_before_any_id_is_used(home):
    batch = _pending_arm(home, "paper", PAIR)
    batch.armed.extend(_pending_arm(home, "live", "ETHUSD").armed)
    with pytest.raises(config.ConfigConflict):
        config.save_config(home, batch)
    assert not config.config_path(home).exists()
    assert not (home / config.ARM_COUNT_FILENAME).exists()


def test_live_save_rechecks_paper_exits_added_after_validation(home, monkeypatch):
    stale = _pending_arm(home, "live", PAIR)
    _seed(home, "paper")
    path = config.config_path(home)
    raw = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({"paper_exits_v1": raw["armed"]}), encoding="utf-8")
    before = path.read_bytes()
    monkeypatch.setattr(config, "_still_held", lambda home, record: True)
    with pytest.raises(config.ConfigConflict):
        config.save_config(home, stale)
    assert path.read_bytes() == before
    assert not (home / config.ARM_COUNT_FILENAME).exists()

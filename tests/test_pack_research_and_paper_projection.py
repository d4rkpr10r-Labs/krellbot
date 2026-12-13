"""Pack evidence v2 combines references, never financial outcomes from different markets."""

import json
from decimal import Decimal

from krellbot.application.pack_evidence import evidence_sha256
from tests.test_ns06_jobs import _bootstrap_session, _build_app
from tests.test_pack_evidence_binding import (
    PACK_ID,
    T0_MS,
    T0_S,
    _fill,
    _fixture_pack,
    _get,
    _install_pack,
    _read_headers,
    _seed_journal,
    _seed_wallet,
    _tick,
)
from tests.test_research_portfolio_job_records_refusals import _portfolio, _revision
from tests.test_research_sweep_trial_ledger import _run, _sweep
from tests.test_research_walk_forward import _walk_forward, _wf_inputs

PATH = f"/api/v1/packs/{PACK_ID}/evidence"
HEADER = ("X-Krellbot-Evidence", "2")


def _read(app, csrf, session):
    status, record = _get(app, PATH, [*_read_headers(csrf, session), HEADER])
    assert status == 200
    assert record["schema_version"] == "2"
    assert record["evidence_sha256"] == evidence_sha256(record)
    return record


def test_pack_links_sweep_folds_and_shared_capital_separately_after_restart(home):
    csv, grid, stamps = _wf_inputs(home)
    pack = _fixture_pack()
    _install_pack(home, pack)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    sweep = _run(app, csrf, session, _sweep(grid, csv, stamps))
    walk = _run(app, csrf, session, _walk_forward(grid, csv, stamps))
    portfolio = _run(
        app,
        csrf,
        session,
        _portfolio(
            [{"revision_id": _revision(home, pack), "dataset_csv": str(csv)}],
            starting_capital="10000",
            from_ms=0,
            to_ms=2**53 - 1,
        ),
    )
    record = _read(app, csrf, session)
    research = record["results"]["historical"]
    assert research["runs"] == []
    assert record["validation"]["status"] == "no_results"
    assert research["out_of_sample"] == "unavailable"
    linked = {job["job_id"]: job for job in research["linked_jobs"]}
    assert set(linked) == {sweep, walk, portfolio}
    assert {job["kind"] for job in linked.values()} == {"research.sweep", "research.walk_forward", "research.portfolio"}
    assert [len(linked[j]["runs"]) for j in (sweep, walk, portfolio)] == [9, 16, 1]
    assert linked[portfolio]["runs"][0]["matches_pack"] is True
    assert any(row["matches_pack"] is False for row in linked[sweep]["runs"])
    assert str(home) not in json.dumps(record)
    restarted = _build_app(home)
    assert _read(restarted, *_bootstrap_session(restarted)) == record
    broken = home / "research-portfolios" / f"{portfolio}.json"
    value = json.loads(broken.read_text())
    value["run_id"] = "f" * 64
    broken.write_text(json.dumps(value))
    after = _read(app, csrf, session)["results"]["historical"]
    assert after["unverifiable_jobs"] == 1
    assert portfolio not in str(after["linked_jobs"])


def test_pack_paper_prices_quantities_and_fee_inclusive_pnl_are_ledger_values(home):
    _install_pack(home, _fixture_pack())
    _seed_journal(
        home,
        [
            _tick(ts=T0_S, pack=PACK_ID, pair="SUIUSD", entry_coid="entry", owned_qty_after="10"),
            _tick(ts=T0_S + 1, pack=PACK_ID, pair="SUIUSD", close_coid="sale"),
        ],
    )
    _seed_wallet(
        home,
        "kraken",
        [
            _fill("entry", "SUIUSD", "buy", T0_MS, fee="0.05"),
            _fill("sale", "SUIUSD", "sell", T0_MS + 1000, price="2", fee="0.07"),
        ],
    )
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    def figures():
        summary = _read(app, csrf, session)["results"]["forward_paper"]["summary"]
        return summary["runs"][0]["ledger"]

    ledger = figures()
    assert (ledger["base"], ledger["quote"]) == ("SUI", "USD")
    assert (ledger["bought_qty"], ledger["sold_qty"], ledger["owned_qty"]) == ("10", "10", "0")
    assert Decimal(ledger["average_buy"]) == Decimal("1.5")
    assert Decimal(ledger["average_sell"]) == Decimal(2)
    assert Decimal(ledger["realized_pnl"]) == 5
    assert Decimal(ledger["net_pnl"]) == Decimal("4.88")
    assert ledger["mark_price"] == "2"
    _seed_wallet(
        home,
        "kraken",
        [
            _fill("entry", "SUIUSD", "buy", T0_MS),
            _fill("unattributed", "SUIUSD", "sell", T0_MS + 1000),
        ],
    )
    assert figures()["status"] == "partial"
    assert figures()["net_pnl"] is None
    assert _get(app, PATH, [HEADER])[0] != 200


def test_overlapping_paper_claims_leave_ledger_unavailable(home):
    _install_pack(home, _fixture_pack())
    _seed_journal(home, [_tick(ts=T0_S, pack=name, pair="SUIUSD", entry_coid="shared") for name in [PACK_ID, "other"]])
    _seed_wallet(home, "kraken", [_fill("shared", "SUIUSD", "buy", T0_MS)])
    app = _build_app(home)
    record = _read(app, *_bootstrap_session(app))
    assert record["results"]["forward_paper"]["summary"]["runs"][0]["ledger"] is None


def test_complete_paper_calculation_cannot_hide_a_wallet_shortfall(home):
    from krellbot.application import paper

    _install_pack(home, _fixture_pack())
    _seed_journal(
        home, [_tick(ts=T0_S, pack=PACK_ID, pair="SUIUSD", entry_coid="entry", entry_qty="10", owned_qty_after="10")]
    )
    _seed_wallet(home, "kraken", [_fill("entry", "SUIUSD", "buy", T0_MS, fee="0.05")])
    run = paper.project_paper_pnl_ledger(home, venue="kraken", include_fill_prices=True)["runs"][0]
    assert run["figures"]["status"] == "complete" and run["net_pnl"] is not None
    assert run["quantity_check"]["status"] == "matches"
    assert run["wallet_check"]["status"] == "mismatch"
    app = _build_app(home)
    record = _read(app, *_bootstrap_session(app))
    figures = record["results"]["forward_paper"]["summary"]["runs"][0]["ledger"]
    assert figures["net_pnl"] is None
    assert figures["status"] == "partial" and figures["checks"] == "mismatch"


def test_shared_wallet_shortfall_cannot_verify_two_individually_covered_claims(home):
    from krellbot.application import paper

    _install_pack(home, _fixture_pack())
    _seed_journal(
        home,
        [
            _tick(ts=T0_S, pack=name, pair="SUIUSD", entry_coid=name, entry_qty="10", owned_qty_after="10")
            for name in [PACK_ID, "other"]
        ],
    )
    _seed_wallet(home, "kraken", [_fill(name, "SUIUSD", "buy", T0_MS, fee="0.05") for name in [PACK_ID, "other"]])
    path = home / "run" / "paper-kraken.json"
    wallet = json.loads(path.read_text())
    wallet["balances"]["SUI"] = "15"
    path.write_text(json.dumps(wallet))
    ledger = paper.project_paper_pnl_ledger(home, venue="kraken", include_fill_prices=True)
    assert len(ledger["runs"]) == 2
    assert all(row["wallet_check"]["status"] == "matches" for row in ledger["runs"])
    app = _build_app(home)
    record = _read(app, *_bootstrap_session(app))
    figures = record["results"]["forward_paper"]["summary"]["runs"][0]["ledger"]
    assert figures["net_pnl"] is None
    assert figures["checks"] == "mismatch"

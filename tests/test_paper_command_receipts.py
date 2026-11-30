"""Every paper command a person gives leaves a receipt, and a stopped run keeps its history.

Stop, pause, resume and loss-limit changes used to write no journal record, a
stopped run's arm row vanished from the forward ledger, and Paper runs dated a
stopped run's end at its last tick. The contract pinned here:

  1. Each paper command leaves exactly one ``paper_command`` record in the
     journal: who gave it (``actor``: the person, ``krell`` or
     ``mcp:<client>``), what it was (``command``), the market (``venue``,
     ``pair``, ``pack_id``) and the outcome: ``applied``, ``unchanged`` (it
     changed nothing, and says so) or ``refused`` with the command's own
     refusal code. A receipt holds no secret, key or request body.
  2. A request naming no venue Krellbot knows names no market, so it is
     refused as before and leaves no receipt (as M39.34's raise does).
  3. The forward ledger keeps the arm row of a run that was stopped: the
     stop's receipt carries the arm it ended.
  4. Paper runs dates a stopped run's end at its stop, not at its last tick;
     a run still running has no end.

Every armed record and tick below is a local fixture under an isolated home:
no exchange, key, order or network is touched, and no number here is market
performance.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot.agent.actors import KRELL, Actor
from krellbot.agent.confirm import ConfirmLedger
from krellbot.agent.core import AgentToolCore
from krellbot.agent.tools_change import register_change_tools
from krellbot.application import user_policy
from krellbot.application.paper import PaperService, project_forward_paper_ledger
from krellbot.journal import classify_mode as journal_classify_mode
from tests.test_ns06_api import (
    TEST_PORT,
    _bootstrap_token,
    _build_app,
    _default_origin_header,
    _post_json,
    _session_from_cookies,
    asgi_call,
)
from tests.test_paper_stopped_run_leftovers import ETH_BREAKOUT

pytestmark = pytest.mark.usefixtures("fresh_keyring")

# The service's clock: after every seeded tick below, as a stop pressed after the day's checks.
CLOCK = 1_800_000_000
TICK_TS = 1_772_470_800
SOL = {"venue": "kraken", "pair": "SOLUSD"}
ETH = {"venue": "coinbase", "pair": "ETH-USD"}
BASE_FIELDS = {"command", "actor", "mode", "venue", "pair", "pack_id", "outcome", "code"}


@pytest.fixture(autouse=True)
def _one_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every paper service here, the workstation's and the CLI's too, reads the same fixed clock."""
    monkeypatch.setattr("krellbot.application.paper._now_seconds_default", lambda: CLOCK)


# ---- helpers ---------------------------------------------------------------------


def _record(
    pack_id: str = "mode-dca",
    *,
    mode: str = "paper",
    venue: str = "kraken",
    pair: str = "SOLUSD",
    entries_paused: bool = False,
    loss_limit: Decimal | None = None,
    armed_at_ts: int = TICK_TS - 7200,
) -> kb_config.ArmedPack:
    return kb_config.ArmedPack(
        pack_path=f"{pack_id}.json",
        pack_sha256="0" * 64,
        pack_id=pack_id,
        pack_version="1.0.0",
        venue=venue,
        pair=pair,
        cap=Decimal(34),
        stop=Decimal(8),
        mode=mode,
        starting_cash=Decimal(1000) if mode == "paper" else None,
        requires_license=False,
        armed_at_ts=armed_at_ts,
        entries_paused=entries_paused,
        daily_loss_limit_pct=loss_limit,
    )


def _save(home: Path, *records: kb_config.ArmedPack) -> None:
    kb_config.save_config(home, kb_config.Config(armed=list(records)))


def _service(home: Path, **kwargs: object) -> PaperService:
    return PaperService(home=home, clock=lambda: CLOCK, **kwargs)


def _journal(home: Path) -> list[dict]:
    journal = home / "journal"
    if not journal.is_dir():
        return []
    return [
        json.loads(line)
        for path in sorted(journal.glob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _receipts(home: Path) -> list[dict]:
    return [r for r in _journal(home) if r.get("kind") == "paper_command"]


def _receipt(home: Path) -> dict:
    (only,) = _receipts(home)
    return only


def _seed_ticks(home: Path, *ticks: dict) -> None:
    journal = home / "journal"
    journal.mkdir(parents=True, exist_ok=True)
    with (journal / "2026-03.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("".join(json.dumps(t) + "\n" for t in ticks))


def _tick(pack: str, *, ts: int, venue: str = "coinbase", pair: str = "ETH-USD") -> dict:
    detail = {"pair": pair, "mode": "paper", "reason": "flat", "owned_qty_after": "0"}
    return {"ts": ts, "kind": "tick", "venue": venue, "pack": pack, "bar_ts": 0, "detail": detail}


def _arm_eth(home: Path) -> kb_config.ArmedPack:
    """J10's ETH breakout, armed on paper through the service as the screen arms it."""
    pack_path = home / "eth-breakout.json"
    pack_path.write_text(json.dumps(ETH_BREAKOUT), encoding="utf-8")
    armed = PaperService(home=home).arm(pack_path, venue="coinbase", mode="paper", paper_balance=Decimal(1000))
    assert armed.ok, (armed.code, armed.message)
    (record,) = kb_config.load_config(home).armed
    return record


def _api(home: Path):
    token = _bootstrap_token(home)
    app = _build_app(home, bootstrap_token=token)
    _status, _h, body, cookies = _post_json(
        app, "/api/v1/session/bootstrap", {"token": token}, headers=_default_origin_header()
    )
    cookie = ("Cookie", f"krellbot_session={_session_from_cookies(cookies)}")
    headers = [*_default_origin_header(), ("X-Krellbot-CSRF", json.loads(body)["csrf_token"]), cookie]
    return app, headers


def _command(app, headers, command: str, payload: dict) -> dict:
    body = {"schema_version": "1", "command": command, "payload": payload}
    status, _h, raw, _c = _post_json(app, "/api/v1/commands", body, headers=headers)
    assert status == 200, raw
    return json.loads(raw)


def _get(app, headers, path: str) -> dict:
    status, _h, raw, _c = asgi_call(
        app, method="GET", path=path, headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *headers]
    )
    assert status == 200, raw
    return json.loads(raw)


def _tree(home: Path) -> dict[str, str]:
    """Every file but the journal, by content. Lock files carry kernel locks and hold no bytes."""
    return {
        str(p.relative_to(home)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(home.rglob("*"))
        if p.is_file() and "journal" not in p.relative_to(home).parts and p.suffix != ".lock"
    }


# ---- 1: one receipt per command, applied ----------------------------------------------


@pytest.mark.parametrize(
    ("command", "code", "before"),
    [
        ("disarm", "disarmed", {}),
        ("pause_entries", "entries_paused", {}),
        ("resume_entries", "entries_resumed", {"entries_paused": True}),
    ],
)
def test_a_stop_pause_or_resume_leaves_one_applied_receipt(home: Path, command: str, code: str, before: dict) -> None:
    _save(home, _record(**before))

    result = getattr(_service(home), command)(**SOL, correlation_id="from-the-screen")

    assert (result.ok, result.code, result.effect) == (True, code, "changed")
    receipt = _receipt(home)
    assert (receipt["ts"], receipt["kind"], receipt["venue"], receipt["pack"], receipt["bar_ts"]) == (
        CLOCK,
        "paper_command",
        "kraken",
        "mode-dca",
        0,
    )
    expected = {
        "command": command,
        "actor": "person",
        "mode": "paper",
        "venue": "kraken",
        "pair": "SOLUSD",
        "pack_id": "mode-dca",
        "outcome": "applied",
        "code": code,
    }
    if command == "disarm":
        # The stop names the arm it ended, so the ledger keeps that arm's row.
        expected |= {"armed_at_ts": TICK_TS - 7200, "pack_version": "1.0.0"}
    assert receipt["detail"] == expected
    assert journal_classify_mode(receipt) == "paper"


def test_a_resume_that_lifts_a_close_hold_is_one_applied_receipt(home: Path) -> None:
    record = _record()
    record.closed_by_operator_at = TICK_TS
    _save(home, record)

    result = _service(home).resume_entries(**SOL)

    assert (result.code, result.effect) == ("entries_resumed", "changed")
    assert (_receipt(home)["detail"]["outcome"], _receipt(home)["detail"]["code"]) == ("applied", "entries_resumed")


@pytest.mark.parametrize(
    ("before", "pct", "code", "change"),
    [
        (None, "50", "daily_loss_limit_set", {"from": None, "to": "50"}),
        (Decimal(50), "2.5", "daily_loss_limit_set", {"from": "50", "to": "2.5"}),
        (Decimal(50), None, "daily_loss_limit_off", {"from": "50", "to": None}),
    ],
)
def test_a_loss_limit_change_from_the_screen_leaves_one_applied_receipt(
    home: Path, before: Decimal | None, pct: str | None, code: str, change: dict
) -> None:
    _save(home, _record(loss_limit=before))
    app, headers = _api(home)

    answer = _command(app, headers, "risk.set_daily_loss_limit", {**SOL, "pct": pct})

    assert (answer["ok"], answer["code"], answer["effect"]) == (True, code, "changed")
    receipt = _receipt(home)
    assert (receipt["kind"], receipt["venue"], receipt["pack"]) == ("paper_command", "kraken", "mode-dca")
    assert receipt["detail"] == {
        "command": "set_daily_loss_limit",
        "actor": "person",
        "mode": "paper",
        "venue": "kraken",
        "pair": "SOLUSD",
        "pack_id": "mode-dca",
        **change,
        "outcome": "applied",
        "code": code,
    }


def test_each_command_leaves_exactly_one_receipt_in_the_order_given(home: Path) -> None:
    _save(home, _record())
    service = _service(home)
    app, headers = _api(home)

    service.pause_entries(**SOL)
    service.resume_entries(**SOL)
    _command(app, headers, "risk.set_daily_loss_limit", {**SOL, "pct": "50"})
    service.raise_stop(**SOL, new_stop=Decimal(150))
    service.disarm(**SOL)

    assert [(r["detail"]["command"], r["detail"]["outcome"]) for r in _receipts(home)] == [
        ("pause_entries", "applied"),
        ("resume_entries", "applied"),
        ("set_daily_loss_limit", "applied"),
        # The run never ticked, so there is no stop of its own to raise.
        ("raise_stop", "refused"),
        ("disarm", "applied"),
    ]
    # Receipts only: the commands wrote no tick, and nothing else.
    assert [r["kind"] for r in _journal(home)] == ["paper_command"] * 5


# ---- 1: a command that changed nothing says so ------------------------------------------


@pytest.mark.parametrize(
    ("command", "before", "code"),
    [
        ("pause_entries", {"entries_paused": True}, "already_paused"),
        ("resume_entries", {}, "already_resumed"),
    ],
)
def test_a_pause_or_resume_that_changes_nothing_says_so(home: Path, command: str, before: dict, code: str) -> None:
    _save(home, _record(**before))
    config_before = kb_config.config_path(home).read_bytes()

    result = getattr(_service(home), command)(**SOL)

    assert (result.ok, result.code, result.effect) == (True, code, "unchanged")
    assert kb_config.config_path(home).read_bytes() == config_before
    detail = _receipt(home)["detail"]
    assert (detail["command"], detail["outcome"], detail["code"]) == (command, "unchanged", code)


@pytest.mark.parametrize(("before", "pct"), [(Decimal(50), "50"), (Decimal(50), "50.0"), (None, None)])
def test_a_loss_limit_set_to_what_it_already_is_says_so(home: Path, before: Decimal | None, pct: str | None) -> None:
    _save(home, _record(loss_limit=before))
    config_before = kb_config.config_path(home).read_bytes()
    app, headers = _api(home)

    answer = _command(app, headers, "risk.set_daily_loss_limit", {**SOL, "pct": pct})

    assert (answer["ok"], answer["effect"]) == (True, "unchanged")
    assert kb_config.config_path(home).read_bytes() == config_before
    detail = _receipt(home)["detail"]
    code = "daily_loss_limit_off" if pct is None else "daily_loss_limit_set"
    assert (detail["command"], detail["outcome"], detail["code"]) == ("set_daily_loss_limit", "unchanged", code)
    shown = None if before is None else "50"
    assert (detail["from"], detail["to"]) == (shown, shown)


# ---- 1: a refused command leaves a refusal receipt with its own code -------------------


@pytest.mark.parametrize("command", ["disarm", "pause_entries", "resume_entries"])
def test_a_command_on_a_market_with_nothing_armed_leaves_a_refusal_receipt(home: Path, command: str) -> None:
    _save(home, _record())
    before = _tree(home)

    result = getattr(_service(home), command)(venue="kraken", pair="ETHUSD")

    assert (result.ok, result.code, result.effect) == (False, "not_armed", "refused")
    assert result.revision_before == result.revision_after
    assert _tree(home) == before
    receipt = _receipt(home)
    assert receipt["pack"] == "-"
    assert {k: receipt["detail"][k] for k in BASE_FIELDS} == {
        "command": command,
        "actor": "person",
        "mode": "paper",
        "venue": "kraken",
        "pair": "ETHUSD",
        "pack_id": None,
        "outcome": "refused",
        "code": "not_armed",
    }


@pytest.mark.parametrize("command", ["disarm", "pause_entries", "resume_entries"])
def test_a_command_on_a_live_record_is_refused_and_its_receipt_reads_live(home: Path, command: str) -> None:
    _save(home, _record("live-sol", mode="live"))
    before = _tree(home)

    result = getattr(_service(home), command)(**SOL)

    assert (result.ok, result.code) == (False, "stored_mode_not_paper")
    assert _tree(home) == before
    receipt = _receipt(home)
    assert (receipt["detail"]["outcome"], receipt["detail"]["code"]) == ("refused", "stored_mode_not_paper")
    # The receipt names the stored mode, so a paper journal view never lists it as paper.
    assert receipt["detail"]["mode"] == "live"
    assert journal_classify_mode(receipt) == "live"


@pytest.mark.parametrize(
    ("payload", "code", "to"),
    [
        ({**SOL, "pct": "0"}, "invalid_loss_limit", "0"),
        ({**SOL, "pct": "150"}, "invalid_loss_limit", "150"),
        ({**SOL, "pct": "five percent"}, "invalid_loss_limit", None),
        ({**SOL, "pct": 5}, "invalid_loss_limit", None),
        ({"venue": "kraken", "pair": "ETHUSD", "pct": "5"}, "not_armed", "5"),
    ],
)
def test_a_refused_loss_limit_leaves_a_refusal_receipt_and_no_request_text(
    home: Path, payload: dict, code: str, to: str | None
) -> None:
    _save(home, _record(loss_limit=Decimal(50)))
    before = _tree(home)
    app, headers = _api(home)

    answer = _command(app, headers, "risk.set_daily_loss_limit", payload)

    assert (answer["ok"], answer["code"], answer["effect"]) == (False, code, "refused")
    assert _tree(home) == before
    detail = _receipt(home)["detail"]
    assert (detail["command"], detail["outcome"], detail["code"]) == ("set_daily_loss_limit", "refused", code)
    # Only a plain percent is ever recorded as what was asked: never free request text.
    assert detail["to"] == to
    assert "five percent" not in json.dumps(_journal(home))


def test_a_command_refused_while_another_updates_the_run_leaves_a_refusal_receipt(home: Path, monkeypatch) -> None:
    _save(home, _record())
    app, headers = _api(home)
    real = kb_config._paper_command_transaction

    def busy(target: Path, **_kwargs):
        return real(target, timeout=0.05)

    with real(home) as acquired:
        assert acquired
        monkeypatch.setattr(kb_config, "_paper_command_transaction", busy)
        results = [
            _service(home).pause_entries(**SOL),
            _service(home).resume_entries(**SOL),
            _service(home).raise_stop(**SOL, new_stop=Decimal(150)),
        ]
        answer = _command(app, headers, "risk.set_daily_loss_limit", {**SOL, "pct": "50"})

    assert [(r.ok, r.code) for r in results] == [(False, "invalid_request")] * 3
    assert (answer["ok"], answer["code"]) == (False, "config_busy")
    assert [(r["detail"]["command"], r["detail"]["outcome"], r["detail"]["code"]) for r in _receipts(home)] == [
        ("pause_entries", "refused", "invalid_request"),
        ("resume_entries", "refused", "invalid_request"),
        ("raise_stop", "refused", "invalid_request"),
        ("set_daily_loss_limit", "refused", "config_busy"),
    ]


# ---- 2: a request that names no market leaves no receipt -------------------------------


@pytest.mark.parametrize("venue", ["not-a-venue", "../x", "kraken/../../etc"])
def test_a_command_naming_no_known_venue_is_refused_without_a_receipt(home: Path, venue: str) -> None:
    _save(home, _record())
    before = _tree(home)
    app, headers = _api(home)
    service = _service(home)

    results = [
        service.disarm(venue=venue, pair="SOLUSD"),
        service.pause_entries(venue=venue, pair="SOLUSD"),
        service.resume_entries(venue=venue, pair="SOLUSD"),
    ]
    answer = _command(app, headers, "risk.set_daily_loss_limit", {"venue": venue, "pair": "SOLUSD", "pct": "5"})

    assert [r.code for r in results] == ["unknown_venue"] * 3
    assert (answer["ok"], answer["code"]) == (False, "not_armed")
    assert _tree(home) == before
    assert _journal(home) == []


def test_a_loss_limit_request_missing_its_market_is_refused_without_a_receipt(home: Path) -> None:
    _save(home, _record())
    app, headers = _api(home)

    answer = _command(app, headers, "risk.set_daily_loss_limit", {"venue": "kraken", "pct": "5"})

    assert (answer["ok"], answer["code"]) == (False, "bad_input")
    assert _journal(home) == []


def test_a_live_records_loss_limit_change_leaves_no_paper_receipt(home: Path) -> None:
    # The daily loss limit holds a live arm's entries too; that change is not a paper command.
    live = _record("live-sol", mode="live")
    live.starting_cash = Decimal(1000)
    _save(home, live)
    app, headers = _api(home)

    answer = _command(app, headers, "risk.set_daily_loss_limit", {**SOL, "pct": "5"})

    assert (answer["ok"], answer["effect"]) == (True, "changed")
    assert kb_config.load_config(home).armed[0].daily_loss_limit_pct == Decimal(5)
    assert _receipts(home) == []


# ---- 1: who gave the command ----------------------------------------------------------


def _core(home: Path) -> AgentToolCore:
    core = AgentToolCore(home, clock=lambda: CLOCK, confirm=ConfirmLedger(clock=lambda: CLOCK))
    register_change_tools(core)
    return core


def _allow_mcp_changes(home: Path) -> None:
    section = user_policy.DEFAULT_AGENT_LIMITS.to_dict() | {"mcp_allow_pause_resume": True, "mcp_allow_disarm": True}
    payload = {
        "schema_version": "2",
        "allow_paper_arm": True,
        "allow_live": False,
        "allow_key_export": False,
        "agents": section,
    }
    user_policy.policy_path(home).write_text(json.dumps(payload), encoding="utf-8")


def test_a_command_krell_gives_names_krell(home: Path) -> None:
    _save(home, _record())
    core = _core(home)

    asked = core.call(KRELL, "pause_entries", SOL)
    assert asked["effect"] == "needs_confirm"
    # Asking a human to confirm changes nothing and leaves no receipt.
    assert _receipts(home) == []
    done = core.call(KRELL, "pause_entries", SOL, confirm_token=asked["confirm"]["ticket_id"])

    assert (done["ok"], done["code"]) == (True, "entries_paused")
    detail = _receipt(home)["detail"]
    assert (detail["command"], detail["actor"], detail["outcome"]) == ("pause_entries", "krell", "applied")


def test_a_command_an_mcp_client_gives_names_that_client(home: Path) -> None:
    _save(home, _record())
    _allow_mcp_changes(home)
    core = _core(home)
    cursor = Actor.mcp("cursor")

    paused = core.call(cursor, "pause_entries", SOL)
    again = core.call(cursor, "pause_entries", SOL)
    stopped = core.call(cursor, "disarm", SOL)

    assert [(r["ok"], r["code"]) for r in (paused, again, stopped)] == [
        (True, "entries_paused"),
        (True, "already_paused"),
        (True, "disarmed"),
    ]
    assert [(r["detail"]["actor"], r["detail"]["command"], r["detail"]["outcome"]) for r in _receipts(home)] == [
        ("mcp:cursor", "pause_entries", "applied"),
        ("mcp:cursor", "pause_entries", "unchanged"),
        ("mcp:cursor", "disarm", "applied"),
    ]


def test_an_mcp_command_the_operator_has_not_allowed_leaves_no_receipt(home: Path) -> None:
    # The agent limits refuse it before the paper service is asked; the agent audit journals that refusal.
    _save(home, _record())

    refused = _core(home).call(Actor.mcp("cursor"), "disarm", SOL)

    assert refused["ok"] is False
    assert _receipts(home) == []
    assert len(kb_config.load_config(home).armed) == 1


def test_the_cli_stop_names_the_person(home: Path, capsys) -> None:
    from krellbot.cli import cmd_disarm

    _save(home, _record())

    assert cmd_disarm(["--venue", "kraken", "--pair", "SOLUSD"]) == 0

    detail = _receipt(home)["detail"]
    assert (detail["command"], detail["actor"], detail["outcome"]) == ("disarm", "person", "applied")


# ---- 1: a receipt holds who, what, the market and the outcome, and nothing else ---------


def test_a_receipt_holds_no_secret_key_or_request_body(home: Path) -> None:
    _save(home, _record())
    service = _service(home)

    service.pause_entries(**SOL, correlation_id="corr-secret-sk-live-abc123")
    service.resume_entries(**SOL, correlation_id="corr-secret-sk-live-abc123")
    service.disarm(**SOL, correlation_id="corr-secret-sk-live-abc123")

    text = json.dumps(_journal(home))
    assert "corr-secret" not in text and "sk-live" not in text
    for receipt in _receipts(home):
        assert set(receipt) == {"ts", "kind", "venue", "pack", "bar_ts", "detail"}
        assert set(receipt["detail"]) - BASE_FIELDS <= {"armed_at_ts", "pack_version"}
        assert not {"pack_path", "pack_sha256", "starting_cash", "cap", "correlation_id"} & set(receipt["detail"])


# ---- 3: the ledger keeps the arm row of a stopped run -------------------------------------


def _arm_rows(home: Path) -> list[dict]:
    return [e for e in project_forward_paper_ledger(home)["events"] if e["kind"] == "arm"]


def test_the_ledger_keeps_a_stopped_runs_arm_row(home: Path) -> None:
    armed = _arm_eth(home)
    _seed_ticks(home, _tick("j10-eth-breakout", ts=TICK_TS))
    before = _arm_rows(home)
    assert before == [
        {
            "ts": armed.armed_at_ts,
            "kind": "arm",
            "venue": "coinbase",
            "pack": "j10-eth-breakout",
            "pair": "ETH-USD",
            "detail": {"mode": "paper", "pack_version": "1.0.0"},
        }
    ]

    assert _service(home).disarm(**ETH).ok

    assert kb_config.load_config(home).armed == []
    assert _arm_rows(home) == before


def test_a_run_stopped_and_armed_again_keeps_both_arm_rows(home: Path) -> None:
    _save(home, _record("eth-run", venue="coinbase", pair="ETH-USD", armed_at_ts=TICK_TS - 7200))
    assert _service(home).disarm(**ETH).ok
    _save(home, _record("eth-run", venue="coinbase", pair="ETH-USD", armed_at_ts=TICK_TS + 3600))

    assert [(e["ts"], e["pack"], e["pair"]) for e in _arm_rows(home)] == [
        (TICK_TS - 7200, "eth-run", "ETH-USD"),
        (TICK_TS + 3600, "eth-run", "ETH-USD"),
    ]


def test_a_refused_or_live_stop_adds_no_arm_row(home: Path) -> None:
    _save(home, _record("live-sol", mode="live"))
    _service(home).disarm(**SOL)
    _service(home).disarm(venue="kraken", pair="ETHUSD")

    assert len(_receipts(home)) == 2
    assert _arm_rows(home) == []


# ---- 4: Paper runs dates a stopped run's end at its stop --------------------------------


def _runs(home: Path) -> list[dict]:
    app, headers = _api(home)
    return _get(app, headers, "/api/v1/paper/history")["runs"]


def test_a_stopped_run_ends_at_its_stop_not_its_last_check(home: Path) -> None:
    _arm_eth(home)
    _seed_ticks(home, _tick("j10-eth-breakout", ts=TICK_TS), _tick("j10-eth-breakout", ts=TICK_TS + 3600))

    assert _service(home).disarm(**ETH).ok

    (run,) = _runs(home)
    assert (run["status"], run["last_ts_ms"]) == ("closed", (TICK_TS + 3600) * 1000)
    assert run["ended_ts_ms"] == CLOCK * 1000


def test_a_run_still_running_has_no_end(home: Path) -> None:
    _arm_eth(home)
    _seed_ticks(home, _tick("j10-eth-breakout", ts=TICK_TS), _tick("j10-eth-breakout", ts=TICK_TS + 3600))

    (run,) = _runs(home)

    assert run["status"] == "active"
    assert run["ended_ts_ms"] is None


def test_a_run_stopped_then_armed_again_is_running_and_has_no_end(home: Path) -> None:
    _save(home, _record("eth-run", venue="coinbase", pair="ETH-USD"))
    _seed_ticks(home, _tick("eth-run", ts=TICK_TS))
    assert _service(home).disarm(**ETH).ok
    _save(home, _record("eth-run", venue="coinbase", pair="ETH-USD", armed_at_ts=CLOCK + 60))

    (run,) = _runs(home)

    assert (run["status"], run["ended_ts_ms"]) == ("active", None)


def test_a_stop_older_than_the_runs_last_check_is_not_its_end(home: Path) -> None:
    # A stop from an earlier arm of the same run, then checks after it with no stop recorded:
    # when it ended is not known, so no time is made up.
    _save(home, _record("eth-run", venue="coinbase", pair="ETH-USD"))
    assert _service(home).disarm(**ETH).ok
    _seed_ticks(home, _tick("eth-run", ts=CLOCK + 3600))

    (run,) = _runs(home)

    assert (run["status"], run["ended_ts_ms"]) == ("closed", None)


def test_a_run_stopped_before_receipts_existed_has_no_known_end(home: Path) -> None:
    _seed_ticks(home, _tick("eth-run", ts=TICK_TS))

    (run,) = _runs(home)

    assert (run["status"], run["ended_ts_ms"]) == ("closed", None)


def test_another_runs_stop_on_the_same_market_is_not_this_runs_end(home: Path) -> None:
    _save(home, _record("eth-a", venue="coinbase", pair="ETH-USD"))
    _seed_ticks(home, _tick("eth-a", ts=TICK_TS), _tick("eth-b", ts=TICK_TS + 60))
    assert _service(home).disarm(**ETH).ok

    ended = {run["pack_id"]: run["ended_ts_ms"] for run in _runs(home)}

    assert ended == {"eth-a": CLOCK * 1000, "eth-b": None}

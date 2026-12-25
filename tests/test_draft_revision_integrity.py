"""A saved revision is used only while its file holds the bytes its id names.

A revision's id is the sha256 of the bytes the draft store saved. When the
file is later replaced (other valid rules) or damaged, nothing may show,
validate, edit, research, export, import over or paper-start it under that
id: each refuses with ``revision_changed`` in plain words. One read of the
bytes, checked against the id, is what every use runs, so a file swapped
after that check is never read again. The metadata beside a revision is not
sealed, as before: a change there alone leaves the revision usable.

Every candle below is synthetic local data, never market data, and every
number is a backtest fixture, never market performance.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.agent.actors import Actor
from krellbot.agent.core import AgentToolCore
from krellbot.agent.tools_research import register_research_tools
from krellbot.api.jobs import JobManager
from krellbot.application import strategy_bundle
from krellbot.application.paper import PaperService
from krellbot.application.research_batch import member_message
from krellbot.application.research_sweep import sweep_message
from krellbot.application.strategy import REVISION_CHANGED_MESSAGE, StrategyDraftService
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.config import load_config
from krellbot.mcp import McpTools
from krellbot.strategy_ir.v1 import strip_editor
from tests.test_live_preflight_order_check_answers_truthfully import _no_network, preflight  # noqa: F401
from tests.test_live_preflight_order_check_answers_truthfully import _validated_revision as _preflight_revision
from tests.test_ns06_api import TEST_PORT, _post_json, asgi_call
from tests.test_ns08_strategy_drafts import (
    _arm_by_rev,
    _auth_headers,
    _bootstrap_via_test,
    _build_app,
    _post_draft,
    _put_draft,
    _valid_pack_dict,
    _validate_draft,
)
from tests.test_recurring_spot_orders import plan
from tests.test_research_run_identity import HOUR_MS, _pack, _write_csv
from tests.test_research_sweep_trial_ledger import _inputs as _sweep_inputs
from tests.test_research_sweep_trial_ledger import _sweep as _sweep_payload

pytestmark = pytest.mark.usefixtures("fresh_keyring")

CHANGED = {"code": "revision_changed", "message": REVISION_CHANGED_MESSAGE}
CURSOR = Actor.mcp("cursor")


def _canonical(pack: dict) -> bytes:
    return json.dumps(pack, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _other_rules(pack: dict) -> dict:
    """The same strategy with another stop: valid rules that are not the saved revision."""

    other = json.loads(json.dumps(pack))
    other["risk"]["stop"] = {"type": "pct", "pct": 9}
    return other


# How a saved revision's file can change after it was checked: other valid rules, or damaged bytes.
def _replace_with_other_rules(path: Path) -> None:
    path.write_bytes(_canonical(_other_rules(json.loads(path.read_bytes()))))


def _damage(path: Path) -> None:
    path.write_bytes(path.read_bytes()[:-1])


CHANGES = {"other rules": _replace_with_other_rules, "damaged bytes": _damage}


def _headers(csrf: str, session: str) -> list[tuple[str, str]]:
    return [("Host", f"127.0.0.1:{TEST_PORT}"), *_auth_headers(csrf, session)]


def _get(app, path: str, csrf: str, session: str) -> tuple[int, dict]:
    status, _h, body, _c = asgi_call(app, method="GET", path=path, headers=_headers(csrf, session))
    return status, json.loads(body)


def _validated_revision(app, csrf: str, session: str, pack: dict) -> str:
    status, body = _post_draft(app, csrf, session, pack)
    assert status == 200, body
    revision = json.loads(body)["revision_id"]
    status, body = _validate_draft(app, csrf, session, revision)
    assert (status, json.loads(body)["state"]) == (200, "validated"), body
    return revision


def _files(home: Path) -> dict[str, bytes]:
    return {path.relative_to(home).as_posix(): path.read_bytes() for path in sorted(home.rglob("*")) if path.is_file()}


def _drafts(home: Path) -> dict[str, bytes]:
    return {name: data for name, data in _files(home).items() if name.startswith("drafts/")}


# ---------------------------------------------------------------------------
# The workstation's draft routes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_every_draft_route_refuses_a_revision_whose_file_changed(home: Path, change) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    pack = _valid_pack_dict()
    revision = _validated_revision(app, csrf, session, pack)
    change(StrategyDraftService(home).revision_path(revision))
    before = _drafts(home)

    path = f"/api/v1/strategies/drafts/{revision}"
    answers = {
        "open": _get(app, path, csrf, session),
        "save again": _post_draft(app, csrf, session, pack),
        "edit": _put_draft(app, csrf, session, revision, _other_rules(pack)),
        "validate": _validate_draft(app, csrf, session, revision),
        "save layout": _post_json(
            app, f"{path}/editor", {"editor": {"layout": {}}}, headers=_auth_headers(csrf, session)
        )[0:3:2],
    }
    for name, (status, body) in answers.items():
        decoded = body if isinstance(body, dict) else json.loads(body)
        assert (status, decoded["code"], decoded["message"]) == (409, CHANGED["code"], CHANGED["message"]), name
        # Plain words only: no path, file name or home in the answer.
        assert "drafts" not in json.dumps(decoded) and str(home) not in json.dumps(decoded), name
    # Nothing was approved, edited or laid out over the changed file.
    assert _drafts(home) == before

    query = f"venue=kraken&revision_id={revision}&paper_balance=1000"
    status, preview = _get(app, f"/api/v1/paper/size-preview?{query}", csrf, session)
    assert (status, preview["code"], preview["detail"]) == (400, CHANGED["code"], CHANGED["message"])


def test_a_change_to_the_metadata_alone_leaves_the_revision_usable(home: Path) -> None:
    # The metadata is not sealed (as before this check): only the revision's bytes must hash to its id.
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    pack = _valid_pack_dict()
    revision = _validated_revision(app, csrf, session, pack)
    meta = StrategyDraftService(home).revision_path(revision).with_suffix(".meta.json")
    meta.write_text(json.dumps({**json.loads(meta.read_text()), "created_at": "2026-01-01T00:00:00Z"}))
    status, body = _get(app, f"/api/v1/strategies/drafts/{revision}", csrf, session)
    assert (status, body["revision_id"], body["pack"], body["created_at"]) == (
        200,
        revision,
        pack,
        "2026-01-01T00:00:00Z",
    )
    status, armed = _arm_by_rev(app, csrf, session, revision)
    assert (status, json.loads(armed)["code"]) == (200, "armed")


@pytest.mark.parametrize(
    "pack",
    [_valid_pack_dict(), plan()],
    ids=["spot", "spot plan"],
)
def test_revisions_saved_by_the_store_keep_hashing_to_their_ids(home: Path, pack: dict) -> None:
    # The store has written each revision once, as these canonical bytes under their sha256, since its first
    # release: a revision saved before this check reads, validates and arms as it did.
    store = StrategyDraftService(home)
    revision = store.create({**pack, "editor": {"layout": {"a": 1}}})["revision_id"]
    path = store.revision_path(revision)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == revision
    assert path.read_bytes() == _canonical(pack)
    assert store.checked_revision(revision) == (path, _canonical(pack), pack)
    assert store.validate(revision)["state"] == "validated"
    assert store.pack_for_arm(revision) == (path, pack)


# ---------------------------------------------------------------------------
# Starting a paper run
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_paper_start_refuses_a_revision_whose_file_changed(home: Path, change) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    change(StrategyDraftService(home).revision_path(revision))
    status, body = _arm_by_rev(app, csrf, session, revision)
    decoded = json.loads(body)
    assert (status, decoded["code"], decoded["message"], decoded["effect"]) == (
        409,
        CHANGED["code"],
        CHANGED["message"],
        "refused",
    )
    assert load_config(home).armed == []
    assert not (home / "agent-packs").exists()


def test_a_file_replaced_after_the_check_is_never_what_a_paper_start_arms(home: Path, monkeypatch) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    path = StrategyDraftService(home).revision_path(revision)
    real_arm = PaperService.arm

    def replaced_first(self, pack_path, **kwargs):  # the draft file changes once every check has passed
        _replace_with_other_rules(path)
        return real_arm(self, pack_path, **kwargs)

    monkeypatch.setattr(PaperService, "arm", replaced_first)
    status, body = _arm_by_rev(app, csrf, session, revision)
    assert (status, json.loads(body)["code"]) == (200, "armed"), body
    (armed,) = load_config(home).armed
    # What arms is a copy of the checked bytes, never the draft file read again.
    assert armed.pack_sha256 == revision
    assert Path(armed.pack_path) == home / "agent-packs" / f"{revision}.json"
    assert Path(armed.pack_path).read_bytes() == _canonical(_valid_pack_dict())
    # A revision whose file no longer holds its bytes is not marked deployed.
    assert StrategyDraftService(home).get(revision)["state"] == "validated"


def test_a_file_replaced_between_the_store_check_and_the_copy_is_refused(home: Path, monkeypatch) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    path = StrategyDraftService(home).revision_path(revision)
    real = StrategyDraftService.pack_for_arm

    def replaced_after(self, revision_id):
        answer = real(self, revision_id)
        _replace_with_other_rules(path)
        return answer

    monkeypatch.setattr(StrategyDraftService, "pack_for_arm", replaced_after)
    status, body = _arm_by_rev(app, csrf, session, revision)
    assert (status, json.loads(body)["code"]) == (409, CHANGED["code"]), body
    assert load_config(home).armed == []


def test_a_revision_whose_file_changes_during_the_apply_check_is_refused_as_not_runnable(
    home: Path, monkeypatch
) -> None:
    # Applying a revision to a paper run already refuses a changed file as not runnable; a change just after that
    # check is refused in the same words, before any run is read.
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    path = StrategyDraftService(home).revision_path(revision)
    real = StrategyDraftService.running_revision_id

    def replaced_after(self, pack_path, pack_sha256):
        answer = real(self, pack_path, pack_sha256)
        _replace_with_other_rules(path)
        return answer

    monkeypatch.setattr(StrategyDraftService, "running_revision_id", replaced_after)
    body = {"venue": "kraken", "pair": "SUIUSD", "revision_id": revision, "running_revision_id": "0" * 64}
    status, _h, raw, _c = _post_json(app, "/api/v1/paper/apply-revision", body, headers=_auth_headers(csrf, session))
    assert (status, json.loads(raw)["code"]) == (403, "draft_not_runnable"), raw


def test_a_run_armed_before_its_draft_file_changed_is_left_as_it_is(home: Path) -> None:
    # A run armed from the draft file itself, as every web start was before this check, keeps its record and stays
    # listed when that file later changes: no check here reads a run that is already armed.
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    path = StrategyDraftService(home).revision_path(revision)
    armed = PaperService(home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000))
    assert armed.ok, armed
    config = (home / "config.json").read_bytes()
    _replace_with_other_rules(path)
    status, listed = _get(app, "/api/v1/paper/armed", csrf, session)
    assert status == 200, listed
    assert [(row["pack_id"], row["venue"], row["pair"]) for row in listed["records"]] == [
        ("trend-follow", "kraken", "SUIUSD")
    ]
    assert (home / "config.json").read_bytes() == config


# ---------------------------------------------------------------------------
# Live reads: guardrails, preflight and arm
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_the_live_reads_refuse_a_revision_whose_file_changed(home: Path, change, live_capable_release) -> None:
    del live_capable_release  # a live-capable release, so the live arm reaches the revision read
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    rails = f"/api/v1/operations/live-guardrails?venue=kraken&revision_id={revision}"
    evaluate = {
        "schema_version": "1",
        "command": "live.guardrails",
        "payload": {"venue": "kraken", "revision_id": revision, "journal": False},
    }
    arm = {
        "schema_version": "1",
        "command": "live.arm",
        "payload": {"venue": "kraken", "revision_id": revision, "mode": "live", "confirmation": "LIVE"},
    }
    auth = _auth_headers(csrf, session)
    assert _get(app, rails, csrf, session)[0] == 200
    assert _post_json(app, "/api/v1/commands", evaluate, headers=auth)[0] == 200
    change(StrategyDraftService(home).revision_path(revision))

    answers = {
        "guardrails": _get(app, rails, csrf, session),
        "evaluate guardrails": _post_json(app, "/api/v1/commands", evaluate, headers=auth)[0:3:2],
        "live arm": _post_json(app, "/api/v1/commands", arm, headers=auth)[0:3:2],
    }
    for name, (status, body) in answers.items():
        decoded = body if isinstance(body, dict) else json.loads(body)
        assert (status, decoded["ok"], decoded["code"], decoded["message"]) == (
            409,
            False,
            CHANGED["code"],
            CHANGED["message"],
        ), name
    assert load_config(home).armed == []


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_live_preflight_refuses_a_revision_whose_file_changed(home: Path, preflight, change) -> None:  # noqa: F811
    revision = _preflight_revision(home)
    change(StrategyDraftService(home).revision_path(revision))
    answer, _body, checks, _candles = preflight(revision)
    assert (answer["ok"], answer["code"], answer["message"]) == (False, "preflight_blocked", REVISION_CHANGED_MESSAGE)
    assert checks == []  # no order check was sent for the changed rules


# ---------------------------------------------------------------------------
# Research
# ---------------------------------------------------------------------------


def _research(home: Path, revision: str, **extra) -> dict:
    payload = {
        "revision_id": revision,
        "dataset_csv": str(_write_csv(home / "inputs", "bars.csv")),
        "venue": "kraken",
        "fee_bps": 10,
        "slippage_bps": 20,
        "from_ms": 0,
        "to_ms": 5 * HOUR_MS,
        **extra,
    }
    return JobManager(home=home)._default_runner({key: value for key, value in payload.items() if value is not None})


def _saved_research_revision(home: Path) -> str:
    store = StrategyDraftService(home)
    return store.create(_pack(strategy_id="synthetic-checked-revision"))["revision_id"]


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_research_run_refuses_a_revision_whose_file_changed(home: Path, change) -> None:
    revision = _saved_research_revision(home)
    change(StrategyDraftService(home).revision_path(revision))
    outcome = _research(home, revision)
    assert (outcome["ok"], outcome["code"], outcome["message"]) == (False, CHANGED["code"], CHANGED["message"])


def test_a_research_run_scores_the_checked_revision_even_if_the_file_is_replaced_after(home: Path, monkeypatch) -> None:
    revision = _saved_research_revision(home)
    path = StrategyDraftService(home).revision_path(revision)
    real = JobManager._resolve_pack_path

    def replaced_after(self, request_payload):
        answer = real(self, request_payload)
        _replace_with_other_rules(path)
        return answer

    monkeypatch.setattr(JobManager, "_resolve_pack_path", replaced_after)
    outcome = _research(home, revision)
    assert outcome["ok"] is True, outcome
    saved = _pack(strategy_id="synthetic-checked-revision")
    assert outcome["legacy_receipt"]["pack_sha256"] == receipt_pack_sha256(strip_editor(saved))
    assert outcome["run_identity"]["pack_sha256"] == receipt_pack_sha256(strip_editor(saved))


def test_a_sweep_walk_forward_or_batch_member_on_a_changed_revision_runs_nothing(home: Path) -> None:
    revision = _saved_research_revision(home)
    _replace_with_other_rules(StrategyDraftService(home).revision_path(revision))
    words = sweep_message(CHANGED["code"])
    assert "no trial ran" in words and words != sweep_message("job_failed")
    sweep = _research(
        home,
        revision,
        kind="research.sweep",
        selection_metric="total_return_pct",
        cost_scenarios=[{"fee_bps": 10, "slippage_bps": 20}],
        fee_bps=None,
        slippage_bps=None,
    )
    assert (sweep["ok"], sweep["code"], sweep["message"]) == (False, CHANGED["code"], words)
    walk = _research(
        home,
        revision,
        kind="research.walk_forward",
        selection_metric="total_return_pct",
        in_sample_bars=2,
        out_of_sample_bars=1,
    )
    assert (walk["ok"], walk["code"], walk["message"]) == (False, CHANGED["code"], words)
    member = JobManager(home=home)._run_batch_member(
        {"revision_id": revision, "dataset_csv": str(home / "inputs" / "bars.csv"), "venue": "kraken"}
    )
    assert (member.ok, member.code) == (False, CHANGED["code"])
    assert member_message(member.code).startswith("The saved revision's file has changed since it was saved.")


def test_a_sweep_runs_the_grid_of_the_checked_revision_even_if_the_file_is_replaced_after(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _sweep_inputs(home)
    store = StrategyDraftService(home)
    revision = store.create(json.loads(pack_path.read_text(encoding="utf-8")))["revision_id"]
    path = store.revision_path(revision)
    grown = json.loads(path.read_bytes())
    grown["parameters"] = [
        {"path": "risk.stop.pct", "type": "number", "values": [2, 3, 4, 5, 10, 20, 30, 50]},
        {"path": "risk.max_account_pct", "type": "integer", "values": [10, 20, 30, 40, 50, 60, 70, 100]},
    ]
    real = JobManager._resolve_pack_path

    def replaced_after(self, request_payload):
        answer = real(self, request_payload)
        path.write_bytes(_canonical(grown))  # a grid far over the trial cap, after the check
        return answer

    monkeypatch.setattr(JobManager, "_resolve_pack_path", replaced_after)
    outcome = JobManager(home=home)._default_runner(_sweep_payload(None, csv_path, stamps, revision_id=revision))
    assert outcome["ok"] is True, outcome  # the checked grid ran; the grown one would be refused as too large


def test_a_portfolio_names_the_pack_whose_revision_changed(home: Path) -> None:
    store = StrategyDraftService(home)
    first = store.create(_pack(strategy_id="synthetic-portfolio-a"))["revision_id"]
    changed = store.create(
        {**_pack(strategy_id="synthetic-portfolio-b"), "markets": [{"venue": "kraken", "pair": "ETHUSD"}]}
    )["revision_id"]
    _replace_with_other_rules(store.revision_path(changed))
    csv_path = str(_write_csv(home / "inputs", "bars.csv"))
    outcome = JobManager(home=home)._default_runner(
        {
            "kind": "research.portfolio",
            "packs": [
                {"revision_id": first, "dataset_csv": csv_path},
                {"revision_id": changed, "dataset_csv": csv_path},
            ],
            "starting_capital": "1000",
            "from_ms": 0,
            "to_ms": 5 * HOUR_MS,
        }
    )
    assert outcome["ok"] is False and outcome["code"] == CHANGED["code"], outcome
    assert outcome["message"].startswith("Pack 2: its saved revision's file has changed since it was saved."), outcome


def test_krell_research_tools_refuse_a_revision_whose_file_changed(home: Path) -> None:
    store = StrategyDraftService(home)
    intact = store.create(_pack(strategy_id="synthetic-compare", sma_len=2))["revision_id"]
    changed = store.create(_pack(strategy_id="synthetic-compare", sma_len=3))["revision_id"]
    _replace_with_other_rules(store.revision_path(changed))
    csv_path = str(_write_csv(home / "cache", "kraken__SUIUSD__1h.csv"))
    tools = McpTools(home, actor=CURSOR)
    backtest = tools.call("backtest", revision_id=changed, dataset_csv=csv_path, venue="kraken")
    assert (backtest["ok"], backtest["message"]) == (False, REVISION_CHANGED_MESSAGE), backtest
    core = AgentToolCore(home, clock=lambda: 1_700_000_000)
    register_research_tools(core)
    params = {"revision_ids": [intact, changed], "dataset_csv": csv_path, "venue": "kraken"}
    compare = core.call(CURSOR, "compare", params)
    assert compare["ok"] is False and REVISION_CHANGED_MESSAGE in json.dumps(compare), compare
    assert tools.call("backtest", revision_id=intact, dataset_csv=csv_path, venue="kraken")["ok"] is True


def test_krell_draft_and_validate_tools_refuse_a_revision_whose_file_changed(home: Path) -> None:
    store = StrategyDraftService(home)
    pack = _valid_pack_dict()
    revision = store.create(pack)["revision_id"]
    _replace_with_other_rules(store.revision_path(revision))
    tools = McpTools(home, actor=CURSOR)
    for name, params in {"validate": {"revision_id": revision}, "draft": {"pack": pack}}.items():
        answer = tools.call(name, **params)
        assert (answer["ok"], answer["message"]) == (False, REVISION_CHANGED_MESSAGE), (name, answer)
    assert store.get(revision)["state"] == "draft"  # nothing was approved


# ---------------------------------------------------------------------------
# Strategy files: export and import
# ---------------------------------------------------------------------------


def _bundle_revision(home: Path) -> tuple[str, bytes]:
    store = StrategyDraftService(home)
    revision = store.create(_valid_pack_dict())["revision_id"]
    store.validate(revision)
    return revision, strategy_bundle.export_bundle(home, "trend-follow", jobs=None)


def test_an_import_never_counts_a_changed_local_copy_as_already_saved(home: Path) -> None:
    revision, source = _bundle_revision(home)
    assert [row["action"] for row in strategy_bundle.dry_run(home, source)["revisions"]] == ["exists"]
    _replace_with_other_rules(StrategyDraftService(home).revision_path(revision))
    review = strategy_bundle.dry_run(home, source)
    assert [(row["revision_id"], row["action"], row["reason"]) for row in review["revisions"]] == [
        (revision, "left_out", "not_usable_here")
    ]


def test_an_export_refuses_a_strategy_with_a_revision_whose_file_changed(home: Path) -> None:
    revision, _source = _bundle_revision(home)
    path = StrategyDraftService(home).revision_path(revision)
    _replace_with_other_rules(path)
    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(home, "trend-follow", jobs=None)
    assert (refused.value.code, refused.value.status) == ("revision_changed", 409)
    assert refused.value.message.startswith(f"Revision {revision[:12]} saved ")
    assert "has changed since it was saved, so this strategy is not exported." in refused.value.message
    assert str(home) not in refused.value.message

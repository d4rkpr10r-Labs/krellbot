"""The live guardrails never say paper-only once the release allows live.

Deploy → Live guardrails reads ``GET /api/v1/operations/live-guardrails``
and the ``live.guardrails`` command, and shows each rail's message in
Details as the engine's words. While ``PAPER_ONLY_RELEASE`` is True the
release rail blocks with the release's paper-only copy, and every answer is
exactly what it was. Once the owner flips the flag (simulated with the
``live_capable_release`` fixture, never by editing the flag) the release
rail is off and carries the release's own words, the live risk disclosure
and the risk page, as the other API answers about the release do. Nothing
these answers or the journal hold says paper-only, by the same rule as
``test_release_copy_follows_the_live_flag.py``.

Only the words change. The rails, their order, ids, codes, which of them
block, the overall answer and what is journaled are pinned in full under
both flag states.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from starlette.responses import JSONResponse

from krellbot import __version__, release_policy
from krellbot.application import live_gate, live_guardrails
from krellbot.application.distribution_venues import QUALIFIED_LIVE_VENUES
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call
from tests.test_release_copy_follows_the_live_flag import PAPER_ONLY, RISK_URL

NOW = 1_700_000_000

PAPER_ONLY_TODAY = (
    f"v{__version__} is a paper-only release: live order send is disabled regardless of "
    "environment, stored keys, or authorization. This is temporary; an "
    "owner-approved code change can re-enable live trading."
)

# The plain words anywhere, case ignored, besides the copy rule above. An id
# joined with underscores (``paper_only_rail``) is neither.
PAPER_ONLY_ANYWHERE = re.compile(r"paper[- ]only", re.IGNORECASE)

READY_PACK = {
    "id": "ready-pack",
    "markets": [{"venue": "coinbase", "pair": "BTC-USD"}, {"venue": "kraken", "pair": "SUIUSD"}],
    "risk": {"max_account_pct": "2.5", "stop": {"type": "pct", "pct": 3}},
}
NO_STOP_PACK = {
    "id": "no-stop",
    "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
    "risk": {"max_account_pct": 0, "stop": {"type": "pct", "pct": 0}},
}


def _write_grant(home: Path, *, expires_at: int, venue: str, pair: str) -> None:
    path = live_gate.auth_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": "1",
                "granted_by": "operator",
                "expires_at": expires_at,
                "grants": [{"venue": venue, "pair": pair}],
            }
        ),
        encoding="utf-8",
    )


def _nothing(home: Path) -> None:
    del home


def _grant_coinbase(home: Path) -> None:
    _write_grant(home, expires_at=NOW + 3600, venue="coinbase", pair="BTC-USD")


def _kill_and_expire(home: Path) -> None:
    live_gate.engage_kill(home, reason="drill", now=NOW)
    _write_grant(home, expires_at=NOW - 10, venue="kraken", pair="SUIUSD")


# name: (venue, pack, prepare the home)
SCENARIOS = {
    "no_strategy": ("kraken", None, _nothing),
    "ready_strategy": ("coinbase", READY_PACK, _grant_coinbase),
    "everything_blocks": ("kraken", NO_STOP_PACK, _kill_and_expire),
}


# ---- each rail as the engine serves it -------------------------------------

RELEASE_RAIL_PAPER_ONLY = {
    "id": "paper_only_rail",
    "active": True,
    "blocking": True,
    "code": "live_disabled_paper_only_release",
    "message": PAPER_ONLY_TODAY,
    "detail": {"release_policy": "paper_only"},
}


def _release_rail_live_allowed() -> dict:
    """Off, never blocking, with the release's own words (the risk disclosure)."""
    return {
        "id": "paper_only_rail",
        "active": False,
        "blocking": False,
        "code": None,
        "message": release_policy.paper_only_message(),
        "detail": {"release_policy": "live_allowed"},
    }


KILL_CLEAR = {
    "id": "kill_switch",
    "active": True,
    "blocking": False,
    "code": None,
    "message": "kill switch clear",
    "detail": {"engaged": False, "reason": None, "engaged_at": None},
}
KILL_ENGAGED = {
    "id": "kill_switch",
    "active": True,
    "blocking": True,
    "code": "kill_switch_engaged",
    "message": "kill switch engaged: drill",
    "detail": {"engaged": True, "reason": "drill", "engaged_at": NOW},
}
NO_GRANT = {
    "id": "grant_expiry",
    "active": True,
    "blocking": True,
    "code": "live_not_authorized",
    "message": "no live grant on file",
    "detail": {"present": False, "expired": False, "expires_at": None, "active": False, "grants": []},
}
GRANT_ACTIVE = {
    "id": "grant_expiry",
    "active": True,
    "blocking": False,
    "code": None,
    "message": "live grant active",
    "detail": {
        "present": True,
        "expired": False,
        "expires_at": NOW + 3600,
        "active": True,
        "grants": [{"venue": "coinbase", "pair": "BTC-USD"}],
    },
}
GRANT_EXPIRED = {
    "id": "grant_expiry",
    "active": True,
    "blocking": True,
    "code": "grant_expired",
    "message": "live grant expired",
    "detail": {"present": True, "expired": True, "expires_at": NOW - 10, "active": False, "grants": []},
}
STOP_UNCHECKED = {
    "id": "stop_required",
    "active": True,
    "blocking": False,
    "code": None,
    "message": "live arm requires a pack stop (provide revision to check)",
    "detail": {"checked": False},
}
PCT_UNCHECKED = {
    "id": "max_account_pct",
    "active": True,
    "blocking": False,
    "code": None,
    "message": "live arm requires max_account_pct > 0 (provide revision to check)",
    "detail": {"checked": False},
}
STOP_OK = {
    "id": "stop_required",
    "active": True,
    "blocking": False,
    "code": None,
    "message": "pack stop present and positive",
    "detail": {"checked": True, "stop_present": True, "stop_ok": True},
}
PCT_OK = {
    "id": "max_account_pct",
    "active": True,
    "blocking": False,
    "code": None,
    "message": "max_account_pct=2.5",
    "detail": {"checked": True, "max_account_pct": "2.5", "max_account_pct_ok": True},
}
STOP_MISSING = {
    "id": "stop_required",
    "active": True,
    "blocking": True,
    "code": "stop_required",
    "message": "live arm requires a stop",
    "detail": {"checked": True, "stop_present": True, "stop_ok": False},
}
PCT_MISSING = {
    "id": "max_account_pct",
    "active": True,
    "blocking": True,
    "code": "max_account_pct_required",
    "message": "live arm requires max_account_pct > 0",
    "detail": {"checked": True, "max_account_pct": 0, "max_account_pct_ok": False},
}

KRAKEN_STOP = {
    "venue": "kraken",
    "mechanism": "attached_stop_loss",
    "qualification": "unqualified",
    "limit_buffer_bps": None,
    "expiry_seconds": None,
}
COINBASE_STOP = {
    "venue": "coinbase",
    "mechanism": "stop_limit_with_buffer",
    "qualification": "unqualified",
    "limit_buffer_bps": 50,
    "expiry_seconds": None,
}
READY_PACK_VIEW = {
    "pack_id": "ready-pack",
    "stop_present": True,
    "stop_ok": True,
    "max_account_pct": "2.5",
    "max_account_pct_ok": True,
}
NO_STOP_PACK_VIEW = {
    "pack_id": "no-stop",
    "stop_present": True,
    "stop_ok": False,
    "max_account_pct": 0,
    "max_account_pct_ok": False,
}


# Main's answers for today's paper-only release, written out.
PAPER_ONLY_ANSWERS = {
    "no_strategy": {
        "schema_version": "1",
        "venue": "kraken",
        "pair": None,
        "pack": None,
        "rails": [RELEASE_RAIL_PAPER_ONLY, KILL_CLEAR, NO_GRANT, STOP_UNCHECKED, PCT_UNCHECKED],
        "blocking_codes": ["live_disabled_paper_only_release", "live_not_authorized"],
        "ok": False,
        "code": "live_disabled_paper_only_release",
        "effect": "refused",
        "message": "live guardrails blocking: live_disabled_paper_only_release, live_not_authorized",
        "protective_stop": KRAKEN_STOP,
    },
    "ready_strategy": {
        "schema_version": "1",
        "venue": "coinbase",
        "pair": "BTC-USD",
        "pack": READY_PACK_VIEW,
        "rails": [RELEASE_RAIL_PAPER_ONLY, KILL_CLEAR, GRANT_ACTIVE, STOP_OK, PCT_OK],
        "blocking_codes": ["live_disabled_paper_only_release"],
        "ok": False,
        "code": "live_disabled_paper_only_release",
        "effect": "refused",
        "message": "live guardrails blocking: live_disabled_paper_only_release",
        "protective_stop": COINBASE_STOP,
    },
    "everything_blocks": {
        "schema_version": "1",
        "venue": "kraken",
        "pair": "SUIUSD",
        "pack": NO_STOP_PACK_VIEW,
        "rails": [RELEASE_RAIL_PAPER_ONLY, KILL_ENGAGED, GRANT_EXPIRED, STOP_MISSING, PCT_MISSING],
        "blocking_codes": [
            "live_disabled_paper_only_release",
            "kill_switch_engaged",
            "grant_expired",
            "stop_required",
            "max_account_pct_required",
        ],
        "ok": False,
        "code": "live_disabled_paper_only_release",
        "effect": "refused",
        "message": (
            "live guardrails blocking: live_disabled_paper_only_release, kill_switch_engaged, "
            "grant_expired, stop_required, max_account_pct_required"
        ),
        "protective_stop": KRAKEN_STOP,
    },
}


def _live_allowed_answers() -> dict[str, dict]:
    """Main's answers once live is allowed, written out; only the release rail's words differ."""
    release = _release_rail_live_allowed()
    return {
        "no_strategy": {
            "schema_version": "1",
            "venue": "kraken",
            "pair": None,
            "pack": None,
            "rails": [release, KILL_CLEAR, NO_GRANT, STOP_UNCHECKED, PCT_UNCHECKED],
            "blocking_codes": ["live_not_authorized"],
            "ok": False,
            "code": "live_not_authorized",
            "effect": "refused",
            "message": "live guardrails blocking: live_not_authorized",
            "protective_stop": KRAKEN_STOP,
        },
        "ready_strategy": {
            "schema_version": "1",
            "venue": "coinbase",
            "pair": "BTC-USD",
            "pack": READY_PACK_VIEW,
            "rails": [release, KILL_CLEAR, GRANT_ACTIVE, STOP_OK, PCT_OK],
            "blocking_codes": [],
            "ok": True,
            "code": "ok",
            "effect": "unchanged",
            "message": "live guardrails clear",
            "protective_stop": COINBASE_STOP,
        },
        "everything_blocks": {
            "schema_version": "1",
            "venue": "kraken",
            "pair": "SUIUSD",
            "pack": NO_STOP_PACK_VIEW,
            "rails": [release, KILL_ENGAGED, GRANT_EXPIRED, STOP_MISSING, PCT_MISSING],
            "blocking_codes": ["kill_switch_engaged", "grant_expired", "stop_required", "max_account_pct_required"],
            "ok": False,
            "code": "kill_switch_engaged",
            "effect": "refused",
            "message": (
                "live guardrails blocking: kill_switch_engaged, grant_expired, stop_required, max_account_pct_required"
            ),
            "protective_stop": KRAKEN_STOP,
        },
    }


# ---- helpers ------------------------------------------------------------------


def _served(answer: dict) -> bytes:
    """The bytes the API routes send for ``answer``."""
    return JSONResponse(answer).body


def _texts(value) -> list[str]:
    """Every key and string value in an answer."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for k, v in value.items() for t in (*_texts(k), *_texts(v))]
    if isinstance(value, list):
        return [t for v in value for t in _texts(v)]
    return []


def _paper_only_claims(value) -> list[str]:
    return [t for t in _texts(value) if PAPER_ONLY.search(t) or PAPER_ONLY_ANYWHERE.search(t)]


def _journal(home: Path) -> list[dict]:
    journal_dir = home / "journal"
    if not journal_dir.is_dir():
        return []
    return [
        json.loads(line)
        for path in sorted(journal_dir.glob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _evaluate(home: Path, scenario: str) -> dict:
    venue, pack, prepare = SCENARIOS[scenario]
    prepare(home)
    return live_guardrails.evaluate(home, venue=venue, pack_data=pack, journal=True, now=NOW)


def _journaled(scenario: str, expected: dict) -> list[dict]:
    """One refusal record per blocking rail, in rail order, with the rail's message."""
    venue, pack, _prepare = SCENARIOS[scenario]
    pack_id = "-" if pack is None else pack["id"]
    return [
        {
            "ts": NOW,
            "kind": "tick",
            "venue": venue,
            "pack": pack_id,
            "bar_ts": 0,
            "detail": {
                "reason": "live_refused",
                "code": rail["code"],
                "pair": expected["pair"],
                "source": "live_guardrails",
                "message": rail["message"],
            },
        }
        for rail in expected["rails"]
        if rail["blocking"]
    ]


def _session(app, token: str) -> tuple[list[tuple[str, str]], str]:
    csrf = _bootstrap_and_get_csrf(app, token)
    session_value = next(iter(app.state.krellbot.sessions.keys()))
    headers = [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        ("Cookie", f"krellbot_session={session_value}"),
    ]
    return headers, csrf


def _api_read(app, headers: list[tuple[str, str]], venue: str) -> bytes:
    status, _h, body, _c = asgi_call(
        app, method="GET", path=f"/api/v1/operations/live-guardrails?venue={venue}", headers=headers
    )
    assert status == 200, body
    return body


def _api_evaluate(app, headers: list[tuple[str, str]], csrf: str, venue: str) -> bytes:
    payload = json.dumps(
        {"schema_version": "1", "command": "live.guardrails", "payload": {"venue": venue, "journal": True}}
    ).encode("utf-8")
    status, _h, body, _c = asgi_call(
        app,
        method="POST",
        path="/api/v1/commands",
        body=payload,
        headers=[
            *headers,
            ("X-Krellbot-CSRF", csrf),
            ("Content-Type", "application/json"),
            ("Content-Length", str(len(payload))),
        ],
    )
    assert status == 200, body
    return body


# ---- once live is allowed ------------------------------------------------------


def test_the_release_rail_carries_the_live_risk_disclosure_once_live_is_allowed(
    home: Path, live_capable_release
) -> None:
    rail = live_guardrails.snapshot(home, venue="kraken", now=NOW).to_dict()["rails"][0]
    assert rail["id"] == "paper_only_rail"
    assert (rail["active"], rail["blocking"], rail["code"]) == (False, False, None)
    assert rail["message"] == release_policy.paper_only_message()
    assert f"v{__version__} allows live trading" in rail["message"]
    assert rail["message"].rstrip().endswith(RISK_URL), rail["message"]
    assert _paper_only_claims(rail) == []


def test_no_guardrails_answer_says_paper_only_once_live_is_allowed(home: Path, live_capable_release) -> None:
    app = _build_app(home, bootstrap_token="boot-guardrails-live-allowed")
    headers, csrf = _session(app, "boot-guardrails-live-allowed")
    for venue in sorted(QUALIFIED_LIVE_VENUES):
        read = json.loads(_api_read(app, headers, venue))
        evaluation = json.loads(_api_evaluate(app, headers, csrf, venue))
        assert read["venue"] == evaluation["venue"] == venue
        assert _paper_only_claims(read) == [], venue
        assert _paper_only_claims(evaluation) == [], venue

    for scenario, (venue, pack, prepare) in SCENARIOS.items():
        scenario_home = home / scenario
        scenario_home.mkdir()
        prepare(scenario_home)
        answer = live_guardrails.evaluate(scenario_home, venue=venue, pack_data=pack, journal=True, now=NOW)
        assert _paper_only_claims(answer) == [], scenario

    journal = _journal(home)
    assert journal, "the blocking rails were journaled"
    assert _paper_only_claims(journal) == []


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_live_allowed_answers_keep_every_decision(home: Path, live_capable_release, scenario: str) -> None:
    body = _evaluate(home, scenario)
    expected = {**_live_allowed_answers()[scenario]}
    expected["journaled_codes"] = expected["blocking_codes"]

    assert body == expected
    assert _served(body) == _served(expected)
    assert _journal(home) == _journaled(scenario, expected)


def test_live_allowed_api_answers_keep_every_decision(home: Path, live_capable_release) -> None:
    app = _build_app(home, bootstrap_token="boot-guardrails-live-allowed-api")
    headers, csrf = _session(app, "boot-guardrails-live-allowed-api")
    expected = _live_allowed_answers()["no_strategy"]

    assert _api_read(app, headers, "kraken") == _served(expected)
    assert _api_evaluate(app, headers, csrf, "kraken") == _served(
        {**expected, "journaled_codes": ["live_not_authorized"]}
    )
    assert [(r["detail"]["code"], r["detail"]["message"]) for r in _journal(home)] == [
        ("live_not_authorized", "no live grant on file")
    ]


# ---- today's paper-only release -------------------------------------------------


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_paper_only_answers_are_unchanged(home: Path, scenario: str) -> None:
    assert release_policy.PAPER_ONLY_RELEASE is True
    body = _evaluate(home, scenario)
    expected = {**PAPER_ONLY_ANSWERS[scenario]}
    expected["journaled_codes"] = expected["blocking_codes"]

    assert body == expected
    assert _served(body) == _served(expected)
    journal = _journal(home)
    assert journal == _journaled(scenario, expected)
    assert journal[0]["detail"]["message"] == PAPER_ONLY_TODAY


def test_paper_only_api_answers_are_unchanged_byte_for_byte(home: Path) -> None:
    assert release_policy.PAPER_ONLY_RELEASE is True
    app = _build_app(home, bootstrap_token="boot-guardrails-paper-only-api")
    headers, csrf = _session(app, "boot-guardrails-paper-only-api")
    expected = PAPER_ONLY_ANSWERS["no_strategy"]

    assert _api_read(app, headers, "kraken") == _served(expected)
    assert _api_evaluate(app, headers, csrf, "kraken") == _served(
        {**expected, "journaled_codes": ["live_disabled_paper_only_release", "live_not_authorized"]}
    )
    assert [(r["detail"]["code"], r["detail"]["message"]) for r in _journal(home)] == [
        ("live_disabled_paper_only_release", PAPER_ONLY_TODAY),
        ("live_not_authorized", "no live grant on file"),
    ]

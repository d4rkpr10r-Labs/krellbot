"""Upgrade keeps the home.

Installing a newer build over an older one with the release archive's
installer keeps ``KRELLBOT_HOME`` byte for byte: the armed runs (paper, live
and prediction), the journal, the outbox, the licence, the live grants and the
scheduler entry. The scheduler entry names the launcher in the install folder,
so the next tick runs the new build, and the replaced build stays in
``Krellbot.old``. The new build then reads everything the old one left.

Rolling back to the previous build reads the same home when it holds only
paper and prediction state; neither ever raises the live-state marker. A home
with live state follows M46.C9: once the new build records it, the installer
refuses the older build and leaves the install and the home as they were.

The frozen smoke gains an upgrade step from the previous published archive:
the previous build paper-arms, the new build lists that arm without deleting
anything the previous build wrote, the previous build reads the home again,
and the new build disarms the arm.

The installer runs for real under bash with stub payloads, and the home is
written through the engine's own APIs. A build is simulated in-process by
patching ``krellbot.__version__`` and ``PAPER_ONLY_RELEASE``, as the downgrade
suite does; ``PAPER_ONLY_RELEASE`` stays True in source. Every venue and
provider is a fake.
"""

from __future__ import annotations

import gc
import hashlib
import json
import os
import subprocess
import sys
import zipfile
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.live_grant import write_grant

import krellbot
from krellbot import journal as kb_journal
from krellbot import license as kb_license
from krellbot import release_policy
from krellbot import service as kb_service
from krellbot.application import live_gate
from krellbot.application.prediction_runs import PredictionRuns
from krellbot.config import ArmedPack, Config, load_config, save_config
from krellbot.execution.obligations import read_obligations
from krellbot.service.supervise import resolve_owner
from krellbot.storage import live_marker
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox
from tests.test_ci_smoke_frozen_paper import _fake_bundle, _load_helper
from tests.test_downgrade_never_strands_a_live_position import _install, _linux_host, _payload, _tree
from tests.test_event_paper_ledger import FEES, market
from tests.test_event_paper_ledger import NOW as MARKET_NOW

REPO_ROOT = Path(__file__).resolve().parent.parent
SMOKE = REPO_ROOT / "scripts" / "ci_smoke_frozen_paper.py"
EXAMPLE_PACK = REPO_ROOT / "docs" / "example-pack.json"

PREVIOUS = "1.0.0-rc.1"
NEWER = "1.0.0"
VENUE = "kraken"
LIVE_PAIR = "SUIUSD"
PAPER_PAIR = "ETHUSD"
PACK = "upgrade-keeps-home"
LOST_COID = "upgrade-lost-entry"
RUN_ID = "forecast"
NOW = 1_700_000_000
UPGRADE_RC = 17


# ---- builds -------------------------------------------------------------------------------


def _build(monkeypatch: pytest.MonkeyPatch, *, version: str, paper_only: bool) -> None:
    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", paper_only)
    monkeypatch.setattr(krellbot, "__version__", version)


# ---- the home ------------------------------------------------------------------------------


def _pack(home: Path) -> Path:
    pack = {
        "schema_version": 1,
        "id": PACK,
        "version": "1.0.0",
        "label": "Upgrade keeps the home",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": VENUE, "pair": LIVE_PAIR}, {"venue": VENUE, "pair": PAPER_PAIR}],
    }
    path = home / "packs" / f"{PACK}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pack), encoding="utf-8")
    return path


def _armed(home: Path, *, mode: str, pair: str) -> ArmedPack:
    return ArmedPack(
        pack_path=str(_pack(home)),
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version="1.0.0",
        venue=VENUE,
        pair=pair,
        cap=Decimal(100),
        stop=Decimal(5),
        mode=mode,
        starting_cash=Decimal(1000) if mode == "paper" else None,
        requires_license=False,
        armed_at_ts=1,
    )


def _journal(mode: str, pair: str) -> None:
    kb_journal.append(
        {
            "ts": 1,
            "kind": "tick",
            "venue": VENUE,
            "pack": PACK,
            "bar_ts": 3_600_000,
            "detail": {"pair": pair, "mode": mode, "reason": "entry", "entry_qty": "5", "exit_qty": "0"},
        }
    )


class _PublicData:
    """A prediction provider's public data, read in-process."""

    def get_paper_market(self, market_id):
        return replace(market(ticker=market_id, observed_at_ms=MARKET_NOW + 17))

    def get_paper_fees(self, market_id):
        return FEES

    def get_book(self, market_id):
        return {
            "provider": "kalshi",
            "market_id": market_id,
            "observed_at_ms": MARKET_NOW + 19,
            "yes_bids": [{"price": "0.30", "quantity": "9"}],
            "yes_asks": [{"price": "0.41", "quantity": "3"}],
            "no_bids": [],
            "no_asks": [],
        }


def _predictions(home: Path) -> PredictionRuns:
    return PredictionRuns(home, {"kalshi": _PublicData()}, clock_ms=lambda: MARKET_NOW + 17)


def _arm_prediction(home: Path) -> None:
    (home / "run").mkdir(parents=True, exist_ok=True)
    (home / "run" / "prediction-runs.enabled").write_text("", encoding="utf-8")
    _predictions(home).command(
        "arm",
        {
            "run_id": RUN_ID,
            "provider": "kalshi",
            "market_id": "BINARY",
            "capital": "10.00",
            "quantity": "2.31",
            "minimum_edge": "0.02",
            "probability_yes": "0.77",
            "source": "Synthetic forecast",
            "as_of_ms": MARKET_NOW,
            "expires_at_ms": MARKET_NOW + 1_000_000,
        },
    )


def _commit_lost_live_entry(home: Path) -> None:
    """A live entry whose reply was lost: unresolved, so it is reconciled and never resent."""
    body = json.dumps({"kind": "entry", "qty": "5", "stop": "6", "pair": LIVE_PAIR}, sort_keys=True)
    store = OperationalStore(home / "ops.sqlite")
    store.connect()

    def reply_lost(_coid: str, _body: str) -> None:
        raise OSError("connection reset before the reply")

    with pytest.raises(OSError):
        Outbox(store).dispatch(LOST_COID, body, reply_lost, mode="live", venue=VENUE)


def _schedule(home: Path, user: Path, install: Path) -> None:
    """The hourly scheduler entry, written as the workstation writes it from the installed build."""
    assert kb_service.install(home, executable=str(install / "krellbot"), write_root=user) == 0


def _paper_and_prediction_home(home: Path, user: Path, install: Path) -> None:
    save_config(home, Config(armed=[_armed(home, mode="paper", pair=PAPER_PAIR)]))
    _journal("paper", PAPER_PAIR)
    _arm_prediction(home)
    kb_license.write_cache(home, status="active", period_end=NOW + 86_400, grace_until=NOW + 172_800)
    _schedule(home, user, install)


def _full_home(home: Path, user: Path, install: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Everything a live-capable build leaves: paper, live and prediction runs and their records."""
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=VENUE, pair=LIVE_PAIR)
    # As run.arm and run's live commit do: the marker first, then the record.
    live_marker.raise_marker(home, VENUE, {live_marker.REASON_ARM, live_marker.REASON_OUTBOX_INTENT})
    save_config(
        home,
        Config(
            armed=[_armed(home, mode="paper", pair=PAPER_PAIR), _armed(home, mode="live", pair=LIVE_PAIR)],
            live_first_armed=True,
        ),
    )
    _journal("paper", PAPER_PAIR)
    _journal("live", LIVE_PAIR)
    _commit_lost_live_entry(home)
    _arm_prediction(home)
    kb_license.write_cache(home, status="active", period_end=NOW + 86_400, grace_until=NOW + 172_800)
    _schedule(home, user, install)


def _arms(home: Path) -> list[tuple[str, str, str]]:
    return sorted((a.pack_id, a.pair, a.mode) for a in load_config(home).armed)


def _runs(home: Path) -> list[tuple[str, str]]:
    return [(run["run_id"], run["market_id"]) for run in _predictions(home).status()["runs"]]


def _settled(home: Path) -> dict[str, bytes]:
    """Every file in the home, once every SQLite connection the test opened is closed.

    A store closes its connection when it is collected, and closing the last
    one folds the write-ahead log into ``ops.sqlite``. Collecting first keeps
    that fold from landing between two snapshots of the home.
    """
    gc.collect()
    assert not [p.name for p in home.rglob("*-wal")], "a store is still open"
    return _tree(home)


# ---- the install --------------------------------------------------------------------------


def _homes(tmp_path: Path, where: str) -> tuple[Path, Path, Path | None]:
    """The user's home, the data home and the KRELLBOT_HOME the installer sees."""
    user = tmp_path / "user"
    user.mkdir()
    if where == "default":
        data = user / ".krellbot"
        data.mkdir()
        return user, data, None
    data = tmp_path / "elsewhere" / "data home"
    data.mkdir(parents=True)
    return user, data, data


def _install_folder(user: Path) -> Path:
    return user / ".local" / "share" / "Krellbot"


def _version(launcher: Path) -> str:
    proc = subprocess.run([str(launcher), "--version"], capture_output=True, text=True, check=True, timeout=30)
    return proc.stdout.strip()


def _ticks_with(user: Path) -> Path:
    """The executable the hourly scheduler entry runs."""
    service = (user / ".config" / "systemd" / "user" / "krellbot-tick.service").read_text(encoding="utf-8")
    [line] = [line for line in service.splitlines() if line.startswith("ExecStart=")]
    executable, command = line.removeprefix("ExecStart=").rsplit(" ", 1)
    assert command == "tick"
    return Path(executable)


def _point_at(monkeypatch: pytest.MonkeyPatch, user: Path, data: Path) -> None:
    monkeypatch.setenv("KRELLBOT_HOME", str(data))
    monkeypatch.setenv("HOME", str(user))
    monkeypatch.setattr("pathlib.Path.home", lambda: user)


# ---- upgrade ------------------------------------------------------------------------------


@pytest.mark.parametrize("where", ["default", "krellbot_home"])
def test_an_upgrade_keeps_the_home_the_armed_runs_and_the_scheduler_entry(tmp_path, monkeypatch, where):
    _linux_host()
    user, data, krellbot_home = _homes(tmp_path, where)
    _point_at(monkeypatch, user, data)
    previous = _payload(tmp_path / "previous" / "krellbot", version=PREVIOUS)
    assert _install(previous, user, krellbot_home=krellbot_home).returncode == 0
    install = _install_folder(user)
    _build(monkeypatch, version=PREVIOUS, paper_only=False)
    _full_home(data, user, install, monkeypatch)
    arms, runs = _arms(data), _runs(data)
    home_before = _settled(data)
    units_before = _tree(user / ".config")

    proc = _install(_payload(tmp_path / "newer" / "krellbot", version=NEWER), user, krellbot_home=krellbot_home)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _settled(data) == home_before, "the installer never writes or deletes anything in the data home"
    assert _tree(user / ".config") == units_before, "the scheduler entry is left as it was"
    assert _version(install / "krellbot") == NEWER
    assert _version(Path(f"{install}.old") / "krellbot") == PREVIOUS, "the replaced build stays beside it"
    assert _ticks_with(user) == install / "krellbot", "the scheduler entry is the one written before the upgrade"
    assert _version(_ticks_with(user)) == NEWER, "the existing scheduler entry now runs the new build"
    owner = resolve_owner(data)
    assert owner["executable"] == str(install / "krellbot") and owner["krellbot_home"] == str(data)

    # The new build reads everything the previous one left.
    _build(monkeypatch, version=NEWER, paper_only=False)
    assert not live_marker.guard(data).blocked
    assert arms == [(PACK, PAPER_PAIR, "paper"), (PACK, LIVE_PAIR, "live")]
    assert _arms(data) == arms
    assert _runs(data) == runs == [(RUN_ID, "BINARY")]
    assert [o.coid for o in read_obligations(data).unresolved] == [LOST_COID]
    modes = [r["detail"]["mode"] for r in kb_journal.read_records_lenient(data) if r.get("kind") == "tick"]
    assert modes == ["paper", "live"]
    assert live_gate.read_authorization(data, now=NOW) == [(VENUE, LIVE_PAIR)]
    assert kb_license.read_cache(data)["status"] == "active"


# ---- rollback -----------------------------------------------------------------------------


@pytest.mark.parametrize("capability", ["live", "paper"])
def test_a_rollback_reads_a_home_that_holds_only_paper_and_prediction_state(tmp_path, monkeypatch, capability):
    _linux_host()
    user, data, _ = _homes(tmp_path, "default")
    _point_at(monkeypatch, user, data)
    assert _install(_payload(tmp_path / "newer" / "krellbot", version=NEWER), user).returncode == 0
    install = _install_folder(user)
    _build(monkeypatch, version=NEWER, paper_only=False)
    _paper_and_prediction_home(data, user, install)
    assert _predictions(data).command("tick", {"run_id": RUN_ID, "request_id": "first"})
    assert not live_marker.marker_path(data).exists(), "paper and prediction state never raise the marker"
    arms, runs = _arms(data), _runs(data)
    home_before = _settled(data)
    assert arms == [(PACK, PAPER_PAIR, "paper")] and runs == [(RUN_ID, "BINARY")]

    proc = _install(_payload(tmp_path / "previous" / "krellbot", version=PREVIOUS, capability=capability), user)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _settled(data) == home_before
    assert _version(install / "krellbot") == PREVIOUS
    assert _version(Path(f"{install}.old") / "krellbot") == NEWER
    assert _ticks_with(user) == install / "krellbot", "the scheduler entry is unchanged"
    assert _version(_ticks_with(user)) == PREVIOUS, "the existing scheduler entry now runs the previous build"

    _build(monkeypatch, version=PREVIOUS, paper_only=capability == "paper")
    assert not live_marker.guard(data).blocked
    assert _arms(data) == arms
    assert _runs(data) == runs
    modes = [r["detail"]["mode"] for r in kb_journal.read_records_lenient(data) if r.get("kind") == "tick"]
    assert modes == ["paper"]
    assert kb_license.read_cache(data)["status"] == "active"


def test_a_rollback_over_live_state_the_new_build_recorded_is_refused(tmp_path, monkeypatch):
    _linux_host()
    user, data, _ = _homes(tmp_path, "default")
    _point_at(monkeypatch, user, data)
    assert _install(_payload(tmp_path / "previous" / "krellbot", version=PREVIOUS), user).returncode == 0
    install = _install_folder(user)
    _build(monkeypatch, version=PREVIOUS, paper_only=False)
    _full_home(data, user, install, monkeypatch)
    assert _install(_payload(tmp_path / "newer" / "krellbot", version=NEWER), user).returncode == 0
    # The new build's live tick sees the arm's open position: the marker now names it.
    _build(monkeypatch, version=NEWER, paper_only=False)
    live_marker.raise_marker(data, VENUE, {live_marker.REASON_POSITION})
    assert json.loads(live_marker.marker_path(data).read_text(encoding="utf-8"))["oldest_build"] == NEWER
    home_before = _settled(data)
    installed = _tree(install)

    proc = _install(_payload(tmp_path / "rollback" / "krellbot", version=PREVIOUS), user)

    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "Install refused:" in proc.stderr
    assert f"only Krellbot {NEWER} or later can manage" in proc.stderr
    assert "stays there" in proc.stderr
    assert _settled(data) == home_before
    assert _tree(install) == installed
    assert _version(install / "krellbot") == NEWER


# ---- the frozen smoke's upgrade step ------------------------------------------------------

_SHIM = """
import os
import sys
from pathlib import Path

KEEPS = {keeps!r}
FORMAT = {fmt!r}
STATUS_DELETES = {status_deletes!r}

args = sys.argv[1:]
cmd = args[0] if args else ""
HOME = Path(os.environ["KRELLBOT_HOME"])
arm = HOME / KEEPS
LINE = "trend-follow 1.0.0 kraken SUIUSD cap=25 stop=5 mode=paper requires_license=False"

if cmd == "arm":
    arm.write_text("paper", encoding="utf-8")
    with (HOME / "journal.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("{{}}\\n")
    print("armed trend-follow 1.0.0 on kraken SUIUSD")
    raise SystemExit(0)

if cmd == "status":
    if STATUS_DELETES:
        (HOME / STATUS_DELETES).unlink(missing_ok=True)
    if not arm.exists():
        print("no armed packs")
        raise SystemExit(0)
    stored = arm.read_text(encoding="utf-8")
    if stored == "paper" or (FORMAT == "v2" and stored == "v2:paper"):
        if FORMAT == "v2":
            arm.write_text("v2:paper", encoding="utf-8")
        print(LINE)
        raise SystemExit(0)
    print("config unreadable", file=sys.stderr)
    raise SystemExit(1)

if cmd == "disarm":
    if not arm.exists():
        print("not armed: kraken SUIUSD")
        raise SystemExit(1)
    arm.unlink()
    print("disarmed kraken SUIUSD")
    raise SystemExit(0)

print("unexpected command: " + cmd)
raise SystemExit(2)
"""


# What a build does with ``user-policy.json``, shared by both kinds of shim.
# ``READS`` is the policy schemas the build arms under; a paper arm over any
# other refuses with the engine's message and journals ``user_policy_invalid``,
# as v0.9.9 does over a schema "3" file. ``workstation`` serves the loopback
# API the Settings screen uses: the shell's bootstrap token, the session, and
# ``GET``/``PUT /api/v1/user-policy``. A save that sends back the digest it read
# writes schema "3", as this build's engine does (D17).
_POLICY_LAYER = """
import hashlib as _hashlib
import json as _json
import socketserver as _socketserver
from http.server import BaseHTTPRequestHandler as _Handler, ThreadingHTTPServer as _ThreadingServer


class _Server(_ThreadingServer):
    # HTTPServer.server_bind looks the host up with socket.getfqdn, which can
    # stall for longer than the smoke waits on macOS runners. Name it instead.
    def server_bind(self):
        _socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


READS = __READS__
KEEPS_LIMIT = __KEEPS_LIMIT__
STATUS_TOUCHES_POLICY = __STATUS_TOUCHES_POLICY__
_POLICY = HOME / "user-policy.json"
_DEFAULT = {"schema_version": "2", "allow_paper_arm": True, "allow_live": True, "allow_key_export": False,
            "agents": {"max_agent_arms": 3}}

if cmd == "status" and STATUS_TOUCHES_POLICY and _POLICY.exists():
    _POLICY.write_text(_POLICY.read_text(encoding="utf-8") + " ", encoding="utf-8")

if cmd == "arm" and "--mode" in args and args[args.index("--mode") + 1] == "paper" and _POLICY.exists():
    if _json.loads(_POLICY.read_text(encoding="utf-8")).get("schema_version") not in READS:
        with (HOME / "journal.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(_json.dumps({"kind": "refusal", "action": "paper_arm", "code": "user_policy_invalid"}) + "\\n")
        print("user policy file is invalid; fail closed", file=sys.stderr)
        raise SystemExit(2)

if cmd == "workstation":
    globals().get("_diag", lambda: None)()

    def _read():
        if not _POLICY.exists():
            return _json.loads(_json.dumps(_DEFAULT)), "absent"
        raw = _POLICY.read_bytes()
        policy = _json.loads(raw)
        if not KEEPS_LIMIT:
            policy["agents"] = dict(_DEFAULT["agents"])
        return policy, _hashlib.sha256(raw).hexdigest()

    class _Api(_Handler):
        def log_message(self, *a):
            pass

        def _send(self, status, body, cookie=None, ctype="application/json"):
            data = body if isinstance(body, bytes) else _json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            if cookie:
                self.send_header("Set-Cookie", "krellbot_session=" + cookie + "; HttpOnly; Path=/; SameSite=strict")
            self.end_headers()
            self.wfile.write(data)

        def _allowed(self, csrf):
            if not self.headers.get("Origin", "").startswith("http://127.0.0.1:"):
                return False
            if "krellbot_session=s1" not in (self.headers.get("Cookie") or ""):
                return False
            return not csrf or self.headers.get("X-Krellbot-CSRF") == "c1"

        def _json_body(self):
            return _json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")

        def do_GET(self):
            if self.path == "/":
                shell = b'<!doctype html><html><head><meta name="krellbot-bootstrap" content="tok&amp;1"></head></html>'
                return self._send(200, shell, ctype="text/html")
            if self.path == "/api/v1/user-policy" and self._allowed(False):
                policy, digest = _read()
                return self._send(200, {"ok": True, "code": "ok", "policy": dict(policy, schema_version="2"),
                                        "digest": digest})
            return self._send(403, {"detail": "session required"})

        def do_POST(self):
            body = self._json_body()
            origin = self.headers.get("Origin", "").startswith("http://127.0.0.1:")
            if self.path == "/api/v1/session/bootstrap" and origin and body.get("token") == "tok&1":
                return self._send(200, {"csrf_token": "c1"}, cookie="s1")
            return self._send(403, {"detail": "wrong token"})

        def do_PUT(self):
            if self.path != "/api/v1/user-policy" or not self._allowed(True):
                return self._send(403, {"detail": "csrf required"})
            body = self._json_body()
            if body.get("expected_digest") != _read()[1]:
                return self._send(409, {"ok": False, "code": "user_policy_changed"})
            _POLICY.write_text(_json.dumps(dict(body["policy"], schema_version="3")), encoding="utf-8")
            return self._send(200, {"ok": True, "code": "user_policy_updated"})

    _srv = _Server(("127.0.0.1", int(args[args.index("--port") + 1])), _Api)
    print("Workstation running at http://127.0.0.1:%d/" % _srv.server_address[1], flush=True)
    try:
        _srv.serve_forever()
    except KeyboardInterrupt:
        pass
    raise SystemExit(0)
"""

# The policy schemas a build from before schema "3" reads (v0.9.9), and this build's.
OLD_READS = ("1", "2")
NEW_READS = ("1", "2", "3")


def _with_policy(text: str, marker: str, *, reads: tuple[str, ...], keeps_limit: bool, touches: bool) -> str:
    assert marker in text, "the shim changed shape; put the policy layer back before its commands"
    layer = (
        _POLICY_LAYER.replace("__READS__", repr(reads))
        .replace("__KEEPS_LIMIT__", repr(keeps_limit))
        .replace("__STATUS_TOUCHES_POLICY__", repr(touches))
    )
    return text.replace(marker, layer + marker, 1)


def _shim(
    path: Path,
    *,
    keeps: str = "armed.txt",
    fmt: str = "v1",
    status_deletes: str | None = None,
    reads: tuple[str, ...] = NEW_READS,
    keeps_limit: bool = True,
    status_touches_policy: bool = False,
) -> Path:
    """A build that answers arm, status, disarm and the Settings API, keeping its paper arm in ``keeps``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = _SHIM.format(keeps=keeps, fmt=fmt, status_deletes=status_deletes)
    text = _with_policy(
        text, '\nif cmd == "arm":\n', reads=reads, keeps_limit=keeps_limit, touches=status_touches_policy
    )
    path.write_text(text, encoding="utf-8")
    return path


def _bundle(tmp_path: Path, *, reads: tuple[str, ...]) -> Path:
    """The frozen smoke's fake bundle, which also keeps a user policy and serves the Settings API."""
    shim = _fake_bundle(tmp_path)
    text = shim.read_text(encoding="utf-8")
    shim.write_text(
        _with_policy(text, '\nif cmd == "lint":\n', reads=reads, keeps_limit=True, touches=False), encoding="utf-8"
    )
    return shim


def _context(helper, tmp_path: Path, new: Path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    pack = workdir / "pack.json"
    pack.write_bytes(EXAMPLE_PACK.read_bytes())
    log = workdir / "smoke.log"
    # Python 3.10 on Windows cannot start without SYSTEMROOT, so keep the
    # system variables the shims' interpreter needs and nothing else.
    base_env = {k: v for k, v in os.environ.items() if k in {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT"}}
    return helper._Context(
        binary=new, home=tmp_path / "home", workdir=workdir, pack=pack, log_path=log, base_env=base_env
    )


def test_the_upgrade_step_passes_when_the_new_build_keeps_the_previous_builds_home(tmp_path, capsys):
    helper = _load_helper()
    ctx = _context(helper, tmp_path, _shim(tmp_path / "new" / "krellbot.py"))

    helper._phase_upgrade(ctx, _shim(tmp_path / "previous" / "krellbot.py", reads=OLD_READS), baseline="v0.9.9")

    out = capsys.readouterr().out
    assert "ok: upgrade" in out
    assert "refused to arm with 'user policy file is invalid; fail closed' as expected" in out
    home = ctx.workdir / "upgrade-home"
    assert (home / "journal.jsonl").is_file()
    assert not (home / "armed.txt").exists(), "the new build disarmed its arm"
    policy = json.loads((home / "user-policy.json").read_text(encoding="utf-8"))
    assert policy["schema_version"] == "3" and policy["agents"]["max_agent_arms"] == 2
    refusals = [json.loads(row) for row in (home / "journal.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {"kind": "refusal", "action": "paper_arm", "code": "user_policy_invalid"} in refusals
    log = ctx.log_path.read_text(encoding="utf-8")
    assert log.index(str(tmp_path / "previous")) < log.index(str(tmp_path / "new"))


@pytest.mark.parametrize(
    ("new", "words"),
    [
        ({"keeps": "armed-elsewhere.txt"}, "the new build did not list the paper arm the previous build saved"),
        (
            {"status_deletes": "journal.jsonl"},
            "the new build deleted files the previous build wrote: ['journal.jsonl']",
        ),
        ({"fmt": "v2"}, "the previous build, rolled back over the new build's home, did not list the paper arm"),
    ],
    ids=["loses-the-arm", "deletes-a-file", "rewrites-it-for-itself"],
)
def test_the_upgrade_step_fails_when_the_new_build_does_not_keep_the_home(tmp_path, new, words):
    helper = _load_helper()
    ctx = _context(helper, tmp_path, _shim(tmp_path / "new" / "krellbot.py", **new))

    with pytest.raises(helper.SmokeFailure) as failure:
        helper._phase_upgrade(ctx, _shim(tmp_path / "previous" / "krellbot.py", reads=OLD_READS), baseline="v0.9.9")

    assert failure.value.returncode == UPGRADE_RC
    assert words in str(failure.value)


@pytest.mark.parametrize(
    ("previous", "new", "words"),
    [
        (
            {"reads": NEW_READS},
            {},
            "the previous build, rolled back over a policy the new build saved, was expected to refuse",
        ),
        (
            {"reads": OLD_READS, "status_touches_policy": True},
            {},
            "the previous build changed the user-policy.json the new build saved",
        ),
        ({"reads": OLD_READS}, {"keeps_limit": False}, "reads an agent limit of 3, not the 2 it saved"),
    ],
    ids=["previous-arms-anyway", "previous-rewrites-the-policy", "limit-lost-on-roll-forward"],
)
def test_the_upgrade_step_fails_when_a_settings_save_does_not_survive_the_rollback(tmp_path, previous, new, words):
    helper = _load_helper()
    ctx = _context(helper, tmp_path, _shim(tmp_path / "new" / "krellbot.py", **new))

    with pytest.raises(helper.SmokeFailure) as failure:
        helper._phase_upgrade(ctx, _shim(tmp_path / "previous" / "krellbot.py", **previous), baseline="v0.9.9")

    assert failure.value.returncode == UPGRADE_RC
    assert words in str(failure.value)


def test_the_upgrade_step_expects_a_rollback_arm_once_the_previous_release_reads_the_saved_policy(tmp_path, capsys):
    helper = _load_helper()
    ctx = _context(helper, tmp_path, _shim(tmp_path / "new" / "krellbot.py"))

    helper._phase_upgrade(ctx, _shim(tmp_path / "previous" / "krellbot.py", reads=NEW_READS), baseline="v1.0.0-beta.3")

    assert "the previous build listed and disarmed the arm and armed again" in capsys.readouterr().out


def test_once_the_previous_release_should_read_the_saved_policy_a_refusal_fails_the_upgrade_step(tmp_path):
    helper = _load_helper()
    ctx = _context(helper, tmp_path, _shim(tmp_path / "new" / "krellbot.py"))

    with pytest.raises(helper.SmokeFailure) as failure:
        helper._phase_upgrade(
            ctx, _shim(tmp_path / "previous" / "krellbot.py", reads=OLD_READS), baseline="v1.0.0-beta.3"
        )

    assert failure.value.returncode == UPGRADE_RC
    assert "the previous build, rolled back, could not paper-arm after the new build's Settings save" in str(
        failure.value
    )


def _archive(path: Path, members: dict[str, Path]) -> Path:
    """A zip whose member names are kept exactly as given, as a hostile archive's would be."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for name, source in members.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (source.stat().st_mode & 0xFFFF) << 16
            zf.writestr(info, source.read_bytes())
    return path


def _run_smoke(
    tmp_path: Path, binary: Path, *extra: str, fixture: tuple[Path, str] | None = None
) -> subprocess.CompletedProcess:
    command = [str(SMOKE)]
    if fixture is not None:
        # Register only this generated ZIP inside the child test process.
        archive, release = fixture
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        command = [
            "-c",
            (
                f"import sys; sys.path.insert(0, {str(SMOKE.parent)!r}); "
                "import ci_smoke_frozen_paper as smoke; "
                f"smoke._ROLLBACK_BASELINES[{digest!r}] = {release!r}; "
                "raise SystemExit(smoke.main())"
            ),
        ]
    return subprocess.run(
        [
            sys.executable,
            *command,
            "--binary",
            str(binary),
            "--home",
            str(tmp_path / "fresh-home"),
            "--workdir",
            str(tmp_path / "work"),
            "--pack",
            str(EXAMPLE_PACK),
            *extra,
        ],
        capture_output=True,
        check=False,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )


@pytest.mark.parametrize(("release", "reads"), [("v0.9.9", OLD_READS), ("v1.0.0-beta.3", NEW_READS)])
def test_the_frozen_smoke_upgrades_from_the_previous_published_archive(tmp_path, release, reads):
    new = _bundle(tmp_path / "new", reads=NEW_READS)
    previous = _bundle(tmp_path / "previous", reads=reads)
    archive = _archive(tmp_path / "published" / "krellbot-linux-x86_64.zip", {"krellbot.py": previous})

    proc = _run_smoke(tmp_path, new, "--previous-archive", str(archive), fixture=(archive, release))

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"rollback baseline: {release}" in proc.stdout
    assert "ok: upgrade" in proc.stdout
    assert "PASS: frozen paper first-use gate" in proc.stdout
    unpacked = tmp_path / "work" / "previous" / "krellbot.py"
    assert unpacked.read_bytes() == previous.read_bytes()
    diag = (tmp_path / "work" / "upgrade-home" / "diag.jsonl").read_text(encoding="utf-8").splitlines()
    ran = [Path(json.loads(row)["bundle_dir"]).resolve() for row in diag]
    assert unpacked.parent.resolve() in ran and (tmp_path / "work" / "runtime").resolve() in ran


def test_unknown_bytes_under_a_published_name_fail_before_extraction_or_launch(tmp_path):
    previous = _bundle(tmp_path / "previous", reads=NEW_READS)
    archive = _archive(tmp_path / "published" / "krellbot-linux-x86_64.zip", {"krellbot.py": previous})
    proc = _run_smoke(tmp_path, _fake_bundle(tmp_path / "new"), "--previous-archive", str(archive))

    assert proc.returncode == UPGRADE_RC, proc.stdout + proc.stderr
    assert f"unknown rollback baseline: SHA-256 {hashlib.sha256(archive.read_bytes()).hexdigest()}" in proc.stderr
    for directory in ("previous", "runtime", "upgrade-home"):
        assert not (tmp_path / "work" / directory).exists()


def test_the_frozen_smoke_skips_the_upgrade_step_without_a_previous_archive(tmp_path):
    proc = _run_smoke(tmp_path, _fake_bundle(tmp_path / "new"))

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "skip: upgrade (no --previous-archive given)" in proc.stdout


@pytest.mark.parametrize(
    ("members", "words"),
    [
        ({"../escaped/krellbot.py": None}, "the previous archive holds an unsafe member: '../escaped/krellbot.py'"),
        ({"/abs/krellbot.py": None}, "the previous archive holds an unsafe member: '/abs/krellbot.py'"),
        ({"README.txt": None}, "has no Krellbot launcher"),
    ],
    ids=["parent-path", "absolute-path", "no-launcher"],
)
def test_the_frozen_smoke_refuses_a_previous_archive_it_cannot_use(tmp_path, members, words):
    filler = tmp_path / "filler.txt"
    filler.write_text("x", encoding="utf-8")
    archive = _archive(tmp_path / "published" / "previous.zip", {name: filler for name in members})

    proc = _run_smoke(tmp_path, _fake_bundle(tmp_path / "new"), "--previous-archive", str(archive))

    assert proc.returncode == UPGRADE_RC, proc.stdout + proc.stderr
    assert words in proc.stderr
    assert not (tmp_path / "escaped").exists() and not (tmp_path / "work" / "escaped").exists()
    assert not (tmp_path / "work" / "upgrade-home").exists(), "no build ran"


def test_the_frozen_smoke_refuses_a_missing_previous_archive_before_any_launch(tmp_path):
    proc = _run_smoke(tmp_path, _fake_bundle(tmp_path / "new"), "--previous-archive", str(tmp_path / "absent.zip"))

    assert proc.returncode == UPGRADE_RC, proc.stdout + proc.stderr
    assert "previous archive not found" in proc.stderr
    assert not (tmp_path / "work").exists()


def test_the_upgrade_step_runs_after_the_live_refusal_and_before_the_mcp_phase(tmp_path, monkeypatch):
    helper = _load_helper()
    calls: list[str] = []
    phases = ("validate", "arm", "status", "disarm", "workstation", "live_refusal", "upgrade", "mcp")
    for name in (f"_phase_{phase}" for phase in phases):
        monkeypatch.setattr(helper, name, lambda *a, _name=name, **k: calls.append(_name))
    monkeypatch.setattr(helper, "_extract_previous", lambda archive, workdir: (archive, "v0.9.9"))
    archive = tmp_path / "previous.zip"
    archive.write_bytes(b"not read: phases are recorded")
    bundle = tmp_path / "dist" / "krellbot"
    (bundle / "_internal").mkdir(parents=True)
    binary = bundle / ("krellbot.exe" if sys.platform == "win32" else "krellbot")
    binary.write_bytes(b"not run: phases are recorded")
    args = helper._parse_args(
        [
            "--binary",
            str(binary),
            "--home",
            str(tmp_path / "home"),
            "--workdir",
            str(tmp_path / "work"),
            "--pack",
            str(EXAMPLE_PACK),
            "--previous-archive",
            str(archive),
        ]
    )

    assert helper._run(args) == 0

    assert calls[-3:] == ["_phase_live_refusal", "_phase_upgrade", "_phase_mcp"]


# ---- rolling back a home with per-market operator grants ---------------------


SECOND_GRANT = "XRPUSD"


def _grant_market(home: Path, pair: str, now: int, seconds: int) -> None:
    result = live_gate.grant_authorization(
        home, venue=VENUE, pair=pair, expires_at=now + seconds, confirmation="LIVE", now=now
    )
    assert result.ok, result.message


def _check_two_expiries(home: Path, now: int) -> None:
    assert set(live_gate.read_authorization(home, now=now + 3599)) == {(VENUE, LIVE_PAIR), (VENUE, SECOND_GRANT)}
    assert live_gate.read_authorization(home, now=now + 3600) == [(VENUE, SECOND_GRANT)]
    assert live_gate.read_authorization(home, now=now + 7199) == [(VENUE, SECOND_GRANT)]
    assert live_gate.read_authorization(home, now=now + 7200) == []


def _windows_previous_installer(tmp_path: Path, user: Path, data: Path) -> subprocess.CompletedProcess:
    """Run the PowerShell guard with a real version probe and sandbox both special folders."""
    from tests.test_downgrade_never_strands_a_live_position import WINDOWS_PS1

    source = tmp_path / "previous"
    (source / "_internal").mkdir(parents=True)
    # Unlike the Linux installer, PowerShell resolves these through the OS
    # profile, ignoring HOME. Keep even a regressed installer inside tmp_path.
    script = WINDOWS_PS1.read_text(encoding="utf-8")
    for folder, env_name in (("LocalApplicationData", "LOCALAPPDATA"), ("Programs", "APPDATA")):
        lookup = f"[Environment]::GetFolderPath('{folder}')"
        assert script.count(lookup) == 1
        script = script.replace(lookup, f"$env:TEST_{env_name}")
    (source / WINDOWS_PS1.name).write_text(script, encoding="utf-8")
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "PSMODULEPATH", "PATHEXT", "COMSPEC"}
    }
    env.update(KRELLBOT_HOME=str(data), TEST_LOCALAPPDATA=str(user / "Local"), TEST_APPDATA=str(user))
    stub = """
    public class Payload {
        public static void Main(string[] args) {
            System.Console.WriteLine(args[0] == "--version" ? "VERSION" : "live");
        }
    }
    """.replace("VERSION", PREVIOUS)
    (source / "Payload.cs").write_text(stub, encoding="ascii")
    ps = ["powershell.exe", "-NoProfile", "-NonInteractive"]
    subprocess.run(
        [
            *ps,
            "-Command",
            (
                "$ErrorActionPreference = 'Stop'; "
                r"Add-Type -Path .\Payload.cs -OutputType ConsoleApplication -OutputAssembly .\krellbot.exe"
            ),
        ],
        cwd=source,
        env=env,
        check=True,
        timeout=60,
    )
    assert _version(source / "krellbot.exe") == PREVIOUS
    return subprocess.run(
        [*ps, "-File", WINDOWS_PS1.name],
        check=False,
        cwd=source,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize("marker_build", [PREVIOUS, NEWER])
def test_market_grants_protect_a_position_and_its_stop_from_the_previous_installer(
    tmp_path, monkeypatch, fresh_keyring, marker_build
):
    import time

    from tests import test_downgrade_never_strands_a_live_position as position

    if sys.platform != "win32":
        _linux_host()
    user, data, _ = _homes(tmp_path, "default")
    _point_at(monkeypatch, user, data)
    if sys.platform == "win32":
        launcher = user / "Local" / "Krellbot" / "krellbot.exe"
        launcher.parent.mkdir(parents=True)
        launcher.write_bytes(b"current build")
    else:
        assert _install(_payload(tmp_path / "current", version=NEWER), user).returncode == 0
        launcher = _install_folder(user) / "krellbot"
        assert _version(launcher) == NEWER
    assert kb_service.install(data, executable=str(launcher), write_root=user) == 0
    _build(monkeypatch, version=marker_build, paper_only=False)
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    now = int(time.time())
    if marker_build == PREVIOUS:
        write_grant(data, venue=VENUE, pair=LIVE_PAIR, expires_at=now + 3600)
    else:
        _grant_market(data, LIVE_PAIR, now, 3600)
    save_config(data, Config(armed=[position._armed(data, mode="live")]))
    position._seed_owned(data)
    venue = position._Venue(base=position.OWNED, resting_stop=position.ENTRY_STOP)
    venue.mode = "live"
    assert position._tick(data, venue, position.HOLD) == 0
    assert venue.placed() == []
    assert position._marker(data)["oldest_build"] == marker_build
    assert position._marker(data)["venues"] == {VENUE: ["arm", "position", "stop"]}

    _build(monkeypatch, version=NEWER, paper_only=False)
    _grant_market(data, SECOND_GRANT, now, 7200)
    assert position._marker(data)["oldest_build"] == NEWER
    assert position._marker(data)["venues"] == {VENUE: ["arm", "position", "stop"]}
    _check_two_expiries(data, now)
    before = _settled(user)
    if sys.platform == "win32":
        proc = _windows_previous_installer(tmp_path, user, data)
    else:
        proc = _install(_payload(tmp_path / "previous", version=PREVIOUS, capability="live"), user)
    words = proc.stdout + proc.stderr
    assert proc.returncode == 1, words
    assert f"this archive is Krellbot {PREVIOUS}" in words
    assert f"reinstall Krellbot {NEWER} or later" in words
    assert f"Any stop resting at {VENUE} stays there" in words
    assert _settled(user) == before, "refusal must preserve the install, launcher, scheduler and entire data home"


def test_paper_only_rollback_and_reinstall_preserve_both_market_grants(tmp_path, monkeypatch, fresh_keyring):
    from krellbot import run
    from tests import test_downgrade_never_strands_a_live_position as position
    from tests.fixtures.one_grant_per_home import live_gate as old_gate
    from tests.fixtures.one_grant_per_home import live_guardrails as old_rails

    _linux_host()
    user, data, _ = _homes(tmp_path, "default")
    _point_at(monkeypatch, user, data)
    current = _payload(tmp_path / "current", version=NEWER)
    assert _install(current, user).returncode == 0
    _build(monkeypatch, version=NEWER, paper_only=False)
    _paper_and_prediction_home(data, user, _install_folder(user))
    _grant_market(data, LIVE_PAIR, NOW, 3600)
    _grant_market(data, SECOND_GRANT, NOW, 7200)
    _check_two_expiries(data, NOW)
    assert not live_marker.marker_path(data).exists()
    saved = live_gate.auth_path(data).read_bytes()
    older = _payload(tmp_path / "older", version=PREVIOUS, capability="paper")
    assert _install(older, user).returncode == 0
    assert _version(_ticks_with(user)) == PREVIOUS

    # The installer payload is a stub. Exercise the actual previous readers
    # in-process alongside the unchanged paper arm and disarm paths.
    with monkeypatch.context() as previous:
        _build(previous, version=PREVIOUS, paper_only=True)
        previous.setattr(old_rails, "live_gate", old_gate)
        previous.setattr(run, "live_gate", old_gate)
        assert old_gate.live_status(data, now=NOW)["authorized"] == []
        rails = old_rails.snapshot(data, venue=VENUE, now=NOW).rails
        [grant] = [rail for rail in rails if rail.id == "grant_expiry"]
        assert grant.blocking and grant.code == "live_not_authorized"
        assert (
            old_gate.check_live_send(data, venue=VENUE, pair=LIVE_PAIR, now=NOW).code
            == old_gate.CODE_PAPER_ONLY_RELEASE
        )
        assert position._arm_paper(data) == 0
        assert run.status(home=data) == 0
        assert (position.PACK, LIVE_PAIR, "paper") in _arms(data)
        assert run.disarm_pack(venue=VENUE, pair=LIVE_PAIR, home=data) == 0
        assert _arms(data) == [(PACK, PAPER_PAIR, "paper")]
    assert live_gate.auth_path(data).read_bytes() == saved
    assert _install(current, user).returncode == 0
    assert _version(_ticks_with(user)) == NEWER
    _check_two_expiries(data, NOW)
    assert live_gate.auth_path(data).read_bytes() == saved

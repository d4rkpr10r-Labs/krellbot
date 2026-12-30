"""CI helper: v0.9.6 frozen paper first-use smoke.

This is the release gate's runtime proof: it executes the *actual*
PyInstaller-built binary, relocated outside the checkout, against a fresh
isolated home. Nothing in this helper imports application modules or reads
the checkout's resources at runtime; the binary is copied into a scratch
runtime directory and launched with a stripped environment.

The gate has eight phases. All but ``upgrade`` are mandatory for a real bundle:

1. ``validate`` — ``krellbot lint <example pack>`` exits 0 and prints
   ``ok``. This reads the bundled ``krellbot/pack/schema.json`` through
   ``importlib.resources``, so a missing package-data file fails here.
2. ``paper arm`` — arm the same pack for paper with a fixed balance.
3. ``paper status`` — the armed record is present with ``mode=paper``.
4. ``disarm`` — the record is removed and a follow-up status is empty.
5. ``workstation`` — launch the built shell on loopback and require a
   ``200`` index carrying the ``krellbot-bootstrap`` meta tag. A ``404``
   with ``shell_not_built`` is a FAILURE; the release must not ship an
   unbuilt shell.
6. ``live refusal`` — with ``KRELLBOT_ENABLE_LIVE=1`` and an operator
   authorization file naming the exact venue/pair, a live arm attempt
   must hard-refuse as paper-only and leave no live arm behind.
7. ``upgrade`` — with ``--previous-archive`` (the previous published zip for
   this platform), the previous build paper-arms the pack in a fresh home of
   its own. The new build must then list that arm without deleting any file
   the previous build wrote. After a Settings save, v0.9.9 must refuse
   schema 3 and beta.3 must re-arm and disarm. Unknown ZIPs fail before
   launch. Without the option the phase prints ``skip: upgrade``.
8. ``mcp`` — start ``krellbot mcp`` and talk to it over stdio as an MCP
   client does: ``initialize``, ``notifications/initialized``, then
   ``tools/list``. The server must answer as ``krellbot`` with a version,
   list every tool ``docs/mcp.md`` documents, and exit 0 when the client
   closes stdin. A real bundle always runs this phase. A ``.py`` test shim
   runs it only with ``--mcp``, because the older shims have no MCP server.

The live-refusal phase intentionally depends on the v0.9.6 paper-only
policy implemented in a separate worktree. Until that policy is merged,
this phase is red on the current base and the helper exits non-zero. Do
not weaken it: the release is paper-only regardless of environment.

Environment isolation
---------------------

The child env drops ``PYTHONPATH`` / ``PYTHONHOME`` / ``PYTHONSTARTUP``,
all ``KRELLBOT_*`` variables, venue credential variables (``KRAKEN_*``,
``COINBASE_*``, ``BINANCE_*`` and friends) and anything that looks like a
token/secret/key file. ``HOME``, ``USERPROFILE`` and the XDG directories
point at the fresh home; ``KRELLBOT_HOME`` does too. The keyring backend
is forced to the always-failing backend so a real OS keychain cannot be
read. Only the loopback workstation socket is contacted.

Usage (CI):
    python scripts/ci_smoke_frozen_paper.py \
        --binary dist/krellbot/krellbot \
        --home "$RUNNER_TEMP/frozen-paper-home" \
        --workdir "$RUNNER_TEMP/frozen-paper-work" \
        --pack docs/example-pack.json \
        --previous-archive "$RUNNER_TEMP/previous/krellbot-linux-x86_64.zip"

Exit 0 only when every phase passes. Every failure prints a ``::error::``
line and preserves captured output under ``--log`` / ``--workdir``.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import html
import http.client
import http.cookies
import json
import os
import queue
import re
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

PAPER_ONLY_RELEASE_MARKER = "paper-only release"
PAPER_ONLY_RELEASE_CODE = "live_disabled_paper_only_release"

_VENUE = "kraken"
_PAIR = "SUIUSD"
_PACK_ID = "trend-follow"
_PAPER_BALANCE = "1000"
_WORKSTATION_URL_RE = re.compile(r"http://127\.0\.0\.1:(\d+)/")
_BOOTSTRAP_MARKER = "krellbot-bootstrap"

# Return codes (kept distinct so CI logs identify the failed phase).
_RC_VALIDATE = 10
_RC_ARM = 11
_RC_STATUS = 12
_RC_DISARM = 13
_RC_WORKSTATION = 14
_RC_LIVE = 15
_RC_MCP = 16
_RC_UPGRADE = 17

# The newest MCP revision a client negotiates with ``initialize``. The
# mcp 2.3.0 SDK names it ``LATEST_HANDSHAKE_VERSION``. Its newer
# ``LATEST_PROTOCOL_VERSION`` (2026-07-28) uses a per-request envelope and
# has no ``initialize``.
MCP_PROTOCOL_VERSION = "2025-11-25"
MCP_SERVER_NAME = "krellbot"
MCP_CLIENT_NAME = "krellbot-frozen-smoke"
# The MCP-only reads of the workstation's own evidence, then its drafts (read tools too, which change nothing),
# which docs/mcp.md lists after the other read tools.
MCP_WORKSTATION_TOOLS = (
    "watchlist",
    "forecasts",
    "experiment",
    "paper_risk",
    "why_different",
    "draft_watchlist",
    "draft_forecast",
    "draft_experiment",
    "draft_paper_risk",
)
# Every tool in the docs/mcp.md tools table, in its order.
# tests/test_frozen_build_collects_mcp.py keeps the two in step.
MCP_DOCUMENTED_TOOLS = (
    "read",
    "positions",
    "journal_recent",
    "alerts",
    "unresolved_orders",
    "market_snapshot",
    "prediction_markets",
    "prediction_market",
    "prediction_paper_status",
    "prediction_pack_schema",
    "catalogue",
    "explain_bar",
    "tour_step",
    *MCP_WORKSTATION_TOOLS,
    "draft",
    "validate",
    "backtest",
    "compare",
    "load_candles",
    "paper_arm",
    "pause_entries",
    "resume_entries",
    "disarm",
)
_MCP_TIMEOUT = 60.0
_MCP_EXIT_TIMEOUT = 10.0

_CREDENTIAL_PREFIXES = (
    "COINBASE_",
    "KRAKEN_",
    "BINANCE_",
    "BYBIT_",
    "OKX_",
    "KUCOIN_",
    "KRELLBOT_",
)
_CREDENTIAL_SUFFIXES = (
    "_KEY",
    "_SECRET",
    "_KEYFILE",
    "_TOKEN",
    "_PASSWORD",
    "_PASSWD",
    "_API_KEY",
    "_PRIVATE_KEY",
)
_DROP_PYTHON_VARS = frozenset(
    {
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "PYTHONUSERBASE",
        "PYTHONEXECUTABLE",
        "PYTHONKEYRING_BACKEND",
        "PYTHON_KEYRING_BACKEND",
    }
)


class SmokeFailure(RuntimeError):
    """A release-gate phase failed with a human-readable reason."""

    def __init__(self, message: str, *, returncode: int = 1) -> None:
        super().__init__(message)
        self.returncode = returncode


def _child_env(
    base: Mapping[str, str],
    home: Path,
    *,
    enable_live: str = "0",
) -> dict[str, str]:
    """Return a credential-free environment rooted at ``home``.

    We deliberately drop the *whole* ``KRELLBOT_*`` namespace and rebuild
    only the two knobs this smoke needs. That prevents a developer's real
    ``KRELLBOT_HOME``, API base, key path, or future live switch from
    leaking into the released binary.
    """
    home = Path(home)
    keep: dict[str, str] = {}
    for name, value in base.items():
        upper = name.upper()
        if upper in _DROP_PYTHON_VARS:
            continue
        if upper.startswith(_CREDENTIAL_PREFIXES):
            continue
        if upper.endswith(_CREDENTIAL_SUFFIXES):
            continue
        keep[name] = value

    keep["HOME"] = str(home)
    keep["USERPROFILE"] = str(home)
    keep["XDG_CONFIG_HOME"] = str(home / ".config")
    keep["XDG_DATA_HOME"] = str(home / ".local" / "share")
    keep["XDG_CACHE_HOME"] = str(home / ".cache")
    keep["KRELLBOT_HOME"] = str(home)
    keep["KRELLBOT_ENABLE_LIVE"] = enable_live
    keep["PYTHON_KEYRING_BACKEND"] = "keyring.backends.fail.Keyring"
    keep["PYTHONUNBUFFERED"] = "1"
    keep["PYTHONDONTWRITEBYTECODE"] = "1"
    keep["PYTHONNOUSERSITE"] = "1"
    # The only network path is the loopback workstation socket; make sure
    # an inherited proxy cannot intercept it.
    keep["NO_PROXY"] = "127.0.0.1,localhost"
    keep["no_proxy"] = "127.0.0.1,localhost"
    return keep


def _binary_argv(binary: Path) -> list[str]:
    """Return argv tokens for launching ``binary``.

    Production always passes the real PyInstaller executable. Tests pass
    a ``.py`` shim; on Windows ``CreateProcess`` cannot execute a shebang
    script, so we launch it with the current interpreter.
    """
    if binary.suffix.lower() == ".py":
        return [sys.executable, str(binary)]
    return [str(binary)]


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _assert_outside_checkout(repo_root: Path, *paths: Path) -> None:
    for path in paths:
        if _is_within(path, repo_root):
            raise SmokeFailure(
                f"refusing to run the frozen smoke inside the checkout: {path} is under {repo_root}. "
                "Pass --home/--workdir/--log paths outside the repository so the runtime cannot borrow "
                "source modules or resources."
            )


def _prepare_fresh_dir(path: Path, *, label: str) -> None:
    path = Path(path)
    if path.exists():
        if not path.is_dir():
            raise SmokeFailure(f"{label} path exists and is not a directory: {path}")
        if any(path.iterdir()):
            raise SmokeFailure(
                f"{label} is not fresh (non-empty): {path}. The frozen first-use smoke requires a "
                "fresh isolated home and workdir; remove it or pick a new path."
            )
    else:
        path.mkdir(parents=True)
    if os.name == "posix":
        try:
            path.chmod(0o700)
        except OSError:
            pass


def _stage_runtime(binary: Path, workdir: Path) -> Path:
    """Relocate the executable/bundle into ``workdir/runtime``.

    A PyInstaller one-dir build is copied wholesale so its ``_internal``
    data travels with it. That makes the runtime self-contained and
    proves it does not resolve package data from the checkout. Test shims
    (``.py``) are copied as a single file for the same reason.
    """
    runtime = workdir / "runtime"
    if runtime.exists():
        raise SmokeFailure(f"runtime staging directory already exists: {runtime}")
    if binary.suffix.lower() == ".py":
        runtime.mkdir()
        staged = runtime / binary.name
        shutil.copy2(binary, staged)
        return staged

    bundle = binary.parent
    if not (bundle / "_internal").is_dir():
        raise SmokeFailure(
            f"not a PyInstaller one-dir bundle: {bundle} has no _internal directory. "
            "Build the release with scripts/freeze.py and pass dist/krellbot/krellbot."
        )
    shutil.copytree(bundle, runtime, symlinks=True)
    staged = runtime / binary.name
    if not staged.is_file():
        raise SmokeFailure(f"staged executable missing after copy: {staged}")
    return staged


def _append_log(log_path: Path, argv: list[str], proc: subprocess.CompletedProcess[str]) -> None:
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"\n$ {' '.join(argv)}\n")
        if proc.stdout:
            fh.write(proc.stdout)
            if not proc.stdout.endswith("\n"):
                fh.write("\n")
        if proc.stderr:
            fh.write(proc.stderr)
            if not proc.stderr.endswith("\n"):
                fh.write("\n")
        fh.write(f"[exit {proc.returncode}]\n")


@dataclass
class _Context:
    binary: Path
    home: Path
    workdir: Path
    pack: Path
    log_path: Path
    base_env: Mapping[str, str]

    def run(
        self,
        args: list[str],
        *,
        enable_live: str = "0",
        timeout: float = 180.0,
    ) -> subprocess.CompletedProcess[str]:
        argv = [*_binary_argv(self.binary), *args]
        try:
            proc = subprocess.run(
                argv,
                cwd=str(self.workdir),
                env=_child_env(self.base_env, self.home, enable_live=enable_live),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SmokeFailure(f"frozen binary timed out after {timeout:.0f}s: {' '.join(args)}") from exc
        except OSError as exc:
            raise SmokeFailure(f"could not launch frozen binary {self.binary}: {exc}") from exc
        _append_log(self.log_path, argv, proc)
        return proc

    def child_env(self, *, enable_live: str = "0") -> dict[str, str]:
        return _child_env(self.base_env, self.home, enable_live=enable_live)


def _combined(proc: subprocess.CompletedProcess[str]) -> str:
    return (proc.stdout or "") + "\n" + (proc.stderr or "")


def _require_ok(proc: subprocess.CompletedProcess[str], *, phase: str, rc: int) -> None:
    if proc.returncode != 0:
        raise SmokeFailure(
            f"{phase} failed (exit {proc.returncode}; expected 0).\n"
            f"stdout:\n{proc.stdout or ''}\nstderr:\n{proc.stderr or ''}",
            returncode=rc,
        )


def _phase_validate(ctx: _Context) -> None:
    proc = ctx.run(["lint", str(ctx.pack)], timeout=120)
    _require_ok(proc, phase="strategy validate (krellbot lint)", rc=_RC_VALIDATE)
    lines = [line.strip() for line in (proc.stdout or "").splitlines()]
    if "ok" not in lines:
        raise SmokeFailure(
            "strategy validate did not print 'ok'; the bundled pack schema or validator is broken.\n"
            f"stdout:\n{proc.stdout or ''}\nstderr:\n{proc.stderr or ''}",
            returncode=_RC_VALIDATE,
        )
    print("ok: strategy validate -> ok (schema resolved from the bundled runtime)")


def _phase_arm(ctx: _Context) -> None:
    proc = ctx.run(
        [
            "arm",
            str(ctx.pack),
            "--venue",
            _VENUE,
            "--mode",
            "paper",
            "--paper-balance",
            _PAPER_BALANCE,
        ],
        timeout=120,
    )
    _require_ok(proc, phase="paper arm", rc=_RC_ARM)
    out = proc.stdout or ""
    if "armed " not in out or _PACK_ID not in out:
        raise SmokeFailure(
            f"paper arm did not report an armed {_PACK_ID} pack.\nstdout:\n{out}\nstderr:\n{proc.stderr or ''}",
            returncode=_RC_ARM,
        )
    print(f"ok: paper arm -> {_PACK_ID} armed on {_VENUE} {_PAIR}")


def _phase_status(ctx: _Context, *, expect_armed: bool) -> None:
    proc = ctx.run(["status", "--venue", _VENUE], timeout=60)
    _require_ok(proc, phase="paper status", rc=_RC_STATUS)
    out = proc.stdout or ""
    if expect_armed:
        required = (_PACK_ID, "mode=paper", _VENUE, _PAIR)
        missing = [token for token in required if token not in out]
        if missing:
            raise SmokeFailure(
                f"paper status missing {missing!r}.\nstdout:\n{out}\nstderr:\n{proc.stderr or ''}",
                returncode=_RC_STATUS,
            )
        print(f"ok: paper status -> {_PACK_ID} {_VENUE} {_PAIR} mode=paper")
    else:
        if "no armed packs" not in out:
            raise SmokeFailure(
                f"expected no armed packs after disarm/live refusal.\nstdout:\n{out}\nstderr:\n{proc.stderr or ''}",
                returncode=_RC_STATUS,
            )
        print("ok: paper status -> no armed packs")


def _phase_disarm(ctx: _Context) -> None:
    proc = ctx.run(["disarm", "--venue", _VENUE, "--pair", _PAIR], timeout=60)
    _require_ok(proc, phase="disarm", rc=_RC_DISARM)
    if "disarmed" not in (proc.stdout or ""):
        raise SmokeFailure(
            f"disarm did not confirm removal.\nstdout:\n{proc.stdout or ''}\nstderr:\n{proc.stderr or ''}",
            returncode=_RC_DISARM,
        )
    _phase_status(ctx, expect_armed=False)
    print(f"ok: disarm -> {_VENUE} {_PAIR} removed")


def _stop_process(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        stop_signal = signal.CTRL_BREAK_EVENT
    else:
        stop_signal = signal.SIGINT
    try:
        proc.send_signal(stop_signal)
    except (ProcessLookupError, OSError, ValueError):
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


@contextlib.contextmanager
def _running_workstation(ctx: _Context, *, returncode: int) -> Iterator[int]:
    """Launch ``ctx``'s workstation on a free loopback port and yield the port.

    Failures raise :class:`SmokeFailure` with ``returncode``. The process
    never outlives the ``with`` block.
    """
    argv = [*_binary_argv(ctx.binary), "workstation", "--port", "0"]
    popen_kwargs: dict[str, object] = {
        "cwd": str(ctx.workdir),
        "env": ctx.child_env(),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["preexec_fn"] = os.setsid

    try:
        proc = subprocess.Popen(argv, **popen_kwargs)  # type: ignore[arg-type]
    except OSError as exc:
        raise SmokeFailure(f"could not launch workstation: {exc}", returncode=returncode) from exc

    lines: queue.Queue[str] = queue.Queue()

    def _drain() -> None:
        assert proc.stdout is not None
        try:
            with ctx.log_path.open("a", encoding="utf-8") as fh:
                for line in proc.stdout:
                    fh.write(line)
                    fh.flush()
                    lines.put(line)
        except (OSError, ValueError):
            pass

    reader = threading.Thread(target=_drain, name="frozen-paper-workstation-reader", daemon=True)
    reader.start()

    url: str | None = None
    deadline = time.monotonic() + 25.0
    try:
        while time.monotonic() < deadline:
            try:
                line = lines.get(timeout=0.05)
            except queue.Empty:
                if proc.poll() is not None:
                    break
                continue
            match = _WORKSTATION_URL_RE.search(line)
            if match:
                url = match.group(0)
                break

        if url is None:
            raise SmokeFailure(
                "workstation never printed a loopback URL within 25s. The shell is not built or the "
                "launcher refused to bind; a 404 shell_not_built response is never a pass.\n"
                f"See {ctx.log_path}",
                returncode=returncode,
            )

        yield int(_WORKSTATION_URL_RE.search(url).group(1))  # type: ignore[union-attr]
    finally:
        _stop_process(proc)
        reader.join(timeout=5.0)
        # Close the pipe explicitly: Windows keeps the handle open if the
        # parent leaves it for the GC, which can make pytest's tmp-dir
        # cleanup fail with WinError 32.
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except (OSError, ValueError):
            pass


def _get_shell(port: int, *, returncode: int) -> tuple[int, str]:
    """GET the workstation's ``/`` and return ``(status, body)``."""
    body = ""
    status = 0
    # The launcher prints the URL once its listener is handed to the
    # server runtime. On slower native runners that can still race the
    # first connect; retry briefly on connection errors rather than
    # turning a startup race into a false release failure.
    deadline = time.monotonic() + 15.0
    last_error: OSError | http.client.HTTPException | None = None
    while time.monotonic() < deadline:
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/", headers={"Host": f"127.0.0.1:{port}"})
            response = conn.getresponse()
            status = response.status
            body = response.read().decode("utf-8", errors="replace")
            conn.close()
            last_error = None
            break
        except (OSError, http.client.HTTPException) as exc:
            last_error = exc
            time.sleep(0.1)
    if last_error is not None:
        raise SmokeFailure(f"workstation loopback GET failed: {last_error}", returncode=returncode) from last_error
    return status, body


def _phase_workstation(ctx: _Context) -> None:
    """Launch the bundled workstation and require the built shell."""
    with _running_workstation(ctx, returncode=_RC_WORKSTATION) as port:
        status, body = _get_shell(port, returncode=_RC_WORKSTATION)
        if status != 200:
            raise SmokeFailure(
                f"workstation GET / returned HTTP {status}, not 200. The built workstation shell is "
                "required; 404 shell_not_built is a failed release gate.\n"
                f"body:\n{body[:2000]}",
                returncode=_RC_WORKSTATION,
            )
        if _BOOTSTRAP_MARKER not in body:
            raise SmokeFailure(
                "workstation GET / returned 200 but the body lacks the krellbot-bootstrap meta tag; "
                "the shell was not built from the bundled frontend.\n"
                f"body:\n{body[:2000]}",
                returncode=_RC_WORKSTATION,
            )
        print(f"ok: workstation -> 200 built shell with krellbot-bootstrap at http://127.0.0.1:{port}/")


def _write_live_authorization(home: Path) -> None:
    """Write a valid operator grant for the attempted venue/pair.

    This makes the adversarial live attempt stronger: even with
    ``KRELLBOT_ENABLE_LIVE=1`` and a perfectly valid authorization file,
    the release must refuse. It is removed before the final status check.
    """
    payload = {
        "schema_version": "1",
        "granted_by": "operator",
        "expires_at": int(time.time()) + 3600,
        "grants": [{"venue": _VENUE, "pair": _PAIR}],
    }
    path = home / "live-authorization.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    if os.name == "posix":
        try:
            path.chmod(0o600)
        except OSError:
            pass


def _phase_live_refusal(ctx: _Context) -> None:
    _write_live_authorization(ctx.home)
    proc = ctx.run(
        ["arm", str(ctx.pack), "--venue", _VENUE, "--mode", "live"],
        enable_live="1",
        timeout=90,
    )
    combined = _combined(proc)
    if proc.returncode == 0:
        raise SmokeFailure(
            "adversarial live arm SUCCEEDED with KRELLBOT_ENABLE_LIVE=1. v0.9.6 must hard-refuse "
            "live orders as paper-only.\n"
            f"stdout:\n{proc.stdout or ''}\nstderr:\n{proc.stderr or ''}",
            returncode=_RC_LIVE,
        )
    lowered = combined.lower()
    if PAPER_ONLY_RELEASE_MARKER not in lowered and PAPER_ONLY_RELEASE_CODE not in lowered:
        raise SmokeFailure(
            "live arm was refused, but not with the v0.9.6 paper-only contract. A keyring/key "
            "failure is not a paper-only refusal; the policy must refuse before credentials.\n"
            f"stdout:\n{proc.stdout or ''}\nstderr:\n{proc.stderr or ''}",
            returncode=_RC_LIVE,
        )

    # The refusal must not leave a live (or paper) arm behind.
    status = ctx.run(["status", "--venue", _VENUE], timeout=60)
    if status.returncode != 0 or "no armed packs" not in (status.stdout or ""):
        raise SmokeFailure(
            "live refusal left armed state behind; first-use smoke requires no live arm.\n"
            f"status stdout:\n{status.stdout or ''}\nstatus stderr:\n{status.stderr or ''}",
            returncode=_RC_LIVE,
        )
    # Remove the temporary grant so evidence is not confused with a real one.
    try:
        (ctx.home / "live-authorization.json").unlink()
    except FileNotFoundError:
        pass
    print("ok: live attempt -> hard-refused as paper-only; no live arm persisted")


@dataclass(frozen=True)
class McpHandshake:
    """What ``krellbot mcp`` said during the handshake."""

    server_name: str
    server_version: str
    protocol_version: str
    tools: tuple[str, ...]


def _mcp_fail(message: str) -> SmokeFailure:
    return SmokeFailure(message, returncode=_RC_MCP)


def _listed_tool_names(listed: Mapping[str, object]) -> tuple[str, ...]:
    """Return the tool names of a ``tools/list`` result a client can use.

    Every entry must be an object with a non-empty string ``name`` and the
    ``inputSchema`` MCP requires: a JSON Schema object whose ``type`` is
    ``"object"``. No tool is invoked.
    """
    raw_tools = listed.get("tools")
    if not isinstance(raw_tools, list) or not raw_tools:
        raise _mcp_fail(f"krellbot mcp listed no tools: {json.dumps(listed)[:500]}")
    names: list[str] = []
    for index, tool in enumerate(raw_tools):
        name = tool.get("name") if isinstance(tool, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise _mcp_fail(f"krellbot mcp listed tool #{index} without a name: {json.dumps(tool)[:500]}")
        schema = tool.get("inputSchema")
        if not isinstance(schema, dict) or schema.get("type") != "object":
            raise _mcp_fail(
                f"krellbot mcp listed tool {name!r} without an inputSchema object "
                f"(JSON Schema with type 'object'): {json.dumps(tool)[:500]}"
            )
        names.append(name)
    return tuple(names)


def mcp_handshake(
    argv: list[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    log_path: Path | None = None,
    timeout: float = _MCP_TIMEOUT,
    exit_timeout: float = _MCP_EXIT_TIMEOUT,
) -> McpHandshake:
    """Start ``argv`` (a ``krellbot mcp`` command) and act as an MCP client over stdio.

    Sends ``initialize``, ``notifications/initialized`` and ``tools/list`` as
    newline-delimited JSON-RPC, then closes stdin and reads stdout to end of
    file. Raises :class:`SmokeFailure` when the server cannot start, exits or
    goes quiet before answering, writes anything but JSON-RPC to stdout at any
    point up to end of file, answers as another server, lists no tools, lists
    one without a name or an ``inputSchema`` object, leaves out a documented
    tool, or does not exit 0 once stdin closes.
    ``timeout`` bounds the requests and ``exit_timeout`` the wait for that
    exit. The process never outlives this call.
    """
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(cwd),
            env=dict(env),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        raise _mcp_fail(f"could not launch krellbot mcp: {exc}") from exc

    frames: queue.Queue[str | None] = queue.Queue()
    stderr_lines: list[str] = []
    transcript: list[str] = []

    def _read_stdout() -> None:
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                frames.put(raw.decode("utf-8", errors="replace"))
        except (OSError, ValueError):
            pass
        finally:
            frames.put(None)

    def _read_stderr() -> None:
        assert proc.stderr is not None
        try:
            for raw in proc.stderr:
                stderr_lines.append(raw.decode("utf-8", errors="replace"))
        except (OSError, ValueError):
            pass

    stdout_reader = threading.Thread(target=_read_stdout, name="frozen-paper-mcp-stdout", daemon=True)
    stderr_reader = threading.Thread(target=_read_stderr, name="frozen-paper-mcp-stderr", daemon=True)
    readers = (stdout_reader, stderr_reader)
    for reader in readers:
        reader.start()

    deadline = time.monotonic() + timeout

    def _exit_code() -> int | None:
        try:
            code = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            return None
        # Let the exited server's stderr reach the failure message.
        stderr_reader.join(timeout=2.0)
        return code

    def _stderr_tail() -> str:
        return "".join(stderr_lines)[-4000:]

    def _close_stdin() -> None:
        try:
            if proc.stdin is not None and not proc.stdin.closed:
                proc.stdin.close()
        except OSError:
            pass

    def _send(message: dict[str, object]) -> None:
        frame = json.dumps(message)
        transcript.append(f"> {frame}")
        assert proc.stdin is not None
        try:
            proc.stdin.write(frame.encode("utf-8") + b"\n")
            proc.stdin.flush()
        except (OSError, ValueError) as exc:
            code = _exit_code()
            raise _mcp_fail(
                f"krellbot mcp stopped reading stdin (exit {code}) before {message.get('method')}: {exc}\n"
                f"stderr:\n{_stderr_tail()}"
            ) from exc

    def _frame(text: str, when: str) -> dict[str, object]:
        transcript.append(f"< {text}")
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            message = None
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            raise _mcp_fail(
                f"krellbot mcp wrote a line that is not JSON-RPC to stdout {when}; stdout must carry "
                f"protocol frames only: {text[:500]!r}"
            )
        return message

    def _await(request_id: int, method: str) -> dict[str, object]:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _mcp_fail(
                    f"krellbot mcp did not answer {method} within {timeout:.0f}s.\nstderr:\n{_stderr_tail()}"
                )
            try:
                line = frames.get(timeout=min(remaining, 0.1))
            except queue.Empty:
                continue
            if line is None:
                code = _exit_code()
                raise _mcp_fail(
                    f"krellbot mcp exited (code {code}) before answering {method}.\nstderr:\n{_stderr_tail()}"
                )
            text = line.strip()
            if not text:
                continue
            message = _frame(text, f"while the client waited for {method}")
            if message.get("id") != request_id or "method" in message:
                # A notification or a request from the server, not our answer.
                continue
            if "error" in message:
                raise _mcp_fail(f"krellbot mcp answered {method} with an error: {message['error']!r}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise _mcp_fail(f"krellbot mcp answered {method} without a result object: {text[:500]}")
            return result

    def _still_running() -> SmokeFailure:
        return _mcp_fail(f"krellbot mcp was still running {exit_timeout:.0f}s after the client closed stdin")

    def _drain_to_eof(exit_deadline: float) -> None:
        # Whatever the server writes after its last answer still reaches a real
        # client, so it is checked and recorded up to end of file.
        while True:
            remaining = exit_deadline - time.monotonic()
            if remaining <= 0:
                raise _still_running()
            try:
                line = frames.get(timeout=min(remaining, 0.1))
            except queue.Empty:
                continue
            if line is None:
                return
            text = line.strip()
            if text:
                _frame(text, "after answering tools/list")

    try:
        _send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": MCP_CLIENT_NAME, "version": "1"},
                },
            }
        )
        init = _await(1, "initialize")
        server_info = init.get("serverInfo")
        server_info = server_info if isinstance(server_info, dict) else {}
        name = server_info.get("name")
        version = server_info.get("version")
        protocol = init.get("protocolVersion")
        if name != MCP_SERVER_NAME:
            raise _mcp_fail(f"krellbot mcp answered initialize as {name!r}, not {MCP_SERVER_NAME!r}")
        if not isinstance(version, str) or not version.strip():
            raise _mcp_fail(f"krellbot mcp answered initialize without a server version: {server_info!r}")
        if protocol != MCP_PROTOCOL_VERSION:
            raise _mcp_fail(
                f"krellbot mcp negotiated protocol {protocol!r}; the smoke offered {MCP_PROTOCOL_VERSION!r}"
            )

        _send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        _send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        listed = _await(2, "tools/list")
        tools = _listed_tool_names(listed)
        missing = [tool for tool in MCP_DOCUMENTED_TOOLS if tool not in tools]
        if missing:
            raise _mcp_fail(f"krellbot mcp did not list the documented tools {missing!r}; it listed {list(tools)!r}")

        # An MCP client ends a stdio session by closing stdin.
        _close_stdin()
        exit_deadline = time.monotonic() + exit_timeout
        _drain_to_eof(exit_deadline)
        try:
            code = proc.wait(timeout=max(exit_deadline - time.monotonic(), 0.0))
        except subprocess.TimeoutExpired:
            raise _still_running() from None
        if code != 0:
            raise _mcp_fail(
                f"krellbot mcp exited with code {code} after the client closed stdin.\nstderr:\n{_stderr_tail()}"
            )
        return McpHandshake(server_name=name, server_version=version, protocol_version=protocol, tools=tools)
    finally:
        _close_stdin()
        if proc.poll() is None:
            proc.kill()
            _exit_code()
        for reader in readers:
            reader.join(timeout=5.0)
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except (OSError, ValueError):
                pass
        if log_path is not None:
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"\n$ {' '.join(argv)}  (MCP over stdio)\n")
                for entry in transcript:
                    fh.write(entry + "\n")
                fh.writelines(stderr_lines)
                fh.write(f"[exit {proc.returncode}]\n")


def _phase_mcp(ctx: _Context) -> None:
    result = mcp_handshake(
        [*_binary_argv(ctx.binary), "mcp"],
        cwd=ctx.workdir,
        env=ctx.child_env(),
        log_path=ctx.log_path,
    )
    reads = [tool for tool in result.tools if tool in MCP_WORKSTATION_TOOLS]
    print(
        f"ok: mcp -> {result.server_name} {result.server_version} answered initialize "
        f"(protocol {result.protocol_version}) and listed {len(result.tools) - len(reads)} tools and the "
        f"{len(reads)} workstation reads over stdio"
    )


def _is_test_shim(binary: Path) -> bool:
    return binary.suffix.lower() == ".py"


# Where a published zip keeps its launcher: the one-dir archive at its root,
# the signed macOS archive inside Krellbot.app. A ``.py`` test shim last.
_PREVIOUS_LAUNCHERS = ("krellbot.exe", "krellbot", "Krellbot.app/Contents/MacOS/krellbot", "krellbot.py")

# The agent limit the upgrade step saves in the new build's Settings. The
# default is 3, so the file then holds the operator's own choice.
_UPGRADE_AGENT_LIMIT = 2
_POLICY_FILE = "user-policy.json"
_POLICY_INVALID_MESSAGE = "user policy file is invalid; fail closed"
# Pin the published ZIP bytes, not the filename, engine version, or observed
# result of the arm attempt. A repack needs independent review.
_ROLLBACK_BASELINES = {
    "6ffae715aaa02b72ba6f70a65b7e492282162ac55252997c398897632e6685a3": "v0.9.9",  # linux-x86_64
    "b004e2de24c7d9ec565548313e5fe026832f4fc4fa152bf7d132d5f0e11c6109": "v0.9.9",  # macos-arm64
    "ca7f7d3d2939bdee77c3b8d9997ac5b8f5b093c04c0bcf55220cf83c3ee801fa": "v0.9.9",  # windows-x86_64
    "1f50c3552a03eef457f1b98432f5e24740b1f5a7fa86dfd10edfe588f08089c9": "v1.0.0-beta.3",  # linux-x86_64
    "2731cc12959dacbc39ad060e287730eeaf2ebdcade8586b4a73aae44009a989a": "v1.0.0-beta.3",  # macos-arm64
    "8429264d65bc242d4895d342e98a68506875d9ba2e0e5a2d7e5bb23a7b7fc04d": "v1.0.0-beta.3",  # windows-x86_64
}
_BOOTSTRAP_META_RE = re.compile(r'<meta name="krellbot-bootstrap" content="([^"]*)">')
_SESSION_COOKIE = "krellbot_session"
_CSRF_HEADER = "X-Krellbot-CSRF"


def _upgrade_fail(message: str) -> SmokeFailure:
    return SmokeFailure(message, returncode=_RC_UPGRADE)


def _extract_previous(archive: Path, workdir: Path, *, candidate: str | None = None) -> tuple[Path, str]:
    """Unpack the previous published zip under ``workdir`` and return its launcher and release.

    Every member must stay inside the destination. The signed macOS archive
    holds symlinks, which only ``ditto`` restores, so it is unpacked with
    ``ditto`` on macOS; anywhere else a symlink member is refused.
    """
    dest = workdir / "previous"
    try:
        # Hash and extract the same private copy, including on the ditto path.
        snapshot = workdir / "baseline.zip"
        digest = hashlib.sha256()
        with archive.open("rb") as source, snapshot.open("xb") as target:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                target.write(chunk)
        with zipfile.ZipFile(snapshot) as zf:
            members = zf.infolist()
            links = False
            for info in members:
                name = PurePosixPath(info.filename)
                if name.is_absolute() or ".." in name.parts or "\\" in info.filename or ":" in info.filename:
                    raise _upgrade_fail(f"the previous archive holds an unsafe member: {info.filename!r}")
                links = links or stat.S_ISLNK(info.external_attr >> 16)
            if not any(name in zf.namelist() for name in _PREVIOUS_LAUNCHERS):
                raise _upgrade_fail(f"the previous archive {archive} has no Krellbot launcher")
            baseline = _ROLLBACK_BASELINES.get(digest.hexdigest())
            if candidate is not None:
                if candidate != digest.hexdigest():
                    raise _upgrade_fail("previous candidate SHA-256 mismatch")
                baseline = "before-market-grants"
            if baseline is None:
                raise _upgrade_fail(f"unknown rollback baseline: SHA-256 {digest.hexdigest()}")
            dest.mkdir()
            if sys.platform == "darwin" and shutil.which("ditto"):
                subprocess.run(["ditto", "-x", "-k", str(snapshot), str(dest)], check=True, timeout=300)
            elif links:
                raise _upgrade_fail("the previous archive holds symlinks, which only macOS ditto can unpack")
            else:
                for info in members:
                    target = Path(zf.extract(info, dest))
                    mode = (info.external_attr >> 16) & 0o777
                    if os.name == "posix" and mode and not info.is_dir():
                        target.chmod(mode)
    except (OSError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        raise _upgrade_fail(f"could not unpack the previous archive {archive}: {exc}") from exc
    for relative in _PREVIOUS_LAUNCHERS:
        launcher = dest / relative
        if launcher.is_file():
            return launcher, baseline
    raise _upgrade_fail(f"the previous archive {archive} has no Krellbot launcher")


def _home_files(home: Path) -> set[str]:
    return {path.relative_to(home).as_posix() for path in home.rglob("*") if path.is_file()}


def _require_paper_arm(ctx: _Context, *, who: str) -> None:
    proc = ctx.run(["status", "--venue", _VENUE], timeout=60)
    out = proc.stdout or ""
    missing = [token for token in (_PACK_ID, "mode=paper", _VENUE, _PAIR) if token not in out]
    if proc.returncode != 0 or missing:
        raise _upgrade_fail(
            f"{who} did not list the paper arm the previous build saved (exit {proc.returncode}; "
            f"missing {missing!r}).\nstdout:\n{out}\nstderr:\n{proc.stderr or ''}"
        )


class _Settings:
    """The workstation API as the Settings screen uses it: one loopback session."""

    def __init__(self, port: int) -> None:
        self._port = port
        self._cookie: str | None = None
        self._csrf: str | None = None

    def call(self, method: str, path: str, payload: object | None = None) -> tuple[int, dict]:
        origin = f"http://127.0.0.1:{self._port}"
        headers = {"Host": f"127.0.0.1:{self._port}", "Origin": origin}
        if self._cookie is not None:
            headers["Cookie"] = f"{_SESSION_COOKIE}={self._cookie}"
        if self._csrf is not None and method != "GET":
            headers[_CSRF_HEADER] = self._csrf
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=10)
            conn.request(method, path, body=data, headers=headers)
            response = conn.getresponse()
            raw = response.read().decode("utf-8", errors="replace")
            set_cookie = response.getheader("Set-Cookie")
            conn.close()
        except (OSError, http.client.HTTPException) as exc:
            raise _upgrade_fail(f"the new build's workstation did not answer {method} {path}: {exc}") from exc
        if set_cookie:
            jar = http.cookies.SimpleCookie()
            jar.load(set_cookie)
            if _SESSION_COOKIE in jar:
                self._cookie = jar[_SESSION_COOKIE].value
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = None
        if not isinstance(body, dict):
            raise _upgrade_fail(f"{method} {path} answered HTTP {response.status} without a JSON object: {raw[:500]}")
        return response.status, body

    def open_session(self, shell: str) -> None:
        match = _BOOTSTRAP_META_RE.search(shell)
        if match is None:
            raise _upgrade_fail("the new build's workstation shell has no krellbot-bootstrap token")
        status, body = self.call("POST", "/api/v1/session/bootstrap", {"token": html.unescape(match.group(1))})
        csrf = body.get("csrf_token")
        if status != 200 or not isinstance(csrf, str) or self._cookie is None:
            raise _upgrade_fail(f"the new build's workstation refused the bootstrap token (HTTP {status}): {body}")
        self._csrf = csrf

    def read_policy(self) -> dict:
        status, body = self.call("GET", "/api/v1/user-policy")
        if status != 200 or body.get("code") != "ok" or not isinstance(body.get("policy"), dict):
            raise _upgrade_fail(f"the new build could not read the user policy (HTTP {status}): {body}")
        return body

    def save_agent_limit(self, limit: int) -> None:
        """Change the agent limit and save, sending back the digest the read returned, as Settings does."""
        read = self.read_policy()
        policy = read["policy"]
        agents = policy.get("agents")
        if not isinstance(agents, dict) or agents.get("max_agent_arms") == limit:
            raise _upgrade_fail(f"the new build's policy already holds an agent limit of {limit}: {policy}")
        agents["max_agent_arms"] = limit
        status, body = self.call("PUT", "/api/v1/user-policy", {"policy": policy, "expected_digest": read["digest"]})
        if status != 200 or body.get("code") != "user_policy_updated":
            raise _upgrade_fail(f"the new build did not save the agent limit (HTTP {status}): {body}")


@contextlib.contextmanager
def _settings(ctx: _Context) -> Iterator[_Settings]:
    """Open ``ctx``'s workstation and a loopback session on it, as the browser does."""
    with _running_workstation(ctx, returncode=_RC_UPGRADE) as port:
        status, shell = _get_shell(port, returncode=_RC_UPGRADE)
        if status != 200:
            raise _upgrade_fail(f"the new build's workstation GET / returned HTTP {status}")
        settings = _Settings(port)
        settings.open_session(shell)
        yield settings


def _paper_arm(ctx: _Context) -> subprocess.CompletedProcess[str]:
    return ctx.run(["arm", str(ctx.pack), "--venue", _VENUE, "--mode", "paper", "--paper-balance", _PAPER_BALANCE])


def _require_upgrade_ok(proc: subprocess.CompletedProcess[str], what: str, *, needs: str | None = None) -> None:
    if proc.returncode != 0 or (needs is not None and needs not in (proc.stdout or "")):
        raise _upgrade_fail(
            f"{what} (exit {proc.returncode}).\nstdout:\n{proc.stdout or ''}\nstderr:\n{proc.stderr or ''}"
        )


def _phase_upgrade(ctx: _Context, previous: Path, *, baseline: str) -> None:
    """Require the pinned release's schema-3 behavior, then verify roll-forward."""
    if baseline not in ("v0.9.9", "v1.0.0-beta.3"):
        raise _upgrade_fail(f"unknown rollback baseline: {baseline}")
    reads_schema_3 = baseline == "v1.0.0-beta.3"
    print(f"rollback baseline: {baseline}")
    home = ctx.workdir / "upgrade-home"
    _prepare_fresh_dir(home, label="upgrade home")
    old = replace(ctx, binary=previous, home=home)
    new = replace(ctx, home=home)

    _require_upgrade_ok(_paper_arm(old), "the previous build could not paper-arm the pack")
    _require_paper_arm(old, who="the previous build")
    written = _home_files(home)

    _require_paper_arm(new, who="the new build")
    lost = sorted(written - _home_files(home))
    if lost:
        raise _upgrade_fail(f"the new build deleted files the previous build wrote: {lost!r}")
    with _settings(new) as settings:
        settings.save_agent_limit(_UPGRADE_AGENT_LIMIT)
    policy_path = home / _POLICY_FILE
    if not policy_path.is_file():
        raise _upgrade_fail(f"the new build's Settings save wrote no {_POLICY_FILE}")
    saved = policy_path.read_bytes()

    # Roll back: the previous build over the home the new build just wrote.
    _require_paper_arm(old, who="the previous build, rolled back over the new build's home,")
    _require_upgrade_ok(
        old.run(["disarm", "--venue", _VENUE, "--pair", _PAIR], timeout=60),
        "the previous build, rolled back, could not disarm its paper arm",
        needs="disarmed",
    )
    proc = _paper_arm(old)
    if reads_schema_3:
        _require_upgrade_ok(
            proc, "the previous build, rolled back, could not paper-arm after the new build's Settings save"
        )
        _require_paper_arm(old, who="the previous build, re-armed after the Settings save,")
        _require_upgrade_ok(
            old.run(["disarm", "--venue", _VENUE, "--pair", _PAIR], timeout=60),
            "the previous build, rolled back, could not disarm its paper arm",
            needs="disarmed",
        )
    elif proc.returncode == 0 or _POLICY_INVALID_MESSAGE not in (proc.stdout or "") + (proc.stderr or ""):
        raise _upgrade_fail(
            "the previous build, rolled back over a policy the new build saved, was expected to refuse "
            f"to paper-arm with {_POLICY_INVALID_MESSAGE!r} (exit {proc.returncode}).\n"
            f"{_POLICY_FILE}: {saved.decode('utf-8', errors='replace')}\n"
            f"stdout:\n{proc.stdout or ''}\nstderr:\n{proc.stderr or ''}"
        )
    if policy_path.read_bytes() != saved:
        raise _upgrade_fail(f"the previous build changed the {_POLICY_FILE} the new build saved")

    # Roll forward: the new build arms again and still reads the saved limit.
    _require_upgrade_ok(_paper_arm(new), "the new build, rolled forward, could not paper-arm the pack")
    _require_paper_arm(new, who="the new build, rolled forward,")
    with _settings(new) as settings:
        limit = settings.read_policy()["policy"]["agents"].get("max_agent_arms")
    if limit != _UPGRADE_AGENT_LIMIT:
        raise _upgrade_fail(
            f"the new build, rolled forward, reads an agent limit of {limit!r}, not the {_UPGRADE_AGENT_LIMIT} it saved"
        )
    _require_upgrade_ok(
        new.run(["disarm", "--venue", _VENUE, "--pair", _PAIR], timeout=60),
        "the new build could not disarm its paper arm",
        needs="disarmed",
    )
    rollback = (
        "armed again and disarmed" if reads_schema_3 else f"refused to arm with {_POLICY_INVALID_MESSAGE!r} as expected"
    )
    print(
        f"ok: upgrade -> the new build kept the previous build's home and its {_PACK_ID} paper arm; after a "
        f"Settings save in the new build, the previous build listed and disarmed the arm and {rollback}; "
        f"rolled forward, the new build armed again and read the agent limit of {_UPGRADE_AGENT_LIMIT}"
    )


# The exact main build immediately before per-market grants. Never add a
# development archive to the published rollback baselines.
_PRE_GRANTS_SOURCE = "fbd5a865e1977a5331c0b457549352e1c2720d63"


def _candidate_pin(archive: Path, expected: str) -> None:
    try:
        data = json.loads(Path(str(archive) + ".json").read_bytes())
    except (ValueError, OSError) as exc:
        raise _upgrade_fail("missing or invalid previous candidate manifest") from exc
    if (
        not isinstance(data, dict)
        or not re.fullmatch("[a-f0-9]{64}", expected)
        or data.get("filename") != archive.name
        or data.get("sha256") != expected
        or data.get("source_commit") != _PRE_GRANTS_SOURCE
        or data.get("os") != "linux"
        or data.get("arch") != "x86_64"
        or data.get("size") != archive.stat().st_size
    ):
        raise _upgrade_fail("previous candidate manifest does not match the pinned Linux build")


def _check_connections(trace: str) -> None:
    """The namespace blocks egress. Independently reject even failed attempts."""
    import ipaddress

    if not trace.strip():
        raise _upgrade_fail("no network trace")
    for line in trace.splitlines():
        for part in line.split("sa_family=AF_INET")[1:]:
            address = re.search(r'(?:inet_addr\(|inet_pton\(AF_INET6, )"([^"]+)"', part)
            if not address or not ipaddress.ip_address(address[1]).is_loopback:
                raise _upgrade_fail("non-loopback network attempt during downgrade: " + part[:100])


def _snapshot_files(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file()
    }


def _prior_status(old: _Context, *, live: bool) -> None:
    status = old.run(["status", "--venue", _VENUE])
    _require_upgrade_ok(status, "previous launcher status", needs="mode=live" if live else "no armed packs")
    with _settings(old) as session:
        endpoint = "/api/v1/operations/"
        code, response = session.call("GET", endpoint + "live-authorization")
        if code != 200 or response.get("authorization") != {"active": False, "expires_at": None, "grants": []}:
            raise _upgrade_fail("the previous build did not report an empty grant list")
        code, response = session.call("GET", endpoint + "live-guardrails?venue=kraken")
        rails = [rail for rail in response.get("rails", []) if rail["id"] == "grant_expiry"]
        if (
            code != 200
            or len(rails) != 1
            or rails[0]["blocking"] is not True
            or rails[0]["code"] != "live_not_authorized"
        ):
            raise _upgrade_fail("the previous grant_expiry rail did not refuse live_not_authorized")
    print("ok: prior status shows no grant and grant_expiry blocks live_not_authorized")


def _grant_probe(current: Path, previous: Path, pack: Path, work: Path, log: Path) -> None:
    """Run inside a fresh network namespace with only loopback, on synthetic state."""
    import socket
    import tempfile

    from tests.test_ci_smoke_frozen_paper import _grant_home

    def install(binary: Path, user: Path, *, refusal: str | None = None) -> None:
        proc = subprocess.run(
            ["bash", str(binary.with_name("install-krellbot.sh")), str(user / "installed")],
            cwd=user,
            env=_child_env(os.environ, user),
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        _append_log(log, proc.args, proc)
        if refusal is None:
            _require_upgrade_ok(proc, "scratch install failed")
            if (user / "installed" / "krellbot").read_bytes() != binary.read_bytes():
                raise _upgrade_fail("installed launcher differs from its source")
        elif proc.returncode != 1 or not all(
            word in proc.stderr
            for word in (
                f"reinstall Krellbot {refusal} or later",
                "Any stop resting at kraken stays there",
                "cannot trade live",
            )
        ):
            raise _upgrade_fail("installer did not refuse on paper-only capability: " + proc.stderr)
        else:
            print("ok: installer exit 1, paper-only capability (not version):", proc.stderr.strip())

    if sys.flags.optimize or {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise _upgrade_fail("expected assertions enabled and an isolated loopback network")
    seed = work / "operator"
    seed.mkdir()
    install(current, seed)
    other_pack = _grant_home(seed, seed, seed / "installed")
    oldest = json.loads((seed / "live-state-marker.json").read_bytes())["oldest_build"]
    old = _Context(previous, seed, work, pack, log, dict(os.environ))
    version = old.run(["--version"])
    _require_upgrade_ok(version, "previous version", needs="0.9.7")
    print("previous version:", version.stdout.strip())
    before = _snapshot_files(seed)
    with tempfile.TemporaryDirectory(dir=work) as scratch:
        copy = Path(scratch) / "operator"
        shutil.copytree(seed, copy)
        install(previous, copy, refusal=oldest)
        if before != _snapshot_files(copy):
            raise _upgrade_fail("previous installer changed the protected home or installation")
    print("ok: installer preserved the installation, scheduler and entire home")

    # The launcher runs on the original, untouched seed, whose saved paths
    # still name its own installation and pack files.
    _prior_status(old, live=True)
    for args, words in [
        (["tick", "--venue", _VENUE], ["live_state_needs_newer_build"]),
        (
            ["arm", str(other_pack), "--venue", _VENUE, "--mode", "live"],
            ["Live trading on kraken is read-only in this build", f"Reinstall Krellbot {oldest} or later"],
        ),
    ]:
        proc = old.run(args)
        if proc.returncode != 1 or not all(word in _combined(proc) for word in words):
            raise _upgrade_fail(f"previous {args[0]} did not refuse at the marker: {_combined(proc)}")
        print(f"ok: {args[0]} exit 1, marker refusal:", _combined(proc).strip())
    after = _snapshot_files(seed)
    changed = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
    print("previous launcher file changes:", changed)
    if any(name in before or not name.endswith(".lock") for name in changed):
        raise _upgrade_fail("the previous launcher changed protected state")

    with tempfile.TemporaryDirectory(dir=work) as scratch:
        user = Path(scratch)
        install(current, user)
        _grant_home(user, user, user / "installed", live=False)
        grants = user / "live-authorization.json"
        original = grants.read_bytes()
        install(previous, user)
        rolled = replace(old, home=user, binary=user / "installed" / "krellbot")
        _prior_status(rolled, live=False)
        _require_upgrade_ok(_paper_arm(rolled), "previous paper arm")
        _require_paper_arm(rolled, who="previous build")
        _require_upgrade_ok(rolled.run(["disarm", "--venue", _VENUE, "--pair", _PAIR]), "previous paper disarm")
        install(current, user)
        with _settings(rolled) as session:
            code, body = session.call("GET", "/api/v1/operations/live-authorization")
            if (
                code != 200
                or grants.read_bytes() != original
                or body["authorization"]["expiries"] != json.loads(original)["grants"]
            ):
                raise _upgrade_fail("the reinstall lost or changed a market grant")
    print("ok: paper rollback, paper arm, disarm and reinstall preserved both expiries")


def _isolated_grant_probe(ctx: _Context, previous: Path) -> None:
    trace = ctx.workdir / "downgrade-network.trace"
    # These imports are for the fixture process alone. Frozen children inherit
    # neither PYTHONPATH nor keys. No target process starts unless isolation succeeds.
    runner = """import sys, pathlib
root = pathlib.Path(sys.argv[1])
sys.path[:0] = [str(root), str(root / 'src'), str(root / 'tests')]
from scripts.ci_smoke_frozen_paper import _grant_probe
_grant_probe(*map(pathlib.Path, sys.argv[2:]))
"""
    cmd = [
        "unshare",
        "-Urn",
        "sh",
        "-ec",
        'ip link set lo up; exec "$@"',
        "sh",
        "strace",
        "-f",
        "-s",
        "256",
        "-o",
        str(trace),
        "-e",
        "trace=connect,sendto,sendmsg,sendmmsg",
        sys.executable,
        "-IBc",
        runner,
        str(Path(__file__).resolve().parents[1]),
        str(ctx.binary),
        str(previous),
        str(ctx.pack),
        str(ctx.workdir),
        str(ctx.log_path),
    ]
    proc = subprocess.run(cmd, cwd=ctx.workdir, env=_child_env(os.environ, ctx.home), timeout=600, check=False)
    if trace.exists():
        _check_connections(trace.read_text(errors="replace"))
    if proc.returncode or not trace.exists():
        raise _upgrade_fail("isolated grant downgrade failed (requires Linux user namespaces, ip and strace)")
    print("ok: loopback-only network namespace, no other network attempt")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="v0.9.6 frozen paper first-use release gate")
    parser.add_argument("--binary", required=True, help="path to the PyInstaller-frozen krellbot executable")
    parser.add_argument("--home", required=True, help="fresh isolated KRELLBOT_HOME for the runtime")
    parser.add_argument("--pack", required=True, help="example strategy pack to validate/arm")
    parser.add_argument("--workdir", default=None, help="fresh scratch dir outside the checkout")
    parser.add_argument("--log", default=None, help="smoke log path (default: <workdir>/frozen-paper-smoke.log)")
    parser.add_argument(
        "--repo-root",
        default=None,
        help="checkout that the runtime must not borrow from (default: parent of this script)",
    )
    parser.add_argument(
        "--mcp",
        action="store_true",
        help="run the MCP handshake for a .py test shim too (a real bundle always runs it)",
    )
    parser.add_argument(
        "--previous-archive",
        default=None,
        help="published v0.9.9 or v1.0.0-beta.3 ZIP for this platform (verified by SHA-256)",
    )
    parser.add_argument(
        "--previous-candidate-sha256",
        help="For the separate Linux grant downgrade, pin the pre-grants main archive and adjacent .zip.json.",
    )
    return parser.parse_args(argv)


def _run(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve() if args.repo_root else Path(__file__).resolve().parents[1]
    binary = Path(args.binary).resolve()
    home = Path(args.home).resolve()
    workdir = Path(args.workdir).resolve() if args.workdir else home.parent / f"{home.name}-work"
    log_path = Path(args.log).resolve() if args.log else workdir / "frozen-paper-smoke.log"
    pack = Path(args.pack).resolve()
    # Callers that build their own Namespace may leave the option out.
    previous = getattr(args, "previous_archive", None)
    previous_archive = Path(previous).resolve() if previous else None

    if not binary.is_file():
        raise SmokeFailure(f"frozen binary not found: {binary}")
    if not pack.is_file():
        raise SmokeFailure(f"example pack not found: {pack}")
    if previous_archive is not None and not previous_archive.is_file():
        raise _upgrade_fail(f"previous archive not found: {previous_archive}")
    _assert_outside_checkout(repo_root, home, workdir, log_path)
    _prepare_fresh_dir(home, label="home")
    _prepare_fresh_dir(workdir, label="workdir")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if log_path.exists():
        log_path.unlink()

    candidate = getattr(args, "previous_candidate_sha256", None)
    if candidate is not None:
        if previous_archive is None or sys.platform != "linux":
            raise _upgrade_fail("the native grant downgrade needs --previous-archive on Linux")
        _candidate_pin(previous_archive, candidate)
        print("Linux x86_64 previous:", previous_archive.name, _PRE_GRANTS_SOURCE, candidate)
        rollback = _extract_previous(previous_archive, workdir, candidate=candidate)
    else:
        rollback = _extract_previous(previous_archive, workdir) if previous_archive is not None else None
    staged_binary = _stage_runtime(binary, workdir)
    staged_pack = workdir / "pack.json"
    shutil.copyfile(pack, staged_pack)

    ctx = _Context(
        binary=staged_binary,
        home=home,
        workdir=workdir,
        pack=staged_pack,
        log_path=log_path,
        base_env=dict(os.environ),
    )
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(
            f"frozen paper first-use smoke\nbinary source: {binary}\nstaged runtime: {staged_binary}\n"
            f"home: {home}\nworkdir: {workdir}\npack: {pack}\n"
        )

    if candidate is not None and rollback:
        launcher, _ = rollback
        embedded = json.loads((launcher.parent / "_internal" / "krellbot-build.json").read_bytes())
        if embedded.get("source_commit") != _PRE_GRANTS_SOURCE:
            raise _upgrade_fail("previous candidate embedded source does not match its manifest")
        _isolated_grant_probe(ctx, launcher)
        return 0

    _phase_validate(ctx)
    _phase_arm(ctx)
    _phase_status(ctx, expect_armed=True)
    _phase_disarm(ctx)
    _phase_workstation(ctx)
    _phase_live_refusal(ctx)
    if rollback is not None:
        launcher, baseline = rollback
        _phase_upgrade(ctx, launcher, baseline=baseline)
        print("skip: grant downgrade (published baseline predates the live-state marker)")
    else:
        print("skip: upgrade (no --previous-archive given)")
    if args.mcp or not _is_test_shim(staged_binary):
        _phase_mcp(ctx)
    else:
        print("skip: mcp (a .py test shim runs it only with --mcp)")
    print(f"PASS: frozen paper first-use gate (evidence: {log_path})")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        return _run(args)
    except SmokeFailure as exc:
        print(f"::error::frozen paper first-use smoke failed: {exc}", file=sys.stderr)
        log_path = Path(args.log).resolve() if args.log else None
        if log_path is not None:
            print(f"::error::evidence preserved at {log_path}", file=sys.stderr)
        return exc.returncode or 1


if __name__ == "__main__":
    raise SystemExit(main())

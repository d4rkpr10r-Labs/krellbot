"""Test-only Python network guard/audit wrapper for journey tests.

This file is a TEMPLATE: the journey harness copies it into the spec's
temp ``KRELLBOT_HOME/support/`` directory and runs every Python
subprocess (workstation, CLI) through it. It is never imported by the
product.

Guarantees (Phase 2 owner authority, Step 2):
  * ``socket.getaddrinfo`` and ``socket.socket.connect``/``connect_ex``
    refuse non-loopback hosts BEFORE any network syscall is made — a
    refused off-loopback attempt is logged and raises, so the test
    fails on the attempt, not on a later symptom.
  * Every refusal is appended to a per-home audit log
    (``<home>/support/net-guard.log``) so violations are retained in
    artifacts even when the owning test already failed.
  * Loopback traffic (127.0.0.1, ::1, localhost, and the OS-assigned
    ephemeral bind ``127.0.0.1:0``) is untouched.
  * Unix-domain sockets (uv's IPC with its children) are untouched.
  * ``subprocess.Popen`` refuses the host scheduler programs
    (``systemctl``, ``launchctl``, ``schtasks``) BEFORE the OS runs them,
    so no journey or e2e spec can install or enable a real scheduler.
    Each refusal is appended to ``<home>/support/scheduler-guard.log``.
"""

from __future__ import annotations

import builtins
import json
import os
import re
import socket
import subprocess
import sys
import time

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", ""})
_GUARD_LOG_ENV = "KRELLBOT_JOURNEY_NET_GUARD_LOG"
_SCHEDULER_GUARD_LOG_ENV = "KRELLBOT_JOURNEY_SCHEDULER_GUARD_LOG"
_SCHEDULER_PROGRAMS = frozenset({"systemctl", "launchctl", "schtasks"})


def _log(event: dict, env: str = _GUARD_LOG_ENV) -> None:
    path = os.environ.get(env)
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, sort_keys=True) + "\n")
    except OSError:
        # The audit log must never crash the guarded program.
        pass


def _is_loopback_host(host) -> bool:
    if host is None:
        return True
    if isinstance(host, (bytes, bytearray)):
        try:
            host = host.decode("utf-8", "replace")
        except Exception:
            return False
    text = str(host).strip("[]")
    if text in _LOOPBACK_HOSTS:
        return True
    if text.lower() in ("localhost",):
        return True
    # IPv4-mapped IPv6
    if text.lower().startswith("::ffff:"):
        return _is_loopback_host(text[7:])
    return False


class GuardRefusal(ConnectionRefusedError):
    """Raised when a non-loopback network attempt is refused."""


def install() -> None:
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def getaddrinfo(host, port, *args, **kwargs):
        if not _is_loopback_host(host):
            event = {
                "ts": time.time(),
                "kind": "getaddrinfo_refused",
                "host": str(host),
                "port": str(port),
                "pid": os.getpid(),
            }
            _log(event)
            raise GuardRefusal(
                f"journey network guard: refused off-loopback DNS resolution for {host!r}"
            )
        return real_getaddrinfo(host, port, *args, **kwargs)

    def _check(address):
        # A unix-domain address is a str/bytes path or a 2-tuple-less
        # object; leave everything that is not an AF_INET/AF_INET6
        # 2-tuple alone.
        if not isinstance(address, tuple) or len(address) < 2:
            return
        host, port = address[:2]
        if not _is_loopback_host(host):
            event = {
                "ts": time.time(),
                "kind": "connect_refused",
                "host": str(host),
                "port": str(port),
                "pid": os.getpid(),
            }
            _log(event)
            raise GuardRefusal(
                f"journey network guard: refused off-loopback connect to {host}:{port}"
            )

    def connect(self, address):
        _check(address)
        return real_connect(self, address)

    def connect_ex(self, address):
        _check(address)
        return real_connect_ex(self, address)

    socket.getaddrinfo = getaddrinfo  # type: ignore[assignment]
    socket.socket.connect = connect  # type: ignore[assignment]
    socket.socket.connect_ex = connect_ex  # type: ignore[assignment]


class SchedulerGuardRefusal(PermissionError):
    """Raised when a guarded process tries to run a host scheduler program."""


def _words(value) -> list[str]:
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", "replace")
    elif isinstance(value, os.PathLike):
        value = os.fsdecode(value)
    return str(value).replace('"', " ").replace("'", " ").split()


def _parts(args, executable=None) -> list:
    parts = [args] if isinstance(args, (str, bytes, bytearray, os.PathLike)) else list(args)
    return parts if executable is None else [*parts, executable]


def scheduler_program(args, executable=None) -> str | None:
    """The host scheduler program ``args`` would run, or None.

    Every word of every argument counts, so ``sh -c "systemctl ..."`` and a
    full path such as ``C:\\Windows\\System32\\schtasks.exe`` are caught too.
    """
    for part in _parts(args, executable):
        for word in _words(part):
            name = re.split(r"[\\/]", word)[-1].lower()
            if name.endswith(".exe"):
                name = name[: -len(".exe")]
            if name in _SCHEDULER_PROGRAMS:
                return name
    return None


def install_scheduler_guard() -> None:
    real_popen = subprocess.Popen

    class GuardedPopen(real_popen):  # type: ignore[misc, valid-type]
        def __init__(self, args, *rest, **kwargs):
            if not isinstance(args, (str, bytes, bytearray, os.PathLike)):
                args = list(args)
            executable = kwargs.get("executable")
            program = scheduler_program(args, executable)
            if program is not None:
                argv = [" ".join(_words(part)) for part in _parts(args, executable)]
                event = {"ts": time.time(), "kind": "scheduler_refused", "program": program, "argv": argv, "pid": os.getpid()}
                _log(event, _SCHEDULER_GUARD_LOG_ENV)
                raise SchedulerGuardRefusal(
                    f"journey scheduler guard: refused to run {program!r}; tests never install a real scheduler"
                )
            super().__init__(args, *rest, **kwargs)

    subprocess.Popen = GuardedPopen  # type: ignore[misc]


def main() -> int:
    install()
    install_scheduler_guard()
    argv = sys.argv[1:]
    if not argv:
        print("usage: python-socket-guard.py <program> [args...]", file=sys.stderr)
        return 2
    prog = argv[0]
    sys.argv = argv
    import runpy

    if prog == "-c":
        code = argv[1]
        exec(compile(code, "<guard>", "exec"), {"__name__": "__main__"})
        return 0
    if prog.endswith(".py"):
        runpy.run_path(prog, run_name="__main__")
        return 0
    # Module execution (e.g. ``-m krellbot ...`` arrives as
    # ["-m", "krellbot", ...] with prog == "-m"). The krellbot package
    # has no __main__; its entry point is krellbot.cli:entry.
    if prog == "-m":
        module = argv[1]
        if module == "krellbot":
            module = "krellbot.cli"
        sys.argv = ["krellbot"] + argv[2:]
        runpy.run_module(module, run_name="__main__", alter_sys=False)
        return 0
    print(f"journey net guard: unsupported program {prog!r}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

"""One bad file does not block startup or the pack list, and Operations names it.

Startup restores every ``research-jobs/*.json`` file as a stored job, and the
Packs list reads every ``*.json`` file in ``packs/``, ``packs/community`` and
``packs/catalog``. A real disk can hold one file there that is not what the
workstation wrote: bytes that are not UTF-8 (a file saved in Latin-1), broken
or truncated JSON, JSON nested too deep or with a number too long to parse,
valid JSON of the wrong shape, a folder or a dangling link with a ``.json``
name, a file the user cannot read, a FIFO, a socket, a link to a device, or a
pack file too large to be a pack.

The behaviour pinned here:

  * The workstation starts and lists every good job as it did without the bad
    file; the Packs list shows every good pack as it did without it. A link to
    a regular file is still followed. A stored job whose ``id`` is not one the
    workstation writes is skipped too, so a start never writes outside the
    home for it.
  * Only regular files are opened. A FIFO, socket or device is skipped and
    named without being opened, so nothing waits on it or reads it without
    end: not the start, not the Packs list, not the alert pass, not the
    scheduled tick. A file swapped for a FIFO between the check and the open
    opens without waiting, and a read that would block skips the file for
    that read. A job file too large to hold, or larger than one read can ask
    for, is skipped and named. Each case that could hang runs in a child
    process with a time limit, so a regression fails the test instead of
    hanging the suite.
  * The bad file is skipped, never deleted, moved, replaced or rewritten, and
    collecting alerts writes nothing at all.
  * Operations' alerts name it by its path under the Krellbot home, in
    printable ASCII like every other alert code (a byte that is not printable
    ASCII reads ``\\xNN``, a backslash ``\\\\``): kind
    ``job_file_skipped`` or ``pack_file_skipped``, severity ``warning``, dated
    by the file's last change, so an acknowledgement holds until the file
    changes again, even when that change is dated ahead of the clock. At most
    ``alerts.MAX_SKIPPED_FILE_ALERTS`` files of each kind are named, and
    naming them changes no other alert. A dot-named file in a pack folder (an
    editor's lock, a macOS AppleDouble file) is never a pack and is not named.
  * The scheduled tick, which collects alerts in its own process and never
    restores jobs, names the same files, keeps its exit code and trading work,
    sends one notification per occurrence whichever process sees it first, and
    honours an acknowledgement made in Operations.
  * The record of the job files a start skipped is read only when it is a
    regular file of a sane size naming files in ``research-jobs/``; a file it
    names that is gone is named no more, and a start that cannot write it
    (a full or read-only home) still starts. It holds no file name as plain
    text, so a name that reads like a key never makes a backup refuse it.

Every test uses an isolated ``KRELLBOT_HOME``, a fake notifier and no network.
"""

from __future__ import annotations

import errno
import json
import os
import socket
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path, PureWindowsPath

import pytest

from krellbot import notifications as kb_notifications
from krellbot.api import jobs as api_jobs
from krellbot.application import alerts as app_alerts
from krellbot.application import packs as app_packs
from tests.test_ns06_api import TEST_PORT, _post_json, asgi_call
from tests.test_ns06_jobs import _bootstrap_session, _build_app
from tests.test_scheduled_tick_delivers_alerts import (
    FEED_STALE_TITLE,
    _arm_paper,
    _poll_operations,
    _scheduled_tick,
    _workstation,
)

JOB_FILE_SKIPPED = "job_file_skipped"
PACK_FILE_SKIPPED = "pack_file_skipped"
SKIPPED_KINDS = (JOB_FILE_SKIPPED, PACK_FILE_SKIPPED)
JOB_FILE_SKIPPED_TITLE = "Krellbot warning: job_file_skipped"
PACK_FILE_SKIPPED_TITLE = "Krellbot warning: pack_file_skipped"

# A file's last change, in the past, so an acknowledgement made now holds.
CHANGED_AT = 1_700_000_000

# Deeper than any JSON parser here accepts (the C parser's limit is far lower).
TOO_DEEP = 100_000
# Longer than Python's default integer digit limit (4300 digits).
TOO_LONG = "9" * 5000


def _after_now() -> int:
    """A change time later than any acknowledgement this test has made (they are stamped now)."""

    return int(time.time()) + 120


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------


def _read_headers(session: str) -> list[tuple[str, str]]:
    return [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        ("Cookie", f"krellbot_session={session}"),
    ]


def _get(app, path: str, session: str):
    status, _hdrs, body, _cookies = asgi_call(app, method="GET", path=path, headers=_read_headers(session))
    return status, (json.loads(body) if body else None)


def _started(home: Path):
    """Start a workstation over ``home`` (it restores the stored jobs) and open a session."""

    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    return app, csrf, session


def _alerts(app, session: str) -> list[dict]:
    status, body = _get(app, "/api/v1/operations", session)
    assert status == 200, body
    return body["alerts"]


def _named(alerts: list[dict], kind: str) -> list[str]:
    """The files the alerts of ``kind`` name, sorted."""

    return sorted(alert["code"] for alert in alerts if alert["kind"] == kind)


def _acknowledge(app, csrf: str, session: str, alert_id: str) -> dict:
    status, _hdrs, body, _cookies = _post_json(
        app,
        "/api/v1/commands",
        {"schema_version": "1", "command": "alerts.ack", "payload": {"alert_id": alert_id}},
        headers=[
            ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
            ("X-Krellbot-CSRF", csrf),
            ("Cookie", f"krellbot_session={session}"),
        ],
    )
    assert status == 200, body
    return json.loads(body)["alert"]


def _collected(home: Path, kind: str) -> list[tuple[str, int]]:
    """The ``(file, last change)`` the alerts of ``kind`` name, as the alert pass collects them."""

    return sorted(
        (alert.code, alert.first_ts) for alert in app_alerts.collect(home, now=int(time.time())) if alert.kind == kind
    )


# ---------------------------------------------------------------------------
# Disk helpers
# ---------------------------------------------------------------------------

# Larger regular files are fingerprinted by size and time, never read.
_FINGERPRINT_READ_LIMIT = 4 * 1024 * 1024


def _fingerprint(path: Path) -> tuple:
    """What would change if ``path`` were deleted, moved, replaced or rewritten. Opens only regular files."""

    st = os.lstat(path)
    content: object = None
    if stat.S_ISLNK(st.st_mode):
        content = os.readlink(path)
    elif stat.S_ISDIR(st.st_mode):
        try:
            content = sorted(os.listdir(path))
        except PermissionError:
            content = None
    elif stat.S_ISREG(st.st_mode) and st.st_size <= _FINGERPRINT_READ_LIMIT and os.access(path, os.R_OK):
        content = path.read_bytes()
    return (stat.S_IFMT(st.st_mode), stat.S_IMODE(st.st_mode), st.st_ino, st.st_size, st.st_mtime_ns, content)


def _tree(home: Path) -> dict[str, tuple]:
    """Every path under ``home`` with its fingerprint: a write anywhere changes it."""

    found = {".": _fingerprint(home)}
    for root, dirs, files in os.walk(home):
        for name in [*dirs, *files]:
            path = Path(root) / name
            found[path.relative_to(home).as_posix()] = _fingerprint(path)
    return found


def _can_make_unreadable_files() -> bool:
    return os.name != "nt" and not (hasattr(os, "geteuid") and os.geteuid() == 0)


def _skip_unless_unreadable_files_can_be_made() -> None:
    if os.name == "nt":
        pytest.skip("Windows has no POSIX read permission bit to take away")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root reads a file whatever its mode, so the file would not be unreadable")


def _make_unreadable(path: Path, body: bytes) -> None:
    _skip_unless_unreadable_files_can_be_made()
    path.write_bytes(body)
    path.chmod(0)


def _make_dangling_link(path: Path) -> None:
    try:
        path.symlink_to(path.parent / "moved-away.json")
    except (OSError, NotImplementedError) as exc:  # Windows without the symlink privilege
        pytest.skip(f"cannot create a symlink here: {exc}")


def _make_undecodable_name(directory: Path) -> str:
    """Write a valid-looking but unparseable file whose name has a byte that is not UTF-8."""

    if os.name == "nt":
        pytest.skip("Windows file names are UTF-16; a name cannot hold a stray byte")
    try:
        with open(os.path.join(os.fsencode(directory), b"caf\xe9.json"), "wb") as handle:
            handle.write(b"{not json")
    except OSError as exc:  # macOS refuses names that are not UTF-8
        pytest.skip(f"this file system refuses a name that is not UTF-8: {exc}")
    return "caf\\xe9.json"


def _too_deep() -> bytes:
    return b"[" * TOO_DEEP + b"]" * TOO_DEEP


# ---------------------------------------------------------------------------
# Files that are not regular files, read only in a child process
# ---------------------------------------------------------------------------

# The child sees a FIFO, socket, device or huge file and must not wait on it,
# read it without end or open it. It runs the workstation's start, or the
# Packs list and the alert pass, or the scheduled tick, as those processes do.
# An audit hook records every open of a watched path; a hang ends the child
# after ``_CHILD_LIMIT_S`` with a stack dump; on Linux an address-space limit
# turns an unbounded read into a quick MemoryError.
_CHILD_LIMIT_S = 60

_CHILD = r"""
import faulthandler, json, os, sys, time
from pathlib import Path

home, mode = Path(sys.argv[1]), sys.argv[3]
faulthandler.dump_traceback_later(int(sys.argv[4]), exit=True)
if sys.platform.startswith("linux"):
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))


def _where(path):
    path = os.path.abspath(os.fsdecode(path))
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


watched = {_where(path) for path in json.loads(sys.argv[2])}
opened = []


def _audit(event, args):
    if event == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
        where = _where(args[0])
        # An open that creates the file opens nothing that was there.
        if where in watched and os.path.lexists(where):
            opened.append(where)


sys.addaudithook(_audit)
# Paths whose check (``os.stat``) finds a small regular file, as when the file
# is swapped for what is there now between that check and the open.
swapped = {_where(path) for path in json.loads(os.environ.get("SWAPPED_AFTER_THE_CHECK", "[]"))}


def _swap_after_the_check():
    import stat

    real_stat = os.stat

    def _stat(path, *args, **kwargs):
        found = real_stat(path, *args, **kwargs)
        if isinstance(path, (str, bytes, os.PathLike)) and _where(path) in swapped:
            return os.stat_result((stat.S_IFREG | 0o644, *found[1:6], 2, *found[7:10]))
        return found

    os.stat = _stat


out = {}
if mode == "start":
    from krellbot.api.jobs import JobManager

    _swap_after_the_check()
    for _ in range(int(sys.argv[5]) if len(sys.argv) > 5 else 1):
        out["jobs"] = sorted(job.id for job in JobManager(home=home).list_jobs())
elif mode == "read":
    from krellbot.application import alerts, packs

    _swap_after_the_check()
    out["packs"] = [row["pack_id"] for row in packs.list_packs(home)]
    out["named"] = sorted(
        [alert.kind, alert.code]
        for alert in alerts.collect(home, now=int(time.time()))
        if alert.kind in ("job_file_skipped", "pack_file_skipped")
    )
else:
    # The scheduled tick, as the OS scheduler runs it: a stale public feed,
    # no private endpoint, no keyring and a fake notifier.
    from decimal import Decimal

    import keyring
    from keyring.backends import null

    import krellbot.cli as cli
    from krellbot import notifications
    from krellbot.pack.model import Candle
    from krellbot.service import runner

    keyring.set_keyring(null.Keyring())
    fake = notifications.FakeNotifier()
    notifications.default_notifier = lambda home: fake

    def _stale_fetch(venue, pair, tf, transport):
        return [
            Candle(i * 3_600_000, Decimal(c), Decimal(c) + 1, Decimal(c) - 1, Decimal(c), Decimal(100))
            for i, c in enumerate([10, 9, 12])
        ]

    class _Transport:
        def get(self, url, headers=None):
            return {"error": [], "result": {}}

        def post(self, url, form, headers):
            return {"error": [], "result": {}}

    cli._default_fetch = _stale_fetch
    cli._default_transport = _Transport
    out["rc"] = runner.main(["tick"])
    out["sent"] = sorted([row["title"], row["body"]] for row in fake.sent)
out["opened"] = opened
print(json.dumps(out))
"""


def _child(home: Path, mode: str, watched: list[Path], *extra: str, swapped: tuple[Path, ...] = ()) -> dict:
    """Run ``mode`` (``start``, ``read`` or ``tick``) in a fresh process over ``home``; a hang fails the test.

    Each path in ``swapped`` passes the start's or the read's check as a
    small regular file and is then opened as what it is.
    """

    done = subprocess.run(
        [
            sys.executable,
            "-c",
            _CHILD,
            str(home),
            json.dumps([str(path) for path in watched]),
            mode,
            str(_CHILD_LIMIT_S),
            *extra,
        ],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "KRELLBOT_HOME": str(home),
            "HOME": str(home),
            "USERPROFILE": str(home),
            "SWAPPED_AFTER_THE_CHECK": json.dumps([str(path) for path in swapped]),
        },
        timeout=_CHILD_LIMIT_S + 30,
        check=False,
    )
    assert done.returncode == 0, f"the {mode} process failed or hung:\n{done.stdout[-2000:]}\n{done.stderr[-8000:]}"
    return json.loads(done.stdout.strip().splitlines()[-1])


SPECIAL_SHAPES = ("fifo", "socket", "device", "huge")


def _make_special(path: Path, shape: str, monkeypatch) -> None:
    """Make ``path`` a FIFO, a socket, a link to ``/dev/zero`` or a 64 GiB sparse file."""

    if shape == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("this platform has no FIFOs")
        os.mkfifo(path)
    elif shape == "socket":
        if os.name == "nt" or not hasattr(socket, "AF_UNIX"):
            pytest.skip("this platform has no socket files")
        with monkeypatch.context() as patch:
            # A socket path is short; bind the bare name from its own folder.
            patch.chdir(path.parent)
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                server.bind(path.name)
            finally:
                server.close()
    elif shape == "device":
        if not sys.platform.startswith("linux"):
            pytest.skip("only Linux bounds an unguarded read of /dev/zero (RLIMIT_AS) if the guard regresses")
        path.symlink_to("/dev/zero")
    else:
        if not sys.platform.startswith("linux"):
            pytest.skip("only Linux bounds an unguarded read of a huge file (RLIMIT_AS) if the guard regresses")
        with path.open("wb") as handle:
            handle.truncate(64 << 30)


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------


def _job(job_id: str, state: str, created_at: str, **fields) -> dict:
    terminal = state in {"succeeded", "failed"}
    return {
        "schema_version": "1",
        "id": job_id,
        "kind": "research.backtest",
        "state": state,
        "created_at": created_at,
        "started_at": created_at,
        "finished_at": created_at if terminal else None,
        "progress": None,
        "result_ref": f"backtest:stored:{job_id}" if state == "succeeded" else None,
        "error": None,
        "correlation_id": "stored",
        **fields,
    }


GOOD_JOBS: dict[str, dict] = {
    "good-succeeded": {
        "job": _job("good-succeeded", "succeeded", "2026-11-01T00:00:00Z"),
        "result": {"legacy_receipt": {"engine_version": "0.9.7"}, "trace": []},
    },
    "good-failed": {
        "job": _job(
            "good-failed",
            "failed",
            "2026-11-01T00:00:01Z",
            error={"code": "job_failed", "message": "The research run failed."},
        ),
        "result": None,
    },
    # Startup reads a stored non-terminal job as interrupted and saves it so.
    "good-running": {"job": _job("good-running", "running", "2026-11-01T00:00:02Z"), "result": None},
}


def _write_good_jobs(home: Path, *, terminal_only: bool = False) -> None:
    directory = home / "research-jobs"
    directory.mkdir(parents=True, exist_ok=True)
    for job_id, payload in GOOD_JOBS.items():
        if terminal_only and job_id == "good-running":
            continue
        (directory / f"{job_id}.json").write_text(json.dumps(payload), encoding="utf-8")


def _bad_job(**changes) -> dict:
    """A stored job that is still running, so a startup that took it would rewrite it as interrupted."""

    job = _job("bad-job", "running", "2026-11-01T00:00:03Z")
    for key, value in changes.items():
        if value is _DROP:
            job.pop(key)
        else:
            job[key] = value
    return job


_DROP = object()


def _json_file(document: object) -> Callable[[Path], None]:
    return lambda path: path.write_text(json.dumps(document), encoding="utf-8")


BAD_JOB_FILES: dict[str, Callable[[Path], None]] = {
    # Saved by another program in Latin-1: the byte 0xE9 is not UTF-8.
    "not-utf-8": lambda path: path.write_bytes(b'{"job": {"id": "caf\xe9"}, "result": null}'),
    "invalid-json": lambda path: path.write_bytes(b'{"job": {"id": "bad-job", "state": "runn'),
    "empty": lambda path: path.write_bytes(b""),
    "nul-byte": lambda path: path.write_bytes(b'{"job": {"id": "bad\x00job"}, "result": null}'),
    "nested-too-deep": lambda path: path.write_bytes(b'{"job": {"id": "bad-job"}, "result": ' + _too_deep() + b"}"),
    "number-too-long": lambda path: path.write_bytes(
        b'{"job": {"id": "bad-job", "progress": ' + TOO_LONG.encode() + b'}, "result": null}'
    ),
    "a-json-list": _json_file([_bad_job()]),
    "no-job-key": _json_file({"result": None}),
    "no-result-key": _json_file({"job": _bad_job()}),
    "job-is-not-an-object": _json_file({"job": "bad-job", "result": None}),
    "unknown-job-field": _json_file({"job": _bad_job(priority=1), "result": None}),
    "no-created-at": _json_file({"job": _bad_job(created_at=_DROP), "result": None}),
    "state-is-not-text": _json_file({"job": _bad_job(state=["running"]), "result": None}),
    "id-is-not-text": _json_file({"job": _bad_job(id=["bad-job"]), "result": None}),
    # Every release names a job ``secrets.token_urlsafe(12)``: letters, digits, ``_`` and ``-``.
    "id-is-not-a-job-id": _json_file({"job": _bad_job(id="bad job"), "result": None}),
    "a-directory": lambda path: path.mkdir(),
    "a-dangling-link": _make_dangling_link,
    "unreadable": lambda path: _make_unreadable(path, json.dumps({"job": _bad_job(), "result": None}).encode()),
}


@pytest.mark.parametrize("shape", sorted(BAD_JOB_FILES))
def test_one_bad_job_file_among_good_ones_does_not_block_startup(home: Path, shape: str) -> None:
    _write_good_jobs(home)
    bad = home / "research-jobs" / "bad-job.json"
    BAD_JOB_FILES[shape](bad)
    before = _fingerprint(bad)

    app, _csrf, session = _started(home)

    status, body = _get(app, "/api/v1/jobs", session)
    assert status == 200, body
    jobs = {job["id"]: job for job in body["jobs"]}
    assert sorted(jobs) == sorted(GOOD_JOBS)
    assert jobs["good-succeeded"]["state"] == "succeeded"
    assert jobs["good-failed"]["state"] == "failed"
    assert jobs["good-running"]["state"] == "interrupted"
    # Skipped, never deleted, moved, replaced or rewritten.
    assert _fingerprint(bad) == before
    assert _named(_alerts(app, session), JOB_FILE_SKIPPED) == ["research-jobs/bad-job.json"]


def test_good_jobs_restore_exactly_as_they_did_without_the_bad_file(home: Path) -> None:
    _write_good_jobs(home)
    app, _csrf, session = _started(home)
    _status, clean = _get(app, "/api/v1/jobs", session)
    stored = {path.name: path.read_bytes() for path in (home / "research-jobs").iterdir()}
    assert _named(_alerts(app, session), JOB_FILE_SKIPPED) == []

    BAD_JOB_FILES["not-utf-8"](home / "research-jobs" / "bad-job.json")
    app, _csrf, session = _started(home)
    _status, with_bad_file = _get(app, "/api/v1/jobs", session)

    # Same ids, order, states and fields; the good files are not rewritten.
    assert with_bad_file == clean
    assert [job["id"] for job in clean["jobs"]] == ["good-running", "good-failed", "good-succeeded"]
    assert {
        path.name: path.read_bytes() for path in (home / "research-jobs").iterdir() if path.name != "bad-job.json"
    } == stored


def test_a_job_file_that_links_to_a_regular_file_is_still_restored(home: Path) -> None:
    _write_good_jobs(home)
    elsewhere = home / "kept-elsewhere"
    elsewhere.mkdir()
    target = elsewhere / "linked-job.json"
    target.write_text(
        json.dumps({"job": _job("linked-job", "succeeded", "2026-11-01T00:00:04Z"), "result": None}),
        encoding="utf-8",
    )
    try:
        (home / "research-jobs" / "linked-job.json").symlink_to(target)
    except (OSError, NotImplementedError) as exc:  # Windows without the symlink privilege
        pytest.skip(f"cannot create a symlink here: {exc}")

    app, _csrf, session = _started(home)

    _status, body = _get(app, "/api/v1/jobs", session)
    assert sorted(job["id"] for job in body["jobs"]) == sorted([*GOOD_JOBS, "linked-job"])
    assert _named(_alerts(app, session), JOB_FILE_SKIPPED) == []


# Stored ids no release writes. A start saves a stored running job as
# ``research-jobs/<id>.json``, so each of these would steer that write out of
# ``research-jobs/`` (up two folders, into a folder that is not there) or give
# a name no job has. None is absolute: a regression must stay in this test's folder.
STRANGE_JOB_IDS = {
    "parent-folders": "../../escaped",
    "parent-folders-windows": "..\\..\\escaped",
    "a-sub-folder": "nested/escaped",
    "empty": "",
    "too-long": "x" * 65,
    "a-dot": "escaped.v2",
}


@pytest.mark.parametrize("shape", sorted(STRANGE_JOB_IDS))
def test_a_stored_job_whose_id_no_release_writes_is_skipped_and_nothing_is_written_outside_the_home(
    home: Path, shape: str
) -> None:
    # The workstation's home sits two folders down, so a write steered up stays in this test's folder.
    workstation = home / "outer" / "home"
    _write_good_jobs(workstation, terminal_only=True)
    strange = workstation / "research-jobs" / "strange.json"
    _json_file({"job": _bad_job(id=STRANGE_JOB_IDS[shape]), "result": None})(strange)
    os.utime(strange, (CHANGED_AT, CHANGED_AT))
    before = _tree(home)

    manager = api_jobs.JobManager(home=workstation)

    assert sorted(job.id for job in manager.list_jobs()) == ["good-failed", "good-succeeded"]
    # The start wrote its record of the skipped file, in the home, and nothing else anywhere.
    after = _tree(home)
    record = f"outer/home/{api_jobs.SKIPPED_JOB_FILES_FILENAME}"
    assert sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key)) == [
        "outer/home",
        record,
    ]
    assert _collected(workstation, JOB_FILE_SKIPPED) == [("research-jobs/strange.json", CHANGED_AT)]


def test_the_skipped_job_file_alert_names_the_file_and_an_ack_holds_across_a_restart(home: Path) -> None:
    _write_good_jobs(home)
    bad = home / "research-jobs" / "bad-job.json"
    BAD_JOB_FILES["invalid-json"](bad)
    os.utime(bad, (CHANGED_AT, CHANGED_AT))

    app, csrf, session = _started(home)
    [alert] = [alert for alert in _alerts(app, session) if alert["kind"] == JOB_FILE_SKIPPED]
    assert alert == {
        "id": alert["id"],
        "kind": JOB_FILE_SKIPPED,
        "severity": "warning",
        "code": "research-jobs/bad-job.json",
        "venue": None,
        "pair": None,
        "count": 1,
        "first_ts": CHANGED_AT,
        "last_ts": CHANGED_AT,
        "acknowledged": False,
    }
    assert _acknowledge(app, csrf, session, alert["id"])["acknowledged"] is True

    # The same file, unchanged: the same alert, still acknowledged, after a restart.
    app, _csrf, session = _started(home)
    [again] = [alert for alert in _alerts(app, session) if alert["kind"] == JOB_FILE_SKIPPED]
    assert again == {**alert, "acknowledged": True}

    # The file changed after the acknowledgement and is still bad: a new occurrence, not acknowledged.
    later = _after_now()
    os.utime(bad, (later, later))
    app, _csrf, session = _started(home)
    [changed] = [alert for alert in _alerts(app, session) if alert["kind"] == JOB_FILE_SKIPPED]
    assert changed == {**alert, "first_ts": later, "last_ts": later}

    # Once the person removes it, the next start names nothing.
    bad.unlink()
    app, _csrf, session = _started(home)
    assert _named(_alerts(app, session), JOB_FILE_SKIPPED) == []
    _status, body = _get(app, "/api/v1/jobs", session)
    assert sorted(job["id"] for job in body["jobs"]) == sorted(GOOD_JOBS)


def test_the_scheduled_tick_names_the_same_skipped_job_file_as_operations(home: Path) -> None:
    _write_good_jobs(home)
    bad = home / "research-jobs" / "bad-job.json"
    BAD_JOB_FILES["not-utf-8"](bad)
    os.utime(bad, (CHANGED_AT, CHANGED_AT))
    app, _csrf, session = _started(home)
    in_operations = [alert for alert in _alerts(app, session) if alert["kind"] == JOB_FILE_SKIPPED]

    # The scheduled tick collects alerts in its own process and never restores jobs.
    script = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from krellbot.application import alerts\n"
        "found = alerts.collect(Path(sys.argv[1]), now=int(sys.argv[2]))\n"
        "print(json.dumps([alert.to_dict() for alert in found]))\n"
    )
    env = {**os.environ, "KRELLBOT_HOME": str(home)}
    done = subprocess.run(
        [sys.executable, "-c", script, str(home), str(CHANGED_AT + 3600)],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    in_tick = [alert for alert in json.loads(done.stdout) if alert["kind"] == JOB_FILE_SKIPPED]

    assert in_tick == in_operations
    assert [alert["code"] for alert in in_tick] == ["research-jobs/bad-job.json"]


def test_a_job_file_whose_name_is_not_utf8_is_named_with_the_stray_byte_escaped(home: Path) -> None:
    _write_good_jobs(home)
    shown = _make_undecodable_name(home / "research-jobs")

    app, _csrf, session = _started(home)

    _status, body = _get(app, "/api/v1/jobs", session)
    assert sorted(job["id"] for job in body["jobs"]) == sorted(GOOD_JOBS)
    assert _named(_alerts(app, session), JOB_FILE_SKIPPED) == [f"research-jobs/{shown}"]


def test_a_skipped_job_file_removed_since_the_start_is_named_no_more(home: Path) -> None:
    _write_good_jobs(home)
    bad = home / "research-jobs" / "bad-job.json"
    BAD_JOB_FILES["invalid-json"](bad)
    os.utime(bad, (CHANGED_AT, CHANGED_AT))
    app, _csrf, session = _started(home)
    assert _named(_alerts(app, session), JOB_FILE_SKIPPED) == ["research-jobs/bad-job.json"]

    # The record of that start outlives the file: nothing is left to name.
    bad.unlink()

    assert (home / api_jobs.SKIPPED_JOB_FILES_FILENAME).exists()
    assert _named(_alerts(app, session), JOB_FILE_SKIPPED) == []
    _status, body = _get(app, "/api/v1/jobs", session)
    assert sorted(job["id"] for job in body["jobs"]) == sorted(GOOD_JOBS)


def test_a_start_that_skips_nothing_removes_the_record(home: Path) -> None:
    _write_good_jobs(home)
    bad = home / "research-jobs" / "bad-job.json"
    BAD_JOB_FILES["invalid-json"](bad)
    api_jobs.JobManager(home=home)
    assert (home / api_jobs.SKIPPED_JOB_FILES_FILENAME).is_file()

    bad.unlink()
    api_jobs.JobManager(home=home)

    assert not os.path.lexists(home / api_jobs.SKIPPED_JOB_FILES_FILENAME)
    assert not os.path.lexists(home / (api_jobs.SKIPPED_JOB_FILES_FILENAME + ".tmp"))


def test_a_start_keeps_at_most_a_hundred_skipped_job_files_and_names_at_most_ten(home: Path) -> None:
    _write_good_jobs(home)
    for index in range(api_jobs.MAX_SKIPPED_JOB_FILES_KEPT + 5):
        BAD_JOB_FILES["invalid-json"](home / "research-jobs" / f"bad-{index:03d}.json")

    app, _csrf, session = _started(home)

    kept = [f"research-jobs/bad-{index:03d}.json" for index in range(api_jobs.MAX_SKIPPED_JOB_FILES_KEPT)]
    assert [relative for relative, _changed_at in api_jobs.skipped_job_files(home)] == kept
    assert _named(_alerts(app, session), JOB_FILE_SKIPPED) == kept[: app_alerts.MAX_SKIPPED_FILE_ALERTS]
    _status, body = _get(app, "/api/v1/jobs", session)
    assert sorted(job["id"] for job in body["jobs"]) == sorted(GOOD_JOBS)


@pytest.mark.parametrize("failure", ["full", "read-only"])
def test_a_start_that_cannot_keep_its_record_still_starts(home: Path, monkeypatch, failure: str) -> None:
    _write_good_jobs(home, terminal_only=True)
    bad = home / "research-jobs" / "bad-job.json"
    BAD_JOB_FILES["invalid-json"](bad)
    if failure == "full":
        real_atomic_write = api_jobs.atomic_write

        def full_disk(path, data, mode=0o600):
            if Path(path).name == api_jobs.SKIPPED_JOB_FILES_FILENAME:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real_atomic_write(path, data, mode)

        monkeypatch.setattr(api_jobs, "atomic_write", full_disk)
        manager = api_jobs.JobManager(home=home)
    else:
        _skip_unless_unreadable_files_can_be_made()
        home.chmod(0o555)
        try:
            manager = api_jobs.JobManager(home=home)
        finally:
            home.chmod(0o755)

    assert sorted(job.id for job in manager.list_jobs()) == ["good-failed", "good-succeeded"]
    assert not os.path.lexists(home / api_jobs.SKIPPED_JOB_FILES_FILENAME)
    assert not os.path.lexists(home / (api_jobs.SKIPPED_JOB_FILES_FILENAME + ".tmp"))
    assert api_jobs.skipped_job_files(home) == []


def test_two_workstations_starting_at_once_both_start_and_keep_one_record(home: Path) -> None:
    _write_good_jobs(home, terminal_only=True)
    bad = home / "research-jobs" / "bad-job.json"
    BAD_JOB_FILES["invalid-json"](bad)
    os.utime(bad, (CHANGED_AT, CHANGED_AT))
    command = [sys.executable, "-c", _CHILD, str(home), "[]", "start", str(_CHILD_LIMIT_S), "25"]
    env = {**os.environ, "KRELLBOT_HOME": str(home), "HOME": str(home), "USERPROFILE": str(home)}

    starts = [subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) for _ in range(2)]
    outcomes = [start.communicate(timeout=_CHILD_LIMIT_S + 30) for start in starts]

    for start, (out, err) in zip(starts, outcomes, strict=True):
        assert start.returncode == 0, err.decode(errors="replace")
        assert json.loads(out.decode().strip().splitlines()[-1])["jobs"] == ["good-failed", "good-succeeded"]
    record = json.loads((home / api_jobs.SKIPPED_JOB_FILES_FILENAME).read_text(encoding="utf-8"))
    assert record["files"] == [{"path": "research-jobs/bad-job.json", "changed_at": CHANGED_AT}]
    assert api_jobs.skipped_job_files(home) == [("research-jobs/bad-job.json", CHANGED_AT)]


# File names a backup's secret scan would read as a key if a file held them as text.
NAMES_THAT_READ_LIKE_KEYS = (
    "kb_live_ABCDEFGHIJKLMNOPQRSTUVWX.json",
    "-----BEGIN PRIVATE KEY-----.json",
)


@pytest.mark.parametrize("name", NAMES_THAT_READ_LIKE_KEYS)
def test_a_backup_captures_a_home_whose_skipped_job_file_is_named_like_a_key(
    home: Path, tmp_path_factory, name: str
) -> None:
    from krellbot.storage import home_backup

    _write_good_jobs(home, terminal_only=True)
    bad = home / "research-jobs" / name
    BAD_JOB_FILES["invalid-json"](bad)
    os.utime(bad, (CHANGED_AT, CHANGED_AT))
    api_jobs.JobManager(home=home)
    assert api_jobs.skipped_job_files(home) == [(f"research-jobs/{name}", CHANGED_AT)]

    # The record names the file without holding its name as text: the backup captures the home, as without it.
    manifest = home_backup.create(home, tmp_path_factory.mktemp("backup") / "home.tar.gz", now=int(time.time()))

    assert sorted(entry["path"] for entry in manifest["files"]) == sorted(
        [
            *(f"research-jobs/{job_id}.json" for job_id in GOOD_JOBS if job_id != "good-running"),
            f"research-jobs/{name}",
            api_jobs.SKIPPED_JOB_FILES_FILENAME,
        ]
    )
    assert _collected(home, JOB_FILE_SKIPPED) == [(f"research-jobs/{name}", CHANGED_AT)]


def _record(*entries: object) -> bytes:
    return json.dumps({"schema_version": "1", "files": list(entries)}).encode("utf-8")


_BAD_JOB_ENTRY = {"path": "research-jobs/bad-job.json", "changed_at": CHANGED_AT}


def _oversized_record(path: Path) -> None:
    """A valid record naming a real skipped file, one byte past the size ``skipped_job_files`` reads."""

    body = _record(_BAD_JOB_ENTRY)
    path.write_bytes(body[:-1] + b" " * (api_jobs._SKIPPED_JOB_FILES_MAX_BYTES + 1 - len(body)) + b"}")
    assert path.stat().st_size == api_jobs._SKIPPED_JOB_FILES_MAX_BYTES + 1
    assert json.loads(path.read_bytes())["files"] == [_BAD_JOB_ENTRY]


UNUSABLE_RECORDS: dict[str, Callable[[Path], None]] = {
    "a-directory": lambda path: path.mkdir(),
    "a-dangling-link": _make_dangling_link,
    "unreadable": lambda path: _make_unreadable(path, _record(_BAD_JOB_ENTRY)),
    "half-written": lambda path: path.write_bytes(_record(_BAD_JOB_ENTRY)[:40]),
    "not-utf-8": lambda path: path.write_bytes(b'{"files": [{"path": "research-jobs/caf\xe9.json", "changed_at": 1}]}'),
    "nul-byte": lambda path: path.write_bytes(_record(_BAD_JOB_ENTRY).replace(b"bad-job", b"bad\x00job")),
    "nested-too-deep": lambda path: path.write_bytes(b'{"files": ' + _too_deep() + b"}"),
    "number-too-long": lambda path: path.write_bytes(
        b'{"files": [{"path": "research-jobs/bad-job.json", "changed_at": ' + TOO_LONG.encode() + b"}]}"
    ),
    "over-the-size-limit": _oversized_record,
    "a-json-list": _json_file([_BAD_JOB_ENTRY]),
    "files-is-not-a-list": _json_file({"files": _BAD_JOB_ENTRY}),
    "entries-of-the-wrong-shape": lambda path: path.write_bytes(
        _record(
            "research-jobs/bad-job.json",
            None,
            {"path": "research-jobs/bad-job.json"},
            {"path": ["research-jobs/bad-job.json"], "changed_at": CHANGED_AT},
            {"path": "research-jobs/bad-job.json", "changed_at": -1},
            {"path": "research-jobs/bad-job.json", "changed_at": True},
            {"path": "research-jobs/bad-job.json", "changed_at": 1.5},
            {"path": "research-jobs/bad-job.json", "changed_at": "1700000000"},
        )
    ),
    "paths-outside-research-jobs": lambda path: path.write_bytes(
        _record(
            *(
                {"path": relative, "changed_at": CHANGED_AT}
                for relative in (
                    "../outside.json",
                    "/etc/hosts.json",
                    "research-jobs/../research-jobs/bad-job.json",
                    "research-jobs/nested/bad-job.json",
                    "research-jobs/",
                    "research-jobs/bad-job.txt",
                    "research-jobs",
                    "packs/zz-bad.json",
                    "research-jobs-skipped.json",
                )
            )
        )
    ),
    # A name too long for any file, and one no file system here can encode.
    "names-no-file-can-have": lambda path: path.write_bytes(
        _record(
            {"path": "research-jobs/" + "a" * 300 + ".json", "changed_at": CHANGED_AT},
            {"path": "research-jobs/\ud800.json", "changed_at": CHANGED_AT},
        )
    ),
}


@pytest.mark.parametrize("shape", sorted(UNUSABLE_RECORDS))
def test_a_record_that_is_not_one_a_start_wrote_names_no_job_file(home: Path, shape: str) -> None:
    _write_good_jobs(home)
    BAD_JOB_FILES["invalid-json"](home / "research-jobs" / "bad-job.json")
    (home / "research-jobs" / "nested").mkdir()
    BAD_JOB_FILES["invalid-json"](home / "research-jobs" / "nested" / "bad-job.json")
    (home / "packs").mkdir()
    (home / "packs" / "zz-bad.json").write_bytes(b"{")
    record = home / api_jobs.SKIPPED_JOB_FILES_FILENAME
    UNUSABLE_RECORDS[shape](record)
    before = _tree(home)

    assert api_jobs.skipped_job_files(home) == []
    assert _collected(home, JOB_FILE_SKIPPED) == []
    # The other source still names its file; nothing was written.
    assert [code for code, _changed_at in _collected(home, PACK_FILE_SKIPPED)] == ["packs/zz-bad.json"]
    assert _tree(home) == before


@pytest.mark.parametrize("shape", SPECIAL_SHAPES)
def test_a_record_that_is_a_fifo_socket_device_or_huge_file_is_never_opened(
    home: Path, monkeypatch, shape: str
) -> None:
    _write_good_jobs(home)
    bad = home / "research-jobs" / "bad-job.json"
    BAD_JOB_FILES["invalid-json"](bad)
    os.utime(bad, (CHANGED_AT, CHANGED_AT))
    record = home / api_jobs.SKIPPED_JOB_FILES_FILENAME
    _make_special(record, shape, monkeypatch)

    # The alert pass of a process that never restores jobs (the scheduled tick's) names no job file.
    assert _child(home, "read", [record]) == {"packs": [], "named": [], "opened": []}

    # The next start replaces it with the record of what it skipped.
    assert _child(home, "start", [record]) == {"jobs": sorted(GOOD_JOBS), "opened": []}
    assert stat.S_ISREG(os.lstat(record).st_mode)
    assert api_jobs.skipped_job_files(home) == [("research-jobs/bad-job.json", CHANGED_AT)]


def test_a_start_does_not_wait_on_a_leftover_temporary_record_that_is_a_fifo(home: Path, monkeypatch) -> None:
    _write_good_jobs(home)
    bad = home / "research-jobs" / "bad-job.json"
    BAD_JOB_FILES["invalid-json"](bad)
    os.utime(bad, (CHANGED_AT, CHANGED_AT))
    leftover = home / (api_jobs.SKIPPED_JOB_FILES_FILENAME + ".tmp")
    _make_special(leftover, "fifo", monkeypatch)

    assert _child(home, "start", [leftover]) == {"jobs": sorted(GOOD_JOBS), "opened": []}

    assert not os.path.lexists(leftover)
    assert api_jobs.skipped_job_files(home) == [("research-jobs/bad-job.json", CHANGED_AT)]


# ---------------------------------------------------------------------------
# Packs
# ---------------------------------------------------------------------------


PACK_FOLDERS = ("packs", "packs/community", "packs/catalog")


def _pack(pack_id: str) -> dict:
    return {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": f"Pack {pack_id}",
        "author": "one bad file tests",
        "timeframe": "1h",
        "indicators": {"sma20": {"fn": "sma", "src": "close", "len": 20}},
        "entry": ["close", ">", "sma20"],
        "exit": ["close", "<", "sma20"],
        "risk": {"max_account_pct": 25, "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
        "permissions": ["paper"],
    }


def _write_good_packs(home: Path) -> None:
    """One pack in each folder, plus the side-car records ``packs/`` holds beside them."""

    for folder, pack_id in zip(PACK_FOLDERS, ("alpha", "beta", "gamma"), strict=True):
        directory = home / folder
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{pack_id}.json").write_text(json.dumps(_pack(pack_id)), encoding="utf-8")
    side_cars = {
        "alpha.deployed.json": {"schema_version": "1", "pack_id": "alpha", "version": "1.0.0"},
        "beta.configured.json": {"schema_version": "1", "pack_id": "beta", "permissions": ["paper"]},
        "delta.download_pending.json": {"schema_version": "1", "pack_id": "delta", "version": "2.0.0"},
    }
    for name, record in side_cars.items():
        (home / "packs" / name).write_text(json.dumps(record), encoding="utf-8")


EXPECTED_PACK_IDS = ["alpha", "beta", "gamma", "delta"]

LATIN_1_PACK = b'{"id": "caf\xe9", "version": "1.0.0"}'


def _sized_pack(pack_id: str, size: int) -> bytes:
    """A pack JSON object of exactly ``size`` bytes."""

    body = json.dumps({**_pack(pack_id), "notes": ""}).encode("utf-8")
    return body.replace(b'"notes": ""', b'"notes": "' + b"x" * (size - len(body)) + b'"')


BAD_PACK_FILES: dict[str, Callable[[Path], None]] = {
    "not-utf-8": lambda path: path.write_bytes(LATIN_1_PACK),
    "invalid-json": lambda path: path.write_bytes(b'{"id": "broken", "vers'),
    "nul-byte": lambda path: path.write_bytes(b'{"id": "nul\x00", "version": "1.0.0"}'),
    "nested-too-deep": lambda path: path.write_bytes(_too_deep()),
    "number-too-long": lambda path: path.write_bytes(b'{"id": "long", "version": ' + TOO_LONG.encode() + b"}"),
    "over-the-size-limit": lambda path: path.write_bytes(_sized_pack("huge", app_packs.MAX_PACK_FILE_BYTES + 1)),
    "a-json-list": _json_file([_pack("listed")]),
    "a-directory": lambda path: path.mkdir(),
    "a-dangling-link": _make_dangling_link,
    "unreadable": lambda path: _make_unreadable(path, json.dumps(_pack("hidden")).encode()),
}


def test_one_non_utf8_json_in_each_pack_folder_leaves_every_other_pack_listed(home: Path) -> None:
    _write_good_packs(home)
    app, _csrf, session = _started(home)
    status, clean = _get(app, "/api/v1/packs", session)
    assert status == 200, clean
    assert [row["pack_id"] for row in clean] == EXPECTED_PACK_IDS
    # Good packs and their side-car records raise nothing.
    assert _named(_alerts(app, session), PACK_FILE_SKIPPED) == []

    bad_files = [home / folder / "latin-1.json" for folder in PACK_FOLDERS]
    for path in bad_files:
        path.write_bytes(LATIN_1_PACK)
    before = [_fingerprint(path) for path in bad_files]

    status, listed = _get(app, "/api/v1/packs", session)
    assert status == 200, listed
    assert listed == clean
    assert app_packs.collect_pack_ids(home) == EXPECTED_PACK_IDS
    assert app_packs.list_packs(home) == clean
    assert _named(_alerts(app, session), PACK_FILE_SKIPPED) == [
        "packs/catalog/latin-1.json",
        "packs/community/latin-1.json",
        "packs/latin-1.json",
    ]
    assert [_fingerprint(path) for path in bad_files] == before

    # The Packs list reads the folders on every request, so the alert goes once the file does.
    bad_files[0].unlink()
    assert _named(_alerts(app, session), PACK_FILE_SKIPPED) == [
        "packs/catalog/latin-1.json",
        "packs/community/latin-1.json",
    ]


@pytest.mark.parametrize("folder", PACK_FOLDERS)
@pytest.mark.parametrize("shape", sorted(BAD_PACK_FILES))
def test_one_bad_pack_file_is_skipped_and_named(home: Path, shape: str, folder: str) -> None:
    _write_good_packs(home)
    bad = home / folder / "zz-bad.json"
    BAD_PACK_FILES[shape](bad)
    before = _fingerprint(bad)

    app, _csrf, session = _started(home)

    status, listed = _get(app, "/api/v1/packs", session)
    assert status == 200, listed
    assert [row["pack_id"] for row in listed] == EXPECTED_PACK_IDS
    assert _named(_alerts(app, session), PACK_FILE_SKIPPED) == [f"{folder}/zz-bad.json"]
    assert _fingerprint(bad) == before


def test_a_pack_of_exactly_the_size_limit_is_still_listed(home: Path) -> None:
    _write_good_packs(home)
    (home / "packs" / "big.json").write_bytes(_sized_pack("big", app_packs.MAX_PACK_FILE_BYTES))
    assert (home / "packs" / "big.json").stat().st_size == app_packs.MAX_PACK_FILE_BYTES

    assert [row["pack_id"] for row in app_packs.list_packs(home)] == ["alpha", "beta", "big", "gamma", "delta"]
    assert "big" in app_packs.installed_packs(home)
    assert _collected(home, PACK_FILE_SKIPPED) == []


def test_a_pack_file_that_links_to_a_regular_file_is_still_listed(home: Path) -> None:
    _write_good_packs(home)
    elsewhere = home / "kept-elsewhere"
    elsewhere.mkdir()
    (elsewhere / "linked.json").write_text(json.dumps(_pack("linked")), encoding="utf-8")
    try:
        (home / "packs" / "linked.json").symlink_to(elsewhere / "linked.json")
    except (OSError, NotImplementedError) as exc:  # Windows without the symlink privilege
        pytest.skip(f"cannot create a symlink here: {exc}")

    rows = {row["pack_id"]: row for row in app_packs.list_packs(home)}

    assert list(rows) == ["alpha", "beta", "gamma", "linked", "delta"]
    assert rows["linked"] == {
        "bucket": "installed",
        "pack_id": "linked",
        "version": "1.0.0",
        "permissions": ["paper"],
        "rollback_ref": None,
    }
    assert _collected(home, PACK_FILE_SKIPPED) == []


def test_the_skipped_pack_file_alert_is_dated_by_the_file_and_an_ack_holds_until_it_changes(home: Path) -> None:
    _write_good_packs(home)
    bad = home / "packs" / "community" / "latin-1.json"
    bad.write_bytes(LATIN_1_PACK)
    os.utime(bad, (CHANGED_AT, CHANGED_AT))

    app, csrf, session = _started(home)
    [alert] = [alert for alert in _alerts(app, session) if alert["kind"] == PACK_FILE_SKIPPED]
    assert alert == {
        "id": alert["id"],
        "kind": PACK_FILE_SKIPPED,
        "severity": "warning",
        "code": "packs/community/latin-1.json",
        "venue": None,
        "pair": None,
        "count": 1,
        "first_ts": CHANGED_AT,
        "last_ts": CHANGED_AT,
        "acknowledged": False,
    }
    assert _acknowledge(app, csrf, session, alert["id"])["acknowledged"] is True
    [held] = [alert for alert in _alerts(app, session) if alert["kind"] == PACK_FILE_SKIPPED]
    assert held == {**alert, "acknowledged": True}

    # The file changed after the acknowledgement and is still bad: a new occurrence, not acknowledged.
    later = _after_now()
    os.utime(bad, (later, later))
    [changed] = [alert for alert in _alerts(app, session) if alert["kind"] == PACK_FILE_SKIPPED]
    assert changed == {**alert, "first_ts": later, "last_ts": later}


def test_a_pack_file_whose_name_is_not_utf8_is_named_with_the_stray_byte_escaped(home: Path) -> None:
    _write_good_packs(home)
    shown = _make_undecodable_name(home / "packs")

    app, _csrf, session = _started(home)

    status, listed = _get(app, "/api/v1/packs", session)
    assert status == 200, listed
    assert [row["pack_id"] for row in listed] == EXPECTED_PACK_IDS
    assert _named(_alerts(app, session), PACK_FILE_SKIPPED) == [f"packs/{shown}"]


# Names a file system may hold, each with the code its alert shows. Every byte
# of the UTF-8 name that is not printable ASCII reads ``\xNN`` and a backslash
# reads ``\\``, so the code is printable ASCII like every other alert code: a
# notification's text (an email, a desktop notification) carries it as it is.
# Neither ``ß`` nor ``€`` changes under Unicode normalisation, so every file
# system lists the name as written.
UNUSUAL_NAMES = {
    "maße-€.json": "ma\\xc3\\x9fe-\\xe2\\x82\\xac.json",
    "line\nbreak.json": "line\\x0abreak.json",
    "bell\x07.json": "bell\\x07.json",
    "back\\slash.json": "back\\\\slash.json",
    'quote".json': 'quote".json',
}
UTF8_NAME = "maße-€.json"


def _make_bad_file_named(directory: Path, name: str) -> bool:
    """Write an unparseable file called ``name`` in ``directory``; ``False`` when the file system refuses the name."""

    if os.name == "nt" and "\\" in name:
        return False  # a separator on Windows, never part of a name
    try:
        with open(os.path.join(directory, name), "wb") as handle:
            handle.write(b"{not json")
    except (OSError, ValueError):
        return False
    return True


def test_a_skipped_file_is_named_in_printable_ascii_whatever_its_name(home: Path) -> None:
    _write_good_jobs(home)
    _write_good_packs(home)
    pack_codes = sorted(
        f"packs/{shown}" for name, shown in UNUSUAL_NAMES.items() if _make_bad_file_named(home / "packs", name)
    )
    # Every file system the workstation runs on holds a UTF-8 name.
    assert f"packs/{UNUSUAL_NAMES[UTF8_NAME]}" in pack_codes
    assert _make_bad_file_named(home / "research-jobs", UTF8_NAME)

    app, _csrf, session = _started(home)

    _status, listed = _get(app, "/api/v1/packs", session)
    assert [row["pack_id"] for row in listed] == EXPECTED_PACK_IDS
    shown = _alerts(app, session)
    assert _named(shown, PACK_FILE_SKIPPED) == pack_codes
    assert _named(shown, JOB_FILE_SKIPPED) == [f"research-jobs/{UNUSUAL_NAMES[UTF8_NAME]}"]
    # The scheduled tick's alert pass names them alike.
    assert [code for code, _changed_at in _collected(home, PACK_FILE_SKIPPED)] == pack_codes
    for code in [*_named(shown, PACK_FILE_SKIPPED), *_named(shown, JOB_FILE_SKIPPED)]:
        assert code.isascii() and code.isprintable(), code


# The header of the AppleDouble file macOS writes beside a file it copies to a
# volume without its own metadata (``._<name>``): binary, not a JSON object.
APPLE_DOUBLE = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02\x00\x00\x00\x09\x00\x00\x00\x32\xff\xff"


def test_a_dot_named_file_in_a_pack_folder_is_never_named(home: Path) -> None:
    _write_good_packs(home)
    # The lock link Emacs keeps beside a file it edits: a link to text that names no file.
    lock = home / "packs" / ".#alpha.json"
    try:
        lock.symlink_to("person@workstation.4242:1700000000")
    except (OSError, NotImplementedError):  # Windows without the symlink privilege
        lock.write_bytes(b"person@workstation.4242:1700000000")
    for folder, name in zip(PACK_FOLDERS, ("._alpha.json", "._beta.json", "._gamma.json"), strict=True):
        (home / folder / name).write_bytes(APPLE_DOUBLE)
    (home / "packs" / ".hidden.json").write_bytes(b"{not json")

    app, _csrf, session = _started(home)

    status, listed = _get(app, "/api/v1/packs", session)
    assert status == 200, listed
    assert [row["pack_id"] for row in listed] == EXPECTED_PACK_IDS
    assert _named(_alerts(app, session), PACK_FILE_SKIPPED) == []
    assert app_packs.skipped_pack_files(home) == []
    # A file whose name does not start with a dot is still named.
    BAD_PACK_FILES["invalid-json"](home / "packs" / "zz-bad.json")
    assert _named(_alerts(app, session), PACK_FILE_SKIPPED) == ["packs/zz-bad.json"]


PACK_FOLDER_SHAPES = (
    "community-is-a-file",
    "community-is-a-dangling-link",
    "community-unreadable",
    "packs-unsearchable",
)


@pytest.mark.parametrize("shape", PACK_FOLDER_SHAPES)
def test_a_pack_folder_that_cannot_be_listed_leaves_the_rest_listed(home: Path, shape: str) -> None:
    _write_good_packs(home)
    community = home / "packs" / "community"
    for path in community.iterdir():
        path.unlink()
    community.rmdir()
    expected = ["alpha", "gamma", "delta"]
    if shape == "community-is-a-file":
        community.write_bytes(b"not a folder")
    elif shape == "community-is-a-dangling-link":
        _make_dangling_link(community)
    else:
        _skip_unless_unreadable_files_can_be_made()
        community.mkdir()
        (community / "beta.json").write_text(json.dumps(_pack("beta")), encoding="utf-8")
        (community if shape == "community-unreadable" else home / "packs").chmod(0)
        if shape == "packs-unsearchable":
            # Every pack folder sits under ``packs/``.
            expected = []
    try:
        listed = [row["pack_id"] for row in app_packs.list_packs(home)]
        named = _collected(home, PACK_FILE_SKIPPED)
    finally:
        # ``packs/`` first, so ``packs/community`` can be reached again.
        for path in (home / "packs", community):
            if path.is_dir() and not path.is_symlink():
                path.chmod(0o755)

    assert listed == expected
    assert named == []


@pytest.mark.parametrize("where", ["pack-folder", "research-jobs"])
def test_a_file_removed_between_the_listing_and_the_read_is_not_named(home: Path, monkeypatch, where: str) -> None:
    _write_good_packs(home)
    _write_good_jobs(home)
    if where == "pack-folder":
        vanishing = home / "packs" / "community" / "zz-vanishing.json"
        module, reader = app_packs, "_read_json"
    else:
        vanishing = home / "research-jobs" / "zz-vanishing.json"
        module, reader = api_jobs, "_read_stored_job"
    vanishing.write_bytes(b"{")
    real_read = getattr(module, reader)

    def read_after_removal(path, *args):
        if Path(path).name == vanishing.name:
            os.unlink(path)
        return real_read(path, *args)

    monkeypatch.setattr(module, reader, read_after_removal)

    # The start reads ``research-jobs/``; then one alert pass is the first to list the pack folders.
    manager = api_jobs.JobManager(home=home)
    named = [
        (alert.kind, alert.code)
        for alert in app_alerts.collect(home, now=int(time.time()))
        if alert.kind in SKIPPED_KINDS
    ]

    assert not vanishing.exists()
    assert named == []
    assert sorted(job.id for job in manager.list_jobs()) == sorted(GOOD_JOBS)
    assert [row["pack_id"] for row in app_packs.list_packs(home)] == EXPECTED_PACK_IDS


def test_at_most_ten_skipped_pack_files_are_named_first_in_lookup_order(home: Path) -> None:
    _write_good_packs(home)
    folders = [*PACK_FOLDERS] * 4
    bad_files = [home / folder / f"bad-{index:02d}.json" for index, folder in enumerate(folders)]
    for path in bad_files:
        path.write_bytes(LATIN_1_PACK)
    # ``packs/``, then ``packs/community``, then ``packs/catalog``, each by name.
    in_lookup_order = [
        path.relative_to(home).as_posix()
        for path in sorted(
            bad_files, key=lambda path: (PACK_FOLDERS.index(path.parent.relative_to(home).as_posix()), path)
        )
    ]
    limit = app_alerts.MAX_SKIPPED_FILE_ALERTS
    assert len(bad_files) > limit

    assert [code for code, _changed_at in _collected(home, PACK_FILE_SKIPPED)] == sorted(in_lookup_order[:limit])
    assert [row["pack_id"] for row in app_packs.list_packs(home)] == EXPECTED_PACK_IDS

    # Once one of them goes, the next one is named.
    (home / in_lookup_order[0]).unlink()
    assert [code for code, _changed_at in _collected(home, PACK_FILE_SKIPPED)] == sorted(in_lookup_order[1 : limit + 1])


# ---------------------------------------------------------------------------
# FIFOs, sockets, devices and huge files: never opened, never waited on
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("shape", SPECIAL_SHAPES)
def test_a_fifo_socket_device_or_huge_file_is_skipped_and_named_without_being_opened(
    home: Path, monkeypatch, shape: str
) -> None:
    _write_good_jobs(home)
    _write_good_packs(home)
    _arm_paper(home)
    kb_notifications.update_settings(home, {"desktop_enabled": True})
    special = [
        home / "packs" / "zz-special.json",
        home / "packs" / "community" / "zz-special.json",
        home / "packs" / "catalog" / "zz-special.json",
        # Side-car records the Packs list opens by name for a listed id.
        home / "packs" / "gamma.configured.json",
        home / "packs" / "zz-special.download_pending.json",
    ]
    special.append(home / "research-jobs" / "zz-special.json")
    for path in special:
        _make_special(path, shape, monkeypatch)
    before = {path: _fingerprint(path) for path in special}
    named = sorted(
        [
            JOB_FILE_SKIPPED if path.parent.name == "research-jobs" else PACK_FILE_SKIPPED,
            path.relative_to(home).as_posix(),
        ]
        for path in special
    )
    titles = {JOB_FILE_SKIPPED: JOB_FILE_SKIPPED_TITLE, PACK_FILE_SKIPPED: PACK_FILE_SKIPPED_TITLE}

    # The workstation starts.
    assert _child(home, "start", special) == {"jobs": sorted(GOOD_JOBS), "opened": []}

    # The Packs list and the alert pass answer, name every such file, and write nothing.
    tree = _tree(home)
    assert _child(home, "read", special) == {"packs": EXPECTED_PACK_IDS, "named": named, "opened": []}
    assert _tree(home) == tree

    # The scheduled tick does its work, keeps its exit code and notifies each once.
    ticked = _child(home, "tick", special)
    assert ticked["rc"] == 0
    assert ticked["opened"] == []
    assert sorted(title for title, _body in ticked["sent"]) == sorted(
        [FEED_STALE_TITLE, *(titles[kind] for kind, _code in named)]
    )
    assert {path: _fingerprint(path) for path in special} == before


def test_restore_skips_only_the_job_over_budget_and_operations_names_it(home: Path, monkeypatch) -> None:
    # Use valid JSON on both sides of the boundary. Include a multi-chunk read.
    budget = 256 * 1024
    assert api_jobs.MAX_STORED_JOB_BYTES == 128 * 1024 * 1024
    monkeypatch.setattr(api_jobs, "MAX_STORED_JOB_BYTES", budget)
    directory = home / "research-jobs"
    directory.mkdir(exist_ok=True)
    for name, size in [("a-over", budget + 1), ("b-limit", budget)]:
        record = {"job": _job(name, "succeeded", "2026-11-01T00:00:00Z"), "result": None}
        (directory / f"{name}.json").write_bytes(json.dumps(record).encode().ljust(size))
    before = {path: _fingerprint(path) for path in directory.iterdir()}
    app, _, session = _started(home)
    assert [row["id"] for row in _get(app, "/api/v1/jobs", session)[1]["jobs"]] == ["b-limit"]
    assert _named(_alerts(app, session), JOB_FILE_SKIPPED) == ["research-jobs/a-over.json"]
    assert {path: _fingerprint(path) for path in directory.iterdir()} == before


def test_warning_accepts_mixed_case_job_names_selected_by_windows(monkeypatch) -> None:
    # Exercise Windows path matching on POSIX too.
    monkeypatch.setattr(api_jobs, "Path", PureWindowsPath)
    assert api_jobs._skipped_job_file_name("research-jobs/X.JSON") == "X.JSON"
    assert api_jobs._skipped_job_file_name("research-jobs/X.JsOn") == "X.JsOn"
    assert api_jobs._skipped_job_file_name("research-jobs/nested/X.JSON") is None
    assert api_jobs._skipped_job_file_name("research-jobs/X.JSON.bak") is None


def test_operations_names_an_uppercase_job_exactly_when_startup_selects_it(home: Path) -> None:
    _write_good_jobs(home)
    path = home / "research-jobs" / "X.JSON"
    path.write_bytes(b"{")
    before = _fingerprint(path)
    app, _, session = _started(home)
    expected = ["research-jobs/X.JSON"] if path in path.parent.glob("*.json") else []
    assert _named(_alerts(app, session), JOB_FILE_SKIPPED) == expected
    assert _fingerprint(path) == before


def test_a_job_file_too_large_to_hold_in_memory_is_skipped_and_named(home: Path, monkeypatch) -> None:
    # The child also has an address-space limit in case the size check regresses.
    _write_good_jobs(home)
    huge = home / "research-jobs" / "zz-huge.json"
    _make_special(huge, "huge", monkeypatch)
    os.utime(huge, (CHANGED_AT, CHANGED_AT))
    before = _fingerprint(huge)

    assert _child(home, "start", [])["jobs"] == sorted(GOOD_JOBS)

    assert api_jobs.skipped_job_files(home) == [("research-jobs/zz-huge.json", CHANGED_AT)]
    assert _child(home, "read", [])["named"] == [[JOB_FILE_SKIPPED, "research-jobs/zz-huge.json"]]
    assert _fingerprint(huge) == before


def test_a_job_file_larger_than_one_read_can_ask_for_is_skipped_and_named(home: Path, monkeypatch) -> None:
    # A sparse file can reach the largest size a file offset holds (2**63 - 1
    # bytes, on tmpfs or XFS), more than one read can ask for. Here the file's
    # descriptor reports that size; the file itself is a small, valid job.
    _write_good_jobs(home, terminal_only=True)
    giant = home / "research-jobs" / "zz-giant.json"
    stored = {"job": _job("zz-giant", "succeeded", "2026-11-01T00:00:05Z"), "result": None}
    giant.write_text(json.dumps(stored), encoding="utf-8")
    os.utime(giant, (CHANGED_AT, CHANGED_AT))
    target = os.path.realpath(giant)
    real_open, real_fstat = os.open, os.fstat
    # Each descriptor opened on the file, with the file's identity as that descriptor reports it.
    opened: dict[int, tuple[int, int]] = {}

    def opening(path, flags, *args, **kwargs):
        fd = real_open(path, flags, *args, **kwargs)
        if isinstance(path, (str, bytes, os.PathLike)) and os.path.realpath(os.fsdecode(path)) == target:
            found = real_fstat(fd)
            opened[fd] = (found.st_dev, found.st_ino)
        return fd

    def status(fd, *args, **kwargs):
        found = real_fstat(fd, *args, **kwargs)
        if opened.get(fd) == (found.st_dev, found.st_ino):
            return os.stat_result((*found[:6], 2**63 - 1, *found[7:10]))
        return found

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", opening)
        patch.setattr(os, "fstat", status)
        started = sorted(job.id for job in api_jobs.JobManager(home=home).list_jobs())

    assert started == ["good-failed", "good-succeeded"]
    assert api_jobs.skipped_job_files(home) == [("research-jobs/zz-giant.json", CHANGED_AT)]
    # Read at its real size, the same file is a job again.
    restarted = api_jobs.JobManager(home=home)
    assert sorted(job.id for job in restarted.list_jobs()) == ["good-failed", "good-succeeded", "zz-giant"]


def test_a_file_swapped_for_a_fifo_after_its_check_opens_without_waiting(home: Path) -> None:
    if not hasattr(os, "mkfifo"):
        pytest.skip("this platform has no FIFOs")
    _write_good_jobs(home)
    _write_good_packs(home)
    swapped = (home / "packs" / "zz-swapped.json", home / "research-jobs" / "zz-swapped.json")
    for path in swapped:
        os.mkfifo(path)

    # Each check finds a small regular file; the open then meets a FIFO no writer ever opens.
    assert _child(home, "start", [], swapped=swapped)["jobs"] == sorted(GOOD_JOBS)
    read = _child(home, "read", [], swapped=swapped)

    assert read["packs"] == EXPECTED_PACK_IDS
    assert read["named"] == [
        [JOB_FILE_SKIPPED, "research-jobs/zz-swapped.json"],
        [PACK_FILE_SKIPPED, "packs/zz-swapped.json"],
    ]


def _reads_would_block(monkeypatch, paths: list[Path]) -> list[int]:
    """Each open of ``paths`` gives a descriptor whose read would block (``EAGAIN``), as some file systems can.

    The open returns the read end of a pipe whose write end stays open and
    empty, so a read finds neither data nor the end of the file; the
    descriptor's status is the file's own, a regular file. Returns the
    write ends, for the caller to close.
    """

    targets = {os.path.realpath(path) for path in paths}
    real_open, real_fstat = os.open, os.fstat
    write_ends: list[int] = []
    pipes: dict[int, tuple[int, os.stat_result]] = {}

    def opening(path, flags, *args, **kwargs):
        fd = real_open(path, flags, *args, **kwargs)
        if not isinstance(path, (str, bytes, os.PathLike)) or os.path.realpath(os.fsdecode(path)) not in targets:
            return fd
        try:
            seen_as = real_fstat(fd)
        finally:
            os.close(fd)
        read_end, write_end = os.pipe()
        os.set_blocking(read_end, False)
        write_ends.append(write_end)
        pipes[read_end] = (real_fstat(read_end).st_ino, seen_as)
        return read_end

    def status(fd, *args, **kwargs):
        found = real_fstat(fd, *args, **kwargs)
        pipe = pipes.get(fd)
        if pipe is not None and stat.S_ISFIFO(found.st_mode) and found.st_ino == pipe[0]:
            return pipe[1]
        return found

    monkeypatch.setattr(os, "open", opening)
    monkeypatch.setattr(os, "fstat", status)
    return write_ends


@pytest.mark.parametrize("where", ["pack-folder", "research-jobs", "record"])
def test_a_file_whose_read_would_block_is_skipped_for_that_read_and_nothing_raises(
    home: Path, monkeypatch, where: str
) -> None:
    if os.name == "nt":
        pytest.skip("Windows opens no file without blocking")
    _write_good_jobs(home, terminal_only=True)
    _write_good_packs(home)
    if where == "pack-folder":
        # Named for its id, as a Packs row reads ``<id>.json``.
        blocked = home / "packs" / "blocked.json"
        blocked.write_text(json.dumps(_pack("blocked")), encoding="utf-8")
    elif where == "research-jobs":
        blocked = home / "research-jobs" / "zz-blocked.json"
        stored = {"job": _job("zz-blocked", "succeeded", "2026-11-01T00:00:05Z"), "result": None}
        blocked.write_text(json.dumps(stored), encoding="utf-8")
    else:
        BAD_JOB_FILES["invalid-json"](home / "research-jobs" / "bad-job.json")
        os.utime(home / "research-jobs" / "bad-job.json", (CHANGED_AT, CHANGED_AT))
        api_jobs.JobManager(home=home)
        blocked = home / api_jobs.SKIPPED_JOB_FILES_FILENAME
    os.utime(blocked, (CHANGED_AT, CHANGED_AT))

    with monkeypatch.context() as patch:
        write_ends = _reads_would_block(patch, [blocked])
        try:
            listed = [row["pack_id"] for row in app_packs.list_packs(home)]
            started = [] if where == "record" else sorted(job.id for job in api_jobs.JobManager(home=home).list_jobs())
            recorded = api_jobs.skipped_job_files(home)
            named = _collected(home, PACK_FILE_SKIPPED) + _collected(home, JOB_FILE_SKIPPED)
        finally:
            for fd in write_ends:
                os.close(fd)

    assert listed == EXPECTED_PACK_IDS
    if where == "pack-folder":
        assert named == [("packs/blocked.json", CHANGED_AT)]
        # The next read does not block: the pack is listed and nothing is named.
        assert [row["pack_id"] for row in app_packs.list_packs(home)] == ["alpha", "beta", "blocked", "gamma", "delta"]
        assert _collected(home, PACK_FILE_SKIPPED) == []
    elif where == "research-jobs":
        assert started == ["good-failed", "good-succeeded"]
        assert named == recorded == [("research-jobs/zz-blocked.json", CHANGED_AT)]
        # The next start's read does not block: the job is back and nothing is named.
        assert sorted(job.id for job in api_jobs.JobManager(home=home).list_jobs()) == [
            "good-failed",
            "good-succeeded",
            "zz-blocked",
        ]
        assert _collected(home, JOB_FILE_SKIPPED) == []
    else:
        # The record cannot be read this time, so it names nothing; the next read names the file again.
        assert named == recorded == []
        assert _collected(home, JOB_FILE_SKIPPED) == [("research-jobs/bad-job.json", CHANGED_AT)]


# ---------------------------------------------------------------------------
# The alert pass: read-only, and no other alert changes
# ---------------------------------------------------------------------------


def _home_with_every_bad_file(home: Path) -> None:
    """Every in-process bad job and pack file shape at once, and the record a start keeps of the job files."""

    _write_good_jobs(home)
    _write_good_packs(home)
    for shape, make in BAD_JOB_FILES.items():
        if shape != "unreadable" or _can_make_unreadable_files():
            make(home / "research-jobs" / f"bad-{shape}.json")
    for folder in PACK_FOLDERS:
        for shape, make in BAD_PACK_FILES.items():
            if shape != "unreadable" or _can_make_unreadable_files():
                make(home / folder / f"zz-{shape}.json")
    api_jobs.JobManager(home=home)


def test_collecting_alerts_and_listing_packs_write_nothing(home: Path) -> None:
    _home_with_every_bad_file(home)
    before = _tree(home)

    found = app_alerts.collect(home, now=int(time.time()))
    listed = app_packs.list_packs(home)

    assert _tree(home) == before
    assert [row["pack_id"] for row in listed] == EXPECTED_PACK_IDS
    assert {alert.kind for alert in found} == set(SKIPPED_KINDS)
    for kind in SKIPPED_KINDS:
        assert len([alert for alert in found if alert.kind == kind]) == app_alerts.MAX_SKIPPED_FILE_ALERTS


def _home_with_other_alerts(home: Path, now: int) -> None:
    """A kill switch, a tick failure, a reconcile row and refusals, one of them acknowledged."""

    from krellbot.application import live_gate
    from krellbot.service import supervise
    from tests.test_operator_alert_classes import _append_journal_record, _seed_unresolved

    live_gate.engage_kill(home, reason="operator stop", now=now - 500)
    supervise.set_last_error(home, "tick exited rc=1")
    _seed_unresolved(home, coid="coid-unresolved", ts=now - 4000)
    for ts, pair in ((now - 900, "BTCUSD"), (now - 800, "BTCUSD"), (now - 700, "ETHUSD")):
        _append_journal_record(
            home,
            {
                "ts": ts,
                "kind": "tick",
                "venue": "coinbase",
                "pack": "other-pack",
                "bar_ts": 0,
                "detail": {"reason": "live_refused", "code": "live_disabled", "pair": pair},
            },
        )
    [refusal] = [
        alert for alert in app_alerts.collect(home, now=now) if alert.kind == "live_refused" and alert.pair == "ETHUSD"
    ]
    app_alerts.acknowledge(home, refusal.id, now=now - 600)


def test_skipped_files_change_no_other_alert(home: Path) -> None:
    now = int(time.time())
    _home_with_other_alerts(home, now)
    without = app_alerts.collect(home, now=now)
    scheduler_without = app_alerts.collect_scheduler(home, now=now)
    assert {alert.kind for alert in without} >= {"kill_switch", "tick_failure", "needs_reconcile", "live_refused"}
    assert any(alert.acknowledged for alert in without)

    # Bad files dated around the other alerts, so they sort among them.
    for index, changed_at in enumerate((now - 1000, now - 750, now - 100, now)):
        bad = home / "packs" / f"zz-bad-{index}.json"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_bytes(LATIN_1_PACK)
        os.utime(bad, (changed_at, changed_at))
    _write_good_jobs(home, terminal_only=True)
    bad_job = home / "research-jobs" / "bad-job.json"
    BAD_JOB_FILES["invalid-json"](bad_job)
    os.utime(bad_job, (now - 850, now - 850))
    api_jobs.JobManager(home=home)

    with_skipped = app_alerts.collect(home, now=now)

    assert [alert for alert in with_skipped if alert.kind not in SKIPPED_KINDS] == without
    assert app_alerts.collect_scheduler(home, now=now) == scheduler_without
    assert sorted(alert.code for alert in with_skipped if alert.kind in SKIPPED_KINDS) == [
        "packs/zz-bad-0.json",
        "packs/zz-bad-1.json",
        "packs/zz-bad-2.json",
        "packs/zz-bad-3.json",
        "research-jobs/bad-job.json",
    ]
    # Acknowledging another alert while they are listed records the same acknowledgement.
    [critical] = [alert for alert in without if alert.kind == "kill_switch"]
    assert app_alerts.acknowledge(home, critical.id, now=now) == app_alerts.Alert(
        **{**critical.to_dict(), "acknowledged": True}
    )
    assert [alert for alert in app_alerts.collect(home, now=now) if alert.kind not in SKIPPED_KINDS] == [
        app_alerts.Alert(**{**alert.to_dict(), "acknowledged": alert.acknowledged or alert.id == critical.id})
        for alert in without
    ]


@pytest.mark.parametrize("failing", SKIPPED_KINDS)
def test_a_skipped_file_source_that_fails_names_nothing_and_costs_no_other_alert(
    home: Path, monkeypatch, failing: str
) -> None:
    now = int(time.time())
    _home_with_other_alerts(home, now)
    without = app_alerts.collect(home, now=now)
    _add_skipped_files(home)
    api_jobs.JobManager(home=home)

    def cannot_read(home: Path) -> list[tuple[str, int]]:
        raise RuntimeError("this source cannot be read")

    if failing == JOB_FILE_SKIPPED:
        monkeypatch.setattr(api_jobs, "skipped_job_files", cannot_read)
    else:
        monkeypatch.setattr(app_packs, "skipped_pack_files", cannot_read)

    found = app_alerts.collect(home, now=now)

    assert [alert for alert in found if alert.kind not in SKIPPED_KINDS] == without
    assert [alert.kind for alert in found if alert.kind in SKIPPED_KINDS] == [
        kind for kind in SKIPPED_KINDS if kind != failing
    ]


# ---------------------------------------------------------------------------
# A file dated ahead of the clock
# ---------------------------------------------------------------------------

# A file unpacked from an archive made on a fast clock, copied across time
# zones, or written before the clock was stepped back is dated ahead of now.


def _bad_file_dated(home: Path, kind: str, changed_at: int) -> None:
    """A bad file of ``kind`` last changed at ``changed_at``, as the alert pass sees it (a start records a job file)."""

    if kind == JOB_FILE_SKIPPED:
        bad = home / "research-jobs" / "bad-job.json"
        if not bad.exists():
            BAD_JOB_FILES["invalid-json"](bad)
        os.utime(bad, (changed_at, changed_at))
        api_jobs.JobManager(home=home)
    else:
        bad = home / "packs" / "latin-1.json"
        if not bad.exists():
            bad.write_bytes(LATIN_1_PACK)
        os.utime(bad, (changed_at, changed_at))


def _skipped_alert(home: Path, kind: str, now: int) -> dict:
    [alert] = [alert.to_dict() for alert in app_alerts.collect(home, now=now) if alert.kind == kind]
    return alert


@pytest.mark.parametrize("kind", SKIPPED_KINDS)
def test_an_ack_of_a_skipped_file_dated_ahead_of_the_clock_holds_until_the_file_changes(home: Path, kind: str) -> None:
    _write_good_jobs(home, terminal_only=True)
    _write_good_packs(home)
    now = int(time.time())
    ahead = now + 3600
    _bad_file_dated(home, kind, ahead)

    # Operations lists it dated by the file; the person acknowledges it; the next poll shows it acknowledged.
    app, csrf, session = _started(home)
    [alert] = [alert for alert in _alerts(app, session) if alert["kind"] == kind]
    assert (alert["first_ts"], alert["last_ts"], alert["acknowledged"]) == (ahead, ahead, False)
    assert _acknowledge(app, csrf, session, alert["id"]) == {**alert, "acknowledged": True}
    assert [polled for polled in _alerts(app, session) if polled["kind"] == kind] == [{**alert, "acknowledged": True}]

    # It stays acknowledged while the clock is behind the file and after the clock has passed it.
    for later in (now + 5, ahead - 1, ahead, ahead + 1, ahead + 86_400):
        assert _skipped_alert(home, kind, later) == {**alert, "acknowledged": True}

    # The file changes again, to a time before the acknowledged one (the clock was put right): a new occurrence.
    put_right = now - 60
    _bad_file_dated(home, kind, put_right)
    assert _skipped_alert(home, kind, now + 120) == {**alert, "first_ts": put_right, "last_ts": put_right}
    # And so is a change to a later time.
    _bad_file_dated(home, kind, ahead + 60)
    assert _skipped_alert(home, kind, now + 180) == {**alert, "first_ts": ahead + 60, "last_ts": ahead + 60}


def test_a_skipped_file_dated_ahead_of_the_clock_is_notified_once_and_not_again_once_acknowledged(home: Path) -> None:
    kb_notifications.update_settings(home, {"desktop_enabled": True})
    _write_good_jobs(home, terminal_only=True)
    _write_good_packs(home)
    now = int(time.time())
    ahead = now + 3600
    for kind in SKIPPED_KINDS:
        _bad_file_dated(home, kind, ahead)
    notifier = kb_notifications.FakeNotifier()

    def sent_after_passes_at(*times: int) -> list[str]:
        for at in times:
            kb_notifications.maybe_notify(home, app_alerts.collect(home, now=at), notifier=notifier, now=at)
        return sorted(row["title"] for row in notifier.sent)

    # One notification per file, however many passes read it while the clock is behind it.
    once = sorted([JOB_FILE_SKIPPED_TITLE, PACK_FILE_SKIPPED_TITLE])
    assert sent_after_passes_at(now, now + 5, now + 65, now + 600) == once

    for alert in app_alerts.collect(home, now=now + 600):
        if alert.kind in SKIPPED_KINDS:
            assert app_alerts.acknowledge(home, alert.id, now=now + 600).acknowledged is True

    # Acknowledged: never notified again, before or after the clock passes the files.
    assert sent_after_passes_at(now + 605, ahead, ahead + 65, ahead + 86_400) == once


# ---------------------------------------------------------------------------
# The scheduled tick
# ---------------------------------------------------------------------------


def _point_home_at(monkeypatch, path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KRELLBOT_HOME", str(path))
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("USERPROFILE", str(path))
    monkeypatch.setattr("pathlib.Path.home", lambda: path)
    return path


def _add_skipped_files(home: Path) -> None:
    """A bad pack file, and a bad job file a workstation start recorded."""

    bad_pack = home / "packs" / "zz-bad.json"
    bad_pack.parent.mkdir(parents=True, exist_ok=True)
    bad_pack.write_bytes(LATIN_1_PACK)
    os.utime(bad_pack, (CHANGED_AT, CHANGED_AT))
    _write_good_jobs(home, terminal_only=True)
    bad_job = home / "research-jobs" / "bad-job.json"
    BAD_JOB_FILES["invalid-json"](bad_job)
    os.utime(bad_job, (CHANGED_AT, CHANGED_AT))


_VOLATILE_KEYS = {"ts", "ts_ms", "equity_ts"}


def _stable(value: object) -> object:
    """``value`` without its clock readings."""

    if isinstance(value, dict):
        return {key: _stable(item) for key, item in value.items() if key not in _VOLATILE_KEYS}
    if isinstance(value, list):
        return [_stable(item) for item in value]
    return value


def _trading_work(home: Path) -> dict:
    """What a tick wrote: its journal records and the paper wallet and loss state, without clock readings."""

    records = [
        _stable(json.loads(line))
        for path in sorted((home / "journal").glob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    state = {
        name: _stable(json.loads((home / "run" / name).read_text(encoding="utf-8")))
        for name in ("paper-kraken.json", "daily-loss-kraken.json")
    }
    return {"journal": records, "state": state}


def test_skipped_files_leave_the_scheduled_ticks_exit_code_and_trading_work_unchanged(
    tmp_path: Path, fresh_keyring, monkeypatch, capsys
) -> None:
    outcomes = {}
    for name in ("clean", "with-skipped-files"):
        home = _point_home_at(monkeypatch, tmp_path / name)
        _arm_paper(home)
        kb_notifications.update_settings(home, {"desktop_enabled": True})
        if name == "with-skipped-files":
            _add_skipped_files(home)
            api_jobs.JobManager(home=home)
        fake = kb_notifications.FakeNotifier()
        monkeypatch.setattr(kb_notifications, "default_notifier", lambda home, fake=fake: fake)
        capsys.readouterr()

        rc = _scheduled_tick(monkeypatch)

        outcomes[name] = {
            "rc": rc,
            "out": capsys.readouterr().out,
            "work": _trading_work(home),
            "sent": sorted((row["title"], row["body"]) for row in fake.sent),
        }

    clean, dirty = outcomes["clean"], outcomes["with-skipped-files"]
    assert clean["rc"] == dirty["rc"] == 0
    assert "kraken SUIUSD tick-alerts (paper):" in clean["out"]
    assert dirty["out"] == clean["out"]
    assert dirty["work"] == clean["work"]
    assert clean["sent"] == [(FEED_STALE_TITLE, "count=1 code=candle_stale venue=kraken pair=SUIUSD ack=in-app")]
    assert dirty["sent"] == sorted(
        [
            *clean["sent"],
            (JOB_FILE_SKIPPED_TITLE, "count=1 code=research-jobs/bad-job.json ack=in-app"),
            (PACK_FILE_SKIPPED_TITLE, "count=1 code=packs/zz-bad.json ack=in-app"),
        ]
    )


@pytest.mark.parametrize("first", ["tick", "workstation"])
def test_each_skipped_file_is_notified_once_whichever_process_sees_it_first(
    home: Path, fresh_keyring, monkeypatch, first: str
) -> None:
    _arm_paper(home)
    kb_notifications.update_settings(home, {"desktop_enabled": True})
    _add_skipped_files(home)
    tick_notifier = kb_notifications.FakeNotifier()
    monkeypatch.setattr(kb_notifications, "default_notifier", lambda home: tick_notifier)
    workstation_notifier = kb_notifications.FakeNotifier()
    # The workstation starts (and records the skipped job file) before either process collects alerts.
    app, auth = _workstation(home, workstation_notifier)

    if first == "tick":
        assert _scheduled_tick(monkeypatch) == 0
        _poll_operations(app, auth)
    else:
        _poll_operations(app, auth)
        assert _scheduled_tick(monkeypatch) == 0
    _poll_operations(app, auth)
    assert _scheduled_tick(monkeypatch) == 0
    _poll_operations(app, auth)

    sent = [row["title"] for row in [*tick_notifier.sent, *workstation_notifier.sent]]
    assert sorted(sent) == sorted([FEED_STALE_TITLE, JOB_FILE_SKIPPED_TITLE, PACK_FILE_SKIPPED_TITLE])
    if first == "tick":
        assert workstation_notifier.sent == []
    else:
        assert [row["title"] for row in tick_notifier.sent] == [FEED_STALE_TITLE]
    assert kb_notifications.delivery_status(home)["channels"]["desktop"]["pending"] == 0


def test_an_acknowledgement_made_in_operations_holds_in_the_scheduled_ticks_pass(
    home: Path, fresh_keyring, monkeypatch
) -> None:
    _arm_paper(home)
    _add_skipped_files(home)
    app, csrf, session = _started(home)
    workstation_notifier = kb_notifications.FakeNotifier()
    app.state.krellbot.alert_notifier = workstation_notifier
    skipped = [alert for alert in _alerts(app, session) if alert["kind"] in SKIPPED_KINDS]
    assert sorted(alert["code"] for alert in skipped) == ["packs/zz-bad.json", "research-jobs/bad-job.json"]
    for alert in skipped:
        assert _acknowledge(app, csrf, session, alert["id"])["acknowledged"] is True

    # The person turns notifications on; the next scheduled tick sends only what is not acknowledged.
    kb_notifications.update_settings(home, {"desktop_enabled": True})
    tick_notifier = kb_notifications.FakeNotifier()
    monkeypatch.setattr(kb_notifications, "default_notifier", lambda home: tick_notifier)

    assert _scheduled_tick(monkeypatch) == 0

    assert [row["title"] for row in tick_notifier.sent] == [FEED_STALE_TITLE]
    in_tick = {alert.id: alert for alert in app_alerts.collect(home, now=int(time.time()))}
    assert all(in_tick[alert["id"]].acknowledged for alert in skipped)
    assert all(alert["acknowledged"] for alert in _alerts(app, session) if alert["kind"] in SKIPPED_KINDS)
    assert workstation_notifier.sent == []

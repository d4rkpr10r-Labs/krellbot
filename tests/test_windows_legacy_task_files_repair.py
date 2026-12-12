r"""Install and Enable repair the Windows task files an earlier build wrote for this home in the old form.

Builds v0.9.5 to v0.9.9 wrote the hourly check's task file
(``<write root>\Tasks\krellbot-tick.xml``), and v0.9.9 the missed-check
alert's (``krellbot-heartbeat.xml``), in a form Windows does not register: on
Windows 11, ``schtasks /Create /XML`` refused them at their first line, which
declares ``encoding="UTF-8"``. Whether it would also refuse ``version="1.2"``,
the calendar trigger with no schedule or the ``Actions`` ``Context`` that
names no principal is not known. Upgrading keeps the files.
Install took any tick file as installed and left a present heartbeat file as
it was, so Enable registered the old bytes again. A home whose tick file is
present reads installed, and the app then sends Enable alone, so Enable
repairs the files too, before it registers them.

Install and Enable rewrite such a file in the current form, with the
executable a fresh install would write, when all of these hold:

* its bytes are exactly what one of those builds wrote for this home and that
  executable;
* this home's owner file claims it: it names this home, the hourly interval,
  and that executable;
* that executable is the one a fresh install would write now, so the tick,
  the heartbeat and the owner file still name one executable afterwards.

It writes a temporary file beside the old one and replaces it. The repair
registers and enables nothing itself: Enable then registers what is on disk,
as before. The tick and the heartbeat files are judged on their own. Anything
else stays byte for byte as it is, and install and Enable answer as they did:
a customized or unknown file, one written for another home, one this home's
owner file does not claim, and any file on Linux or macOS.

``subprocess.run`` is faked and ``sys.platform`` reads ``win32`` around the
scheduler calls, so these tests run on every platform and no scheduler is
touched.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from xml.sax.saxutils import escape

import pytest

from krellbot.service import render, supervise
from krellbot.service.supervise import FakeSupervisor, WindowsTaskSupervisor
from tests.test_ns06_api import TEST_PORT, _build_app, _post_json, asgi_call

BOOT_TOKEN = "boot-legacy-task-files"
EXE = r"C:\Users\tester\AppData\Local\Programs\Krellbot\krellbot.exe"
TICK = r"\krellbot\tick"
HEARTBEAT = r"\krellbot\heartbeat"
TICK_FILE = "krellbot-tick.xml"
HEARTBEAT_FILE = "krellbot-heartbeat.xml"
QUERY = ["schtasks", "/Query", "/TN", TICK, "/XML"]
ANSWER = {"schema_version": "1", "installed": True, "enabled": False, "last_error": None}

# What v0.9.5 to v0.9.9 wrote for the tick (``render_windows``, unchanged
# across those tags) and v0.9.9 for the heartbeat (``render_heartbeat_windows``),
# with ``{home}`` and ``{exe}`` XML-escaped. Typed out here, apart from the
# code under test; the digests below tie them to those builds' bytes.
LEGACY_TICK = r"""<?xml version="1.0" encoding="UTF-8"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>krellbot</Author>
    <URI>\krellbot\tick</URI>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T00:01:00</StartBoundary>
      <Repetition>
        <Interval>PT1H</Interval>
      </Repetition>
    </CalendarTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>%SystemRoot%\System32\cmd.exe</Command>
      <Arguments>/d /c set "KRELLBOT_HOME={home}" &amp;&amp; "{exe}" tick</Arguments>
      <WorkingDirectory>{home}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""

LEGACY_HEARTBEAT = r"""<?xml version="1.0" encoding="UTF-8"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>krellbot</Author>
    <URI>\krellbot\heartbeat</URI>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T00:00:00</StartBoundary>
      <Repetition>
        <Interval>PT15M</Interval>
      </Repetition>
    </CalendarTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT5M</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>%SystemRoot%\System32\cmd.exe</Command>
      <Arguments>/d /c set "KRELLBOT_HOME={home}" &amp;&amp; "{exe}" service heartbeat</Arguments>
      <WorkingDirectory>{home}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""

# Someone else's daily task under the tick's file name.
UNKNOWN = b"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><URI>\\Someone\\else</URI></RegistrationInfo>
  <Triggers><CalendarTrigger><StartBoundary>2026-01-01T08:00:00</StartBoundary>
    <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger></Triggers>
  <Actions Context="Author"><Exec><Command>notepad.exe</Command></Exec></Actions>
</Task>
"""


def _legacy_tick(executable: str, home) -> bytes:
    return LEGACY_TICK.format(home=escape(str(home)), exe=escape(executable)).encode("utf-8")


def _legacy_heartbeat(executable: str, home) -> bytes:
    return LEGACY_HEARTBEAT.format(home=escape(str(home)), exe=escape(executable)).encode("utf-8")


def _current_tick(home: Path, executable: str = EXE) -> bytes:
    return render.render_windows(executable, home)


def _current_heartbeat(home: Path, executable: str = EXE) -> bytes:
    return render.render_heartbeat_windows(executable, home)


# sha256 of the original renderers' output, computed from
# ``git show <tag>:src/krellbot/service/render.py``: the tick from v0.9.5,
# v0.9.6, v0.9.7, v0.9.9 and 59ec9b6 (all the same bytes; v0.9.8's render.py
# is v0.9.5's blob 868fb77), the heartbeat from v0.9.9 and 59ec9b6. The
# first tick digest is the pin ``test_the_tick_unit_bytes_are_unchanged``
# held before the schema fix.
POSIX_INPUTS = ("/usr/local/bin/krellbot", PurePosixPath("/home/op/.krellbot"))
WINDOWS_INPUTS = (
    r"C:\Users\Jürgen & Co\AppData\Local\Krellbot\krellbot.exe",
    PureWindowsPath(r"C:\Users\Jürgen & Co\.krellbot <x>"),
)
SHIPPED_DIGESTS = [
    pytest.param("tick", *POSIX_INPUTS, "f6d832096072202becb78c9491dd629905fbbdac2304c29420c8efa03fc80341", id="tick"),
    pytest.param(
        "tick",
        *WINDOWS_INPUTS,
        "2e056708992b4a68ae0cab0e1bfc0a9c44d93f77eddd6b2fcea7e4c1f78dece1",
        id="tick, escaped Windows paths",
    ),
    pytest.param(
        "heartbeat", *POSIX_INPUTS, "1aca89c42ce1071b8d3eb509c27e9fec4ebb1ca3437fe5fcd179912d0c8db97e", id="heartbeat"
    ),
    pytest.param(
        "heartbeat",
        *WINDOWS_INPUTS,
        "f46364e95dbaefd83e16f523c74c9ad3d9d773aec114a1f3da3c4300413e09c6",
        id="heartbeat, escaped Windows paths",
    ),
]


def _sha256(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


# ---- the home on disk -------------------------------------------------------


def _write_owner(home: Path, *, executable: str = EXE, krellbot_home: str | None = None, interval: str = "hourly"):
    """The owner file as ``service.install`` writes it (unchanged since v0.9.5)."""
    path = home / "service" / "owners" / "default.owner"
    path.parent.mkdir(parents=True, exist_ok=True)
    claimed = str(home) if krellbot_home is None else krellbot_home
    body = f"# krellbot supervised execution owner\nexecutable={executable}\nkrellbot_home={claimed}\ninterval={interval}\n"
    path.write_bytes(body.encode("utf-8"))
    return path


def _write_tasks(write_root: Path, *, tick: bytes | None, heartbeat: bytes | None) -> Path:
    tasks = write_root / "Tasks"
    tasks.mkdir(parents=True, exist_ok=True)
    for name, body in ((TICK_FILE, tick), (HEARTBEAT_FILE, heartbeat)):
        if body is not None:
            (tasks / name).write_bytes(body)
    return tasks


def _files(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(folder.iterdir())}


# The text ``schtasks /Create /XML`` printed on a Windows 11 computer (build
# 26300.9457) for a task file whose first line declares ``encoding="UTF-8"``,
# as every file in the old form does. The text is what was observed; its CR LF
# line ends are assumed, not observed. And what Enable then records: the label
# ``_run_checked`` gives it, then that text as ``subprocess.run(text=True)``
# reads it, its line ends as LF, stripped.
REFUSAL = b"ERROR: The task XML is malformed.\r\n\r\n(1,40)::ERROR: unable to switch the encoding\r\n"
REFUSED = "schtasks create: ERROR: The task XML is malformed.\n\n(1,40)::ERROR: unable to switch the encoding"


def _read_as_text(raw: bytes) -> str:
    """``raw`` as ``subprocess.run(text=True)`` hands it over: decoded, each CR LF or lone CR as LF."""
    return raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


class _Schtasks:
    """A fake ``subprocess.run`` for ``schtasks`` that records every call.

    ``/Create /XML`` registers the file's bytes as it reads them then,
    ``/Change /ENABLE`` turns a registered task on, and ``/Query /XML``
    answers with the definition of a task that is on. The scheduler routes
    turn any exception into ``last_error``, so a test asserts on ``calls``.
    Output asked for as text reads as ``subprocess.run(text=True)`` reads it.

    With ``refuse_old_form``, ``/Create`` refuses what Windows 11 was seen to
    refuse: a file whose first line declares ``encoding="UTF-8"``, as every
    file in the old form does, with the text Windows gave (``REFUSAL``). It
    takes any other file, the current form included. Without it, ``/Create``
    takes any file, so a test sees exactly what Enable offered.
    """

    def __init__(self, *, refuse_old_form: bool = False) -> None:
        self.refuse_old_form = refuse_old_form
        self.calls: list[list[str]] = []
        self.registered: dict[str, bytes] = {}
        self.enabled: list[str] = []

    def __call__(self, argv, **kwargs):
        argv = [str(arg) for arg in argv]
        self.calls.append(argv)
        text = bool(kwargs.get("text"))

        def done(returncode: int, out: bytes = b"", err: bytes = b"") -> subprocess.CompletedProcess:
            if text:
                return subprocess.CompletedProcess(
                    argv, returncode, stdout=_read_as_text(out), stderr=_read_as_text(err)
                )
            return subprocess.CompletedProcess(argv, returncode, stdout=out, stderr=err)

        if argv[:3] == ["schtasks", "/Create", "/TN"] and argv[4:5] == ["/XML"] and argv[6:] == ["/F"]:
            body = Path(argv[5]).read_bytes()
            if self.refuse_old_form and b'encoding="UTF-8"' in body.split(b"\n", 1)[0]:
                return done(1, err=REFUSAL)
            self.registered[argv[3]] = body
            return done(0, b"SUCCESS: The scheduled task has successfully been created.\r\n")
        if argv[:3] == ["schtasks", "/Change", "/TN"] and argv[4:] == ["/ENABLE"] and argv[3] in self.registered:
            self.enabled.append(argv[3])
            return done(0, b"SUCCESS: The parameters of scheduled task have been changed.\r\n")
        if argv[:3] == ["schtasks", "/Query", "/TN"] and argv[4:] == ["/XML"]:
            if argv[3] in self.enabled:
                return done(0, self.registered[argv[3]])
            return done(1, b"ERROR: The system cannot find the file specified.\r\n")
        raise AssertionError(f"no other process may run: {argv!r}")


class _Workstation:
    """The workstation behind a session, its scheduler routes on Windows' supervisor."""

    def __init__(self, home: Path, write_root: Path, *, executable: str = EXE, supervisor=None) -> None:
        self.app = _build_app(home, bootstrap_token=BOOT_TOKEN)
        state = self.app.state.krellbot
        state.scheduler_supervisor = supervisor if supervisor is not None else WindowsTaskSupervisor()
        state.scheduler_write_root = write_root
        state.scheduler_executable = executable
        origin = ("Origin", f"http://127.0.0.1:{TEST_PORT}")
        status, _headers, body, cookies = _post_json(
            self.app, "/api/v1/session/bootstrap", {"token": BOOT_TOKEN}, headers=[origin]
        )
        assert status == 200, body
        cookie = next(c for c in cookies if c.startswith("krellbot_session=")).split(";", 1)[0]
        # A same-origin GET carries no Origin and no CSRF header.
        self.read_headers = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Cookie", cookie)]
        self.write_headers = [
            ("Host", f"127.0.0.1:{TEST_PORT}"),
            origin,
            ("Cookie", cookie),
            ("X-Krellbot-CSRF", json.loads(body)["csrf_token"]),
        ]

    def read_scheduler(self) -> dict:
        status, _headers, body, _cookies = asgi_call(
            self.app, method="GET", path="/api/v1/scheduler", headers=self.read_headers
        )
        assert status == 200, body
        return json.loads(body)

    def scheduler(self, action: str) -> dict:
        status, _headers, body, _cookies = asgi_call(
            self.app,
            method="POST",
            path=f"/api/v1/scheduler/{action}",
            body=b"{}",
            headers=[*self.write_headers, ("Content-Type", "application/json")],
        )
        assert status == 200, body
        return json.loads(body)


@pytest.fixture
def write_root(home: Path) -> Path:
    return home / "user-home"


@pytest.fixture
def windows(monkeypatch):
    """``schtasks`` faked and ``sys.platform`` reading ``win32``; call once the app is built."""

    def use(*, refuse_old_form: bool = False) -> _Schtasks:
        fake = _Schtasks(refuse_old_form=refuse_old_form)
        monkeypatch.setattr(subprocess, "run", fake)
        monkeypatch.setattr(sys, "platform", "win32")
        return fake

    return use


def _enable_calls(tasks: Path, *, heartbeat: bool = True) -> list[list[str]]:
    """The ``schtasks`` calls Enable makes, as it always has: the tick, then any heartbeat file."""
    calls = [
        ["schtasks", "/Create", "/TN", TICK, "/XML", str(tasks / TICK_FILE), "/F"],
        ["schtasks", "/Change", "/TN", TICK, "/ENABLE"],
    ]
    if heartbeat:
        calls += [
            ["schtasks", "/Create", "/TN", HEARTBEAT, "/XML", str(tasks / HEARTBEAT_FILE), "/F"],
            ["schtasks", "/Change", "/TN", HEARTBEAT, "/ENABLE"],
        ]
    return calls


# ---- the copies the repair recognises --------------------------------------


@pytest.mark.parametrize(("kind", "executable", "home", "digest"), SHIPPED_DIGESTS)
def test_these_fixtures_are_the_bytes_the_shipped_builds_wrote(kind, executable, home, digest):
    legacy = _legacy_tick if kind == "tick" else _legacy_heartbeat

    assert _sha256(legacy(executable, home)) == digest


@pytest.mark.parametrize(("kind", "executable", "home", "digest"), SHIPPED_DIGESTS)
def test_the_frozen_copies_the_repair_recognises_are_the_bytes_the_shipped_builds_wrote(kind, executable, home, digest):
    frozen = supervise._legacy_windows_tick_xml if kind == "tick" else supervise._legacy_windows_heartbeat_xml

    assert _sha256(frozen(executable, home)) == digest


@pytest.mark.parametrize(
    ("executable", "home"),
    [
        pytest.param('C:\\bad"exe', PureWindowsPath(r"C:\Users\me\.krellbot"), id='" in the executable'),
        pytest.param(EXE, PureWindowsPath(r"C:\Users\100%\.krellbot"), id="% in the home"),
        pytest.param(EXE, PureWindowsPath("C:\\Users\\me\\a^b"), id="^ in the home"),
    ],
)
def test_the_frozen_copies_refuse_what_the_shipped_builds_refused(executable, home):
    # Those builds never wrote a file for such a path, so none is recognised.
    for frozen in (supervise._legacy_windows_tick_xml, supervise._legacy_windows_heartbeat_xml):
        with pytest.raises(ValueError):
            frozen(executable, home)


# ---- the retry after an upgrade ---------------------------------------------


def test_install_rewrites_both_legacy_files_and_the_enable_after_it_registers_the_corrected_definitions(
    home, fresh_keyring, write_root, windows
):
    tasks = _write_tasks(write_root, tick=_legacy_tick(EXE, home), heartbeat=_legacy_heartbeat(EXE, home))
    owner = _write_owner(home)
    owner_bytes = owner.read_bytes()
    workstation = _Workstation(home, write_root)
    # A scheduler that refuses the old form, as Windows was seen to.
    fake = windows(refuse_old_form=True)

    installed = workstation.scheduler("install")
    install_calls = list(fake.calls)

    assert installed == ANSWER
    assert _files(tasks) == {HEARTBEAT_FILE: _current_heartbeat(home), TICK_FILE: _current_tick(home)}
    assert owner.read_bytes() == owner_bytes
    # Install registered and enabled nothing: it ran only the status query.
    assert install_calls == [QUERY]

    enabled = workstation.scheduler("enable")

    assert enabled == {**ANSWER, "enabled": True}
    assert fake.calls[len(install_calls) :] == [
        ["schtasks", "/Create", "/TN", TICK, "/XML", str(tasks / TICK_FILE), "/F"],
        ["schtasks", "/Change", "/TN", TICK, "/ENABLE"],
        ["schtasks", "/Create", "/TN", HEARTBEAT, "/XML", str(tasks / HEARTBEAT_FILE), "/F"],
        ["schtasks", "/Change", "/TN", HEARTBEAT, "/ENABLE"],
        QUERY,
    ]
    assert fake.registered == {TICK: _current_tick(home), HEARTBEAT: _current_heartbeat(home)}
    assert fake.enabled == [TICK, HEARTBEAT]


def test_the_apps_retry_reads_then_enables_and_registers_the_corrected_definitions(
    home, fresh_keyring, write_root, windows
):
    """The requests the app makes for a home whose tick file is present: a read, then Enable alone.

    The tick file makes the scheduler read installed. Start's hourly check
    then sends no install, because it installs only when the scheduler reads
    not installed (``frontend/src/features/onboarding/FirstRunWizard.tsx:308``),
    and goes straight to Enable (``:322``); Operations' Install button is
    disabled once installed (``frontend/src/features/operations/SchedulerPanel.tsx:194``).
    """
    tasks = _write_tasks(write_root, tick=_legacy_tick(EXE, home), heartbeat=_legacy_heartbeat(EXE, home))
    owner = _write_owner(home)
    owner_bytes = owner.read_bytes()
    workstation = _Workstation(home, write_root)
    # A scheduler that refuses the old form, as Windows was seen to.
    fake = windows(refuse_old_form=True)

    assert workstation.read_scheduler() == ANSWER
    assert workstation.scheduler("enable") == {**ANSWER, "enabled": True}

    # The read's query, Enable's calls as they always were, Enable's own query.
    assert fake.calls == [QUERY, *_enable_calls(tasks), QUERY]
    assert list(fake.registered.items()) == [(TICK, _current_tick(home)), (HEARTBEAT, _current_heartbeat(home))]
    assert fake.enabled == [TICK, HEARTBEAT]
    assert _files(tasks) == {HEARTBEAT_FILE: _current_heartbeat(home), TICK_FILE: _current_tick(home)}
    assert owner.read_bytes() == owner_bytes


# ---- what stays as it is ----------------------------------------------------


def _customized(change):
    def files(home: Path) -> tuple[bytes, bytes]:
        return change(_legacy_tick(EXE, home), "PT1H"), change(_legacy_heartbeat(EXE, home), "PT15M")

    return files


def _one_more_space(body: bytes, _interval: str) -> bytes:
    changed = body.replace(b"<Priority>7</Priority>\n", b"<Priority>7</Priority> \n")
    assert changed != body
    return changed


def _another_interval(body: bytes, interval: str) -> bytes:
    changed = body.replace(f"<Interval>{interval}</Interval>".encode(), b"<Interval>PT2H</Interval>")
    assert changed != body
    return changed


def _crlf(body: bytes, _interval: str) -> bytes:
    return body.replace(b"\n", b"\r\n")


def _note_at_the_end(body: bytes, _interval: str) -> bytes:
    return body + b"<!-- kept by hand -->\n"


def _other_home(home: Path) -> Path:
    # A sibling folder whose name starts with this home's.
    return home.with_name(home.name + "-other")


LEFT_AS_IS = [
    pytest.param(
        _customized(_one_more_space), lambda home: _write_owner(home), ANSWER, id="customized: one more space"
    ),
    pytest.param(
        _customized(_another_interval), lambda home: _write_owner(home), ANSWER, id="customized: another interval"
    ),
    pytest.param(
        _customized(_crlf), lambda home: _write_owner(home), ANSWER, id="customized: saved with CRLF line ends"
    ),
    pytest.param(
        _customized(_note_at_the_end), lambda home: _write_owner(home), ANSWER, id="customized: a note at the end"
    ),
    pytest.param(lambda home: (UNKNOWN, UNKNOWN), lambda home: _write_owner(home), ANSWER, id="unknown XML"),
    pytest.param(
        lambda home: (_legacy_tick(EXE, _other_home(home)), _legacy_heartbeat(EXE, _other_home(home))),
        lambda home: _write_owner(home),
        ANSWER,
        id="legacy files for another home",
    ),
    pytest.param(
        lambda home: (_legacy_tick(EXE, home), _legacy_heartbeat(EXE, home)),
        lambda home: None,
        ANSWER,
        id="no owner file",
    ),
    pytest.param(
        lambda home: (_legacy_tick(EXE, home), _legacy_heartbeat(EXE, home)),
        lambda home: _write_owner(home, krellbot_home=str(_other_home(home))),
        ANSWER,
        id="an owner file for another home",
    ),
    pytest.param(
        lambda home: (_legacy_tick(EXE, home), _legacy_heartbeat(EXE, home)),
        lambda home: _write_owner(home, executable=r"C:\Program Files\Other\other.exe"),
        ANSWER,
        id="an owner file naming another executable",
    ),
    pytest.param(
        lambda home: (_legacy_tick(EXE, home), _legacy_heartbeat(EXE, home)),
        lambda home: _write_owner(home, interval="daily"),
        ANSWER,
        id="an owner file that is not hourly",
    ),
    pytest.param(
        lambda home: (_legacy_tick(EXE, home), _legacy_heartbeat(EXE, home)),
        lambda home: _write_owner(home).write_bytes(b"executable=\xff\xfe\nkrellbot_home=\xff\n"),
        # Install answered this before the repair too: the heartbeat's
        # executable is looked up in the owner file, which fails to decode.
        {**ANSWER, "last_error": "heartbeat_install_failed"},
        id="an owner file that is not UTF-8",
    ),
]


@pytest.mark.parametrize(("files", "owner", "answer"), LEFT_AS_IS)
def test_install_leaves_files_it_cannot_prove_are_this_homes_legacy_files_exactly_as_they_are(
    home, fresh_keyring, write_root, windows, files, owner, answer
):
    tick, heartbeat = files(home)
    tasks = _write_tasks(write_root, tick=tick, heartbeat=heartbeat)
    owner(home)
    before = _files(tasks)
    workstation = _Workstation(home, write_root)
    fake = windows()

    assert workstation.scheduler("install") == answer
    assert _files(tasks) == before
    assert fake.calls == [QUERY]

    workstation.scheduler("enable")
    assert fake.registered == {TICK: tick, HEARTBEAT: heartbeat}
    assert fake.enabled == [TICK, HEARTBEAT]


# The files and the owner file agree on the executable, but this build runs
# from another one (a site install keeps each build in its own versions
# folder). The repair would leave the tick, the heartbeat and the owner file
# naming different executables, so it leaves them all.
EARLIER_BUILD = r"C:\Users\tester\AppData\Local\Krellbot\versions\0.9.9\krellbot.exe"
THIS_BUILD = r"C:\Users\tester\AppData\Local\Krellbot\versions\0.10.0\krellbot.exe"


def test_install_leaves_legacy_files_naming_a_build_that_moved_as_they_are(home, fresh_keyring, write_root, windows):
    tick, heartbeat = _legacy_tick(EARLIER_BUILD, home), _legacy_heartbeat(EARLIER_BUILD, home)
    tasks = _write_tasks(write_root, tick=tick, heartbeat=heartbeat)
    _write_owner(home, executable=EARLIER_BUILD)
    workstation = _Workstation(home, write_root, executable=THIS_BUILD)
    fake = windows()

    assert workstation.scheduler("install") == ANSWER
    assert _files(tasks) == {HEARTBEAT_FILE: heartbeat, TICK_FILE: tick}
    assert fake.calls == [QUERY]


ENABLE_LEFT_AS_IS = [pytest.param(*case.values[:2], id=case.id) for case in LEFT_AS_IS]


@pytest.mark.parametrize(("files", "owner"), ENABLE_LEFT_AS_IS)
def test_enable_leaves_files_it_cannot_prove_are_this_homes_legacy_files_exactly_as_they_are(
    home, fresh_keyring, write_root, windows, files, owner
):
    tick, heartbeat = files(home)
    tasks = _write_tasks(write_root, tick=tick, heartbeat=heartbeat)
    owner(home)
    before = _files(tasks)
    workstation = _Workstation(home, write_root)
    fake = windows()

    # Enable registers the files that are there, as it did before.
    assert workstation.scheduler("enable") == {**ANSWER, "enabled": True}
    assert _files(tasks) == before
    assert fake.calls == [*_enable_calls(tasks), QUERY]
    assert list(fake.registered.items()) == [(TICK, tick), (HEARTBEAT, heartbeat)]


def test_enable_leaves_legacy_files_naming_a_build_that_moved_as_they_are(home, fresh_keyring, write_root, windows):
    tick, heartbeat = _legacy_tick(EARLIER_BUILD, home), _legacy_heartbeat(EARLIER_BUILD, home)
    tasks = _write_tasks(write_root, tick=tick, heartbeat=heartbeat)
    _write_owner(home, executable=EARLIER_BUILD)
    workstation = _Workstation(home, write_root, executable=THIS_BUILD)
    fake = windows()

    assert workstation.scheduler("enable") == {**ANSWER, "enabled": True}
    assert _files(tasks) == {HEARTBEAT_FILE: heartbeat, TICK_FILE: tick}
    assert fake.calls == [*_enable_calls(tasks), QUERY]
    assert list(fake.registered.items()) == [(TICK, tick), (HEARTBEAT, heartbeat)]


def test_install_never_writes_through_a_link_to_a_legacy_file(home, fresh_keyring, write_root, windows, tmp_path):
    elsewhere = tmp_path / "elsewhere.xml"
    elsewhere.write_bytes(_legacy_tick(EXE, home))
    tasks = _write_tasks(write_root, tick=None, heartbeat=_current_heartbeat(home))
    try:
        (tasks / TICK_FILE).symlink_to(elsewhere)
    except OSError as exc:  # Windows without the symlink privilege
        pytest.skip(f"cannot create a symbolic link here: {exc}")
    _write_owner(home)
    workstation = _Workstation(home, write_root)
    windows()

    assert workstation.scheduler("install") == ANSWER
    assert (tasks / TICK_FILE).is_symlink()
    assert elsewhere.read_bytes() == _legacy_tick(EXE, home)


# ---- one file legacy, the other not ----------------------------------------


def _old_tick(home: Path) -> bytes:
    return _legacy_tick(EXE, home)


def _old_heartbeat(home: Path) -> bytes:
    return _legacy_heartbeat(EXE, home)


def _customized_tick(home: Path) -> bytes:
    return _one_more_space(_legacy_tick(EXE, home), "PT1H")


def _customized_heartbeat(home: Path) -> bytes:
    return _one_more_space(_legacy_heartbeat(EXE, home), "PT15M")


@pytest.mark.parametrize(
    ("tick", "heartbeat", "tick_after", "heartbeat_after"),
    [
        pytest.param(
            _old_tick, _current_heartbeat, _current_tick, _current_heartbeat, id="legacy tick, current heartbeat"
        ),
        pytest.param(
            _current_tick, _old_heartbeat, _current_tick, _current_heartbeat, id="current tick, legacy heartbeat"
        ),
        pytest.param(
            _old_tick,
            _customized_heartbeat,
            _current_tick,
            _customized_heartbeat,
            id="legacy tick, customized heartbeat",
        ),
        pytest.param(
            _customized_tick,
            _old_heartbeat,
            _customized_tick,
            _current_heartbeat,
            id="customized tick, legacy heartbeat",
        ),
        pytest.param(_old_tick, None, _current_tick, _current_heartbeat, id="legacy tick, no heartbeat file yet"),
    ],
)
def test_the_tick_and_the_heartbeat_files_are_judged_on_their_own(
    home, fresh_keyring, write_root, windows, tick, heartbeat, tick_after, heartbeat_after
):
    tasks = _write_tasks(write_root, tick=tick(home), heartbeat=None if heartbeat is None else heartbeat(home))
    _write_owner(home)
    workstation = _Workstation(home, write_root)
    fake = windows()

    assert workstation.scheduler("install") == ANSWER
    assert _files(tasks) == {HEARTBEAT_FILE: heartbeat_after(home), TICK_FILE: tick_after(home)}
    assert fake.calls == [QUERY]

    workstation.scheduler("enable")
    assert fake.registered == {TICK: tick_after(home), HEARTBEAT: heartbeat_after(home)}


@pytest.mark.parametrize(
    ("tick", "heartbeat", "tick_after", "heartbeat_after"),
    [
        pytest.param(
            _old_tick, _current_heartbeat, _current_tick, _current_heartbeat, id="legacy tick, current heartbeat"
        ),
        pytest.param(
            _current_tick, _old_heartbeat, _current_tick, _current_heartbeat, id="current tick, legacy heartbeat"
        ),
        pytest.param(
            _old_tick,
            _customized_heartbeat,
            _current_tick,
            _customized_heartbeat,
            id="legacy tick, customized heartbeat",
        ),
        pytest.param(
            _customized_tick,
            _old_heartbeat,
            _customized_tick,
            _current_heartbeat,
            id="customized tick, legacy heartbeat",
        ),
        # Enable adds no missing heartbeat file; install does.
        pytest.param(_old_tick, None, _current_tick, None, id="legacy tick, no heartbeat file"),
    ],
)
def test_enable_judges_the_tick_and_the_heartbeat_files_on_their_own(
    home, fresh_keyring, write_root, windows, tick, heartbeat, tick_after, heartbeat_after
):
    tasks = _write_tasks(write_root, tick=tick(home), heartbeat=None if heartbeat is None else heartbeat(home))
    _write_owner(home)
    workstation = _Workstation(home, write_root)
    fake = windows()

    assert workstation.scheduler("enable") == {**ANSWER, "enabled": True}
    after = {TICK_FILE: tick_after(home)}
    registered = [(TICK, tick_after(home))]
    if heartbeat_after is not None:
        after[HEARTBEAT_FILE] = heartbeat_after(home)
        registered.append((HEARTBEAT, heartbeat_after(home)))
    assert _files(tasks) == after
    assert fake.calls == [*_enable_calls(tasks, heartbeat=heartbeat_after is not None), QUERY]
    assert list(fake.registered.items()) == registered


def test_a_fresh_install_rewrites_the_legacy_heartbeat_file_it_finds_for_this_home(
    home, fresh_keyring, write_root, windows
):
    # The tick file and the owner file are gone (removed by hand, say); the
    # heartbeat file v0.9.9 wrote for this home is not. Install writes the
    # tick and the owner file afresh, which claims this home, then rewrites
    # the heartbeat file instead of keeping it because it is present.
    tasks = _write_tasks(write_root, tick=None, heartbeat=_legacy_heartbeat(EXE, home))
    workstation = _Workstation(home, write_root)
    fake = windows()

    assert workstation.scheduler("install") == ANSWER
    assert _files(tasks) == {HEARTBEAT_FILE: _current_heartbeat(home), TICK_FILE: _current_tick(home)}
    assert fake.calls == [QUERY]


# ---- how the rewrite lands --------------------------------------------------


def _refuse_replacing(monkeypatch, name: str) -> list[str]:
    """Make ``os.replace`` onto ``name`` fail, as a file another process holds open does on Windows."""
    real_replace = os.replace
    refused: list[str] = []

    def replace(src, dst, *args, **kwargs):
        if Path(dst).name == name:
            refused.append(str(dst))
            raise PermissionError(13, "The process cannot access the file", str(dst))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    return refused


def test_a_tick_file_that_cannot_be_replaced_stays_whole_and_install_answers_as_before(
    home, fresh_keyring, write_root, windows, monkeypatch
):
    tasks = _write_tasks(write_root, tick=_legacy_tick(EXE, home), heartbeat=_legacy_heartbeat(EXE, home))
    _write_owner(home)
    workstation = _Workstation(home, write_root)
    windows()
    refused = _refuse_replacing(monkeypatch, TICK_FILE)

    # The Enable after it meets the old tick as it did before the repair
    # existed, and reports what Windows says.
    assert workstation.scheduler("install") == ANSWER
    assert refused == [str(tasks / TICK_FILE)]
    assert _files(tasks) == {HEARTBEAT_FILE: _current_heartbeat(home), TICK_FILE: _legacy_tick(EXE, home)}


def test_a_heartbeat_file_that_cannot_be_replaced_stays_whole_and_install_says_the_heartbeat_failed(
    home, fresh_keyring, write_root, windows, monkeypatch
):
    tasks = _write_tasks(write_root, tick=_legacy_tick(EXE, home), heartbeat=_legacy_heartbeat(EXE, home))
    _write_owner(home)
    workstation = _Workstation(home, write_root)
    windows()
    refused = _refuse_replacing(monkeypatch, HEARTBEAT_FILE)

    # As when a missing heartbeat file can't be written: the missed-check
    # alert is not set up.
    assert workstation.scheduler("install") == {**ANSWER, "last_error": "heartbeat_install_failed"}
    assert refused == [str(tasks / HEARTBEAT_FILE)]
    assert _files(tasks) == {HEARTBEAT_FILE: _legacy_heartbeat(EXE, home), TICK_FILE: _current_tick(home)}


def test_a_tick_file_enable_cannot_replace_is_offered_as_it_is_and_task_schedulers_refusal_is_reported(
    home, fresh_keyring, write_root, windows, monkeypatch
):
    tasks = _write_tasks(write_root, tick=_legacy_tick(EXE, home), heartbeat=_legacy_heartbeat(EXE, home))
    _write_owner(home)
    workstation = _Workstation(home, write_root)
    fake = windows(refuse_old_form=True)
    refused = _refuse_replacing(monkeypatch, TICK_FILE)

    # Enable goes on as it did before the repair: it offers the old tick,
    # Task Scheduler refuses it, and Enable says what Task Scheduler said.
    assert workstation.scheduler("enable") == {**ANSWER, "last_error": REFUSED}
    assert refused == [str(tasks / TICK_FILE)]
    assert _files(tasks) == {HEARTBEAT_FILE: _current_heartbeat(home), TICK_FILE: _legacy_tick(EXE, home)}
    assert fake.calls == [*_enable_calls(tasks)[:1], QUERY]
    assert fake.registered == {}


@pytest.mark.parametrize(
    ("refuse_old_form", "last_error"),
    [
        # Enable's own error takes the one last_error slot, as when install
        # answered heartbeat_install_failed and the Enable after it failed.
        pytest.param(True, REFUSED, id="Task Scheduler refuses the old heartbeat file"),
        # A scheduler that took the old file would leave install's code.
        pytest.param(False, "heartbeat_install_failed", id="a scheduler that takes the old heartbeat file"),
    ],
)
def test_a_heartbeat_file_enable_cannot_replace_leaves_the_hourly_check_on_and_says_so(
    home, fresh_keyring, write_root, windows, monkeypatch, refuse_old_form, last_error
):
    tasks = _write_tasks(write_root, tick=_legacy_tick(EXE, home), heartbeat=_legacy_heartbeat(EXE, home))
    _write_owner(home)
    workstation = _Workstation(home, write_root)
    fake = windows(refuse_old_form=refuse_old_form)
    refused = _refuse_replacing(monkeypatch, HEARTBEAT_FILE)

    assert workstation.scheduler("enable") == {**ANSWER, "enabled": True, "last_error": last_error}
    assert refused == [str(tasks / HEARTBEAT_FILE)]
    assert _files(tasks) == {HEARTBEAT_FILE: _legacy_heartbeat(EXE, home), TICK_FILE: _current_tick(home)}
    if refuse_old_form:
        assert fake.calls == [*_enable_calls(tasks)[:3], QUERY]
        assert fake.registered == {TICK: _current_tick(home)}
    else:
        assert fake.calls == [*_enable_calls(tasks), QUERY]
        assert fake.registered == {TICK: _current_tick(home), HEARTBEAT: _legacy_heartbeat(EXE, home)}


# ---- other platforms --------------------------------------------------------


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_install_and_enable_on_linux_and_macos_read_and_write_no_windows_task_file(
    home, fresh_keyring, write_root, monkeypatch, platform
):
    tasks = _write_tasks(write_root, tick=_legacy_tick(EXE, home), heartbeat=_legacy_heartbeat(EXE, home))
    _write_owner(home)
    before = _files(tasks)
    supervisor = FakeSupervisor()
    workstation = _Workstation(home, write_root, supervisor=supervisor)
    monkeypatch.setattr(sys, "platform", platform)
    if platform == "linux":
        units = write_root / ".config" / "systemd" / "user"
        tick_units = render.render_systemd(EXE, home)
        heartbeat_units = render.render_heartbeat_systemd(EXE, home)
    else:
        units = write_root / "Library" / "LaunchAgents"
        tick_units = {"dev.krellbot.tick.plist": render.render_launchd(EXE, home)}
        heartbeat_units = {"dev.krellbot.heartbeat.plist": render.render_heartbeat_launchd(EXE, home)}
    units.mkdir(parents=True)
    for name, body in tick_units.items():
        (units / name).write_bytes(body)

    assert workstation.scheduler("install") == ANSWER
    assert _files(tasks) == before
    # The platform's own units are installed as before: the tick kept, the heartbeat added.
    assert _files(units) == {**tick_units, **heartbeat_units}
    assert supervisor.enable_calls == []

    assert workstation.scheduler("enable") == {**ANSWER, "enabled": True}
    assert _files(tasks) == before
    assert _files(units) == {**tick_units, **heartbeat_units}
    assert supervisor.enable_calls == [write_root]

r"""The Windows hourly check reads as enabled only when Windows says it is.

``WindowsTaskSupervisor.is_enabled`` asks ``schtasks /Query /TN
\krellbot\tick /XML`` for the registered task's definition. That XML does not
depend on the display language, unlike ``/V /FO LIST``. The task counts as
enabled only when ``Settings/Enabled`` is true and at least one of its clock
triggers (a calendar or time trigger) is enabled. Either ``Enabled`` defaults
to true when absent, as in the Task Scheduler schema. A task whose every
clock trigger is disabled never runs on the hour, so naming a next check for
it would be wrong.

Anything that can't establish the state reads as not enabled: a non-zero
exit, a timeout, an OS error, or output that is not one task definition.
Paper health then names no next check.

The output's XML declaration can claim UTF-16 while the bytes on the pipe are
in the console's code page, which XML parsers refuse. The supervisor decodes
the bytes leniently, drops the declaration, and then parses.

``subprocess.run`` is faked throughout: no ``schtasks`` process is spawned,
and the tests run on every platform.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from krellbot.service.supervise import WindowsTaskSupervisor
from tests.test_paper_health_next_check import NOW, _Workstation

QUERY = ["schtasks", "/Query", "/TN", r"\krellbot\tick", "/XML"]

# A registered task as Windows exports it, modelled on Task Scheduler's own
# XML: Windows' element order (not the schema's), the principal it adds at
# registration, and a declaration that claims UTF-16. The home holds a
# non-ASCII user name, so a code page and UTF-8 encode it differently.
REGISTERED = r"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>krellbot</Author>
    <URI>\krellbot\tick</URI>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <Repetition>
        <Interval>PT1H</Interval>
        <Duration>P1D</Duration>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>2026-01-01T00:01:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>S-1-5-21-0-0-0-1001</UserId>
      <LogonType>InteractiveToken</LogonType>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>true</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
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
      <Arguments>/d /c set "KRELLBOT_HOME=C:\Users\Jürgen\.krellbot" &amp;&amp; "C:\Users\Jürgen\AppData\Local\Programs\Krellbot\krellbot.exe" tick</Arguments>
      <WorkingDirectory>C:\Users\Jürgen\.krellbot</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""

SETTINGS_ENABLED = "    <Enabled>true</Enabled>\n    <Hidden>"
TRIGGER_ENABLED = "      <Enabled>true</Enabled>\n      <ScheduleByDay>"
CALENDAR_TRIGGER = REGISTERED[REGISTERED.index("    <CalendarTrigger>") : REGISTERED.index("  </Triggers>")]
assert SETTINGS_ENABLED in REGISTERED and TRIGGER_ENABLED in REGISTERED


def _settings(flag: str | None) -> str:
    """The registered task with ``Settings/Enabled`` set to ``flag``, or absent."""
    line = "" if flag is None else f"    <Enabled>{flag}</Enabled>\n"
    return REGISTERED.replace(SETTINGS_ENABLED, f"{line}    <Hidden>")


def _calendar(flag: str | None) -> str:
    """The calendar trigger with its ``Enabled`` set to ``flag``, or absent."""
    line = "" if flag is None else f"      <Enabled>{flag}</Enabled>\n"
    return CALENDAR_TRIGGER.replace(TRIGGER_ENABLED, f"{line}      <ScheduleByDay>")


def _triggers(*triggers: str) -> str:
    """The registered task with exactly these triggers (no ``Triggers`` at all when none)."""
    block = "  <Triggers>\n" + "".join(triggers) + "  </Triggers>\n" if triggers else ""
    start = REGISTERED.index("  <Triggers>")
    end = REGISTERED.index("  </Triggers>\n") + len("  </Triggers>\n")
    return REGISTERED[:start] + block + REGISTERED[end:]


TIME_TRIGGER = """\
    <TimeTrigger>
      <Repetition>
        <Interval>PT1H</Interval>
      </Repetition>
      <StartBoundary>2026-01-01T00:01:00</StartBoundary>
      <Enabled>{flag}</Enabled>
    </TimeTrigger>
"""
LOGON_TRIGGER = """\
    <LogonTrigger>
      <Enabled>true</Enabled>
    </LogonTrigger>
"""


def _pipe(text: str) -> bytes:
    """What the pipe carries from a console on the OEM code page 850: CRLF line ends."""
    return text.replace("\n", "\r\n").encode("cp850")


class _Schtasks:
    """A fake ``subprocess.run`` that answers only the query, and records every call.

    The API path swallows any exception ``is_enabled`` raises, so a call this
    fake refuses is recorded first, for the test to assert on afterwards.
    """

    def __init__(self, *, stdout: bytes = b"", returncode: int = 0, raises: BaseException | None = None) -> None:
        self.stdout = stdout
        self.returncode = returncode
        self.raises = raises
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), dict(kwargs)))
        if list(argv) != QUERY:
            raise AssertionError(f"no process but the query may run: {argv!r}")
        if self.raises is not None:
            raise self.raises
        return subprocess.CompletedProcess(argv, self.returncode, stdout=self.stdout, stderr=b"")

    def assert_only_the_query_ran(self) -> None:
        assert self.calls, "schtasks was never asked"
        for argv, kwargs in self.calls:
            assert argv == QUERY
            assert kwargs.get("timeout") == 30
            assert not kwargs.get("shell")
            # Bytes, not text: the supervisor decodes them itself.
            assert kwargs.get("capture_output") is True
            assert not kwargs.get("text") and not kwargs.get("universal_newlines")
            assert kwargs.get("encoding") is None and kwargs.get("errors") is None


def _is_enabled(monkeypatch, fake: _Schtasks) -> bool:
    monkeypatch.setattr(subprocess, "run", fake)
    enabled = WindowsTaskSupervisor().is_enabled(write_root=Path("unused"))
    fake.assert_only_the_query_ran()
    return enabled


def test_a_registered_and_enabled_task_reads_enabled(monkeypatch):
    assert _is_enabled(monkeypatch, _Schtasks(stdout=_pipe(REGISTERED))) is True


def test_a_registered_but_disabled_task_reads_not_enabled(monkeypatch):
    assert _is_enabled(monkeypatch, _Schtasks(stdout=_pipe(_settings("false")))) is False


@pytest.mark.parametrize(
    ("definition", "expected"),
    [
        pytest.param(_settings(None), True, id="Settings without Enabled: the schema's default, true"),
        pytest.param(_settings("1"), True, id="Settings Enabled 1"),
        pytest.param(_settings("0"), False, id="Settings Enabled 0"),
        pytest.param(_settings(" false "), False, id="Settings Enabled false, padded"),
    ],
)
def test_the_task_setting_reads_as_an_xml_boolean(monkeypatch, definition, expected):
    assert _is_enabled(monkeypatch, _Schtasks(stdout=_pipe(definition))) is expected


@pytest.mark.parametrize(
    ("definition", "expected"),
    [
        pytest.param(_triggers(_calendar("false")), False, id="its only trigger disabled"),
        pytest.param(_triggers(), False, id="no trigger at all"),
        pytest.param(_triggers(LOGON_TRIGGER), False, id="no clock trigger, only a logon trigger"),
        pytest.param(
            _triggers(_calendar("false"), TIME_TRIGGER.format(flag="false")), False, id="every clock trigger disabled"
        ),
        pytest.param(
            _triggers(_calendar("false"), TIME_TRIGGER.format(flag="true")), True, id="one clock trigger of two enabled"
        ),
        pytest.param(_triggers(_calendar(None)), True, id="trigger without Enabled: the schema's default, true"),
    ],
)
def test_the_task_runs_on_the_hour_only_with_an_enabled_clock_trigger(monkeypatch, definition, expected):
    assert _is_enabled(monkeypatch, _Schtasks(stdout=_pipe(definition))) is expected


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(
            {"returncode": 1, "stdout": b"ERROR: The system cannot find the file specified.\r\n"}, id="not registered"
        ),
        pytest.param({"returncode": 1, "stdout": _pipe(REGISTERED)}, id="non-zero exit, whatever it printed"),
        pytest.param({"raises": subprocess.TimeoutExpired(QUERY, 30)}, id="timeout"),
        pytest.param({"raises": FileNotFoundError(2, "No such file or directory", "schtasks")}, id="no schtasks"),
        pytest.param({"raises": PermissionError(13, "Permission denied", "schtasks")}, id="OS error"),
        pytest.param({"stdout": b""}, id="no output"),
        pytest.param({"stdout": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe"}, id="garbage"),
        pytest.param({"stdout": _pipe(REGISTERED)[:-40]}, id="cut short"),
        pytest.param({"stdout": b"<html><body>Task</body></html>"}, id="not a task"),
        pytest.param({"stdout": _pipe(REGISTERED.replace(' xmlns="', ' xmlns:other="'))}, id="no task namespace"),
        pytest.param({"stdout": _pipe(_settings("yes"))}, id="Enabled not a boolean"),
        pytest.param(
            {"stdout": _pipe(REGISTERED.replace(SETTINGS_ENABLED, "    <Enabled>true</Enabled>\n" + SETTINGS_ENABLED))},
            id="Enabled twice",
        ),
        pytest.param(
            {
                "stdout": _pipe(
                    REGISTERED.replace("<Task ", '<!DOCTYPE Task [<!ENTITY on "true">]>\n<Task ', 1).replace(
                        SETTINGS_ENABLED, "    <Enabled>&on;</Enabled>\n    <Hidden>"
                    )
                )
            },
            id="a document type declaration",
        ),
    ],
)
def test_a_state_it_cannot_establish_reads_not_enabled(monkeypatch, answer):
    assert _is_enabled(monkeypatch, _Schtasks(**answer)) is False


@pytest.mark.parametrize(
    "stdout",
    [
        pytest.param(_pipe(REGISTERED), id="UTF-16 declared over code page 850"),
        pytest.param(REGISTERED.replace("\n", "\r\n").encode("cp1252"), id="UTF-16 declared over code page 1252"),
        pytest.param(
            REGISTERED.replace("Jürgen", "ユーザー").replace("\n", "\r\n").encode("cp932"),
            id="UTF-16 declared over code page 932",
        ),
        pytest.param(REGISTERED.replace("\n", "\r\n").encode("utf-16"), id="UTF-16 with a byte-order mark"),
        pytest.param(REGISTERED.replace("\n", "\r\n").encode("utf-16-le"), id="UTF-16 without a byte-order mark"),
        pytest.param(REGISTERED.replace("\n", "\r\n").encode("utf-8-sig"), id="UTF-8 with a byte-order mark"),
    ],
)
def test_the_definition_is_read_whatever_its_declaration_claims(monkeypatch, stdout):
    assert REGISTERED.startswith('<?xml version="1.0" encoding="UTF-16"?>')

    assert _is_enabled(monkeypatch, _Schtasks(stdout=stdout)) is True


@pytest.mark.parametrize("encoding", ["cp850", "cp1252", "utf-16"])
def test_a_disabled_task_reads_not_enabled_whatever_its_encoding(monkeypatch, encoding):
    stdout = _settings("false").replace("\n", "\r\n").encode(encoding)

    assert _is_enabled(monkeypatch, _Schtasks(stdout=stdout)) is False


def _wrapped(*definitions: str) -> str:
    """Task definitions inside one ``Tasks`` root, each after a comment naming it."""
    bodies = "".join(f"<!-- \\krellbot\\tick -->\n{d.split('?>', 1)[1].lstrip()}" for d in definitions)
    return f'<?xml version="1.0" encoding="UTF-16"?>\n<Tasks>\n{bodies}</Tasks>\n'


@pytest.mark.parametrize(
    ("definition", "expected"),
    [
        pytest.param(_wrapped(REGISTERED), True, id="one enabled task"),
        pytest.param(_wrapped(_settings("false")), False, id="one disabled task"),
        pytest.param(_wrapped(REGISTERED, REGISTERED), False, id="two tasks: not the one asked for"),
    ],
)
def test_a_definition_inside_a_tasks_root_reads_only_when_it_is_the_only_one(monkeypatch, definition, expected):
    # ``/XML`` without ``/TN`` wraps every task in a ``Tasks`` root. With
    # ``/TN`` it prints the one task asked for, so the wrapper, if any, holds
    # exactly one definition.
    assert _is_enabled(monkeypatch, _Schtasks(stdout=_pipe(definition))) is expected


@pytest.fixture
def schtasks(monkeypatch):
    def install(stdout: bytes) -> _Schtasks:
        fake = _Schtasks(stdout=stdout)
        monkeypatch.setattr(subprocess, "run", fake)
        return fake

    return install


def test_paper_health_names_no_next_check_for_a_registered_but_disabled_task(home, fresh_keyring, schtasks):
    fake = schtasks(_pipe(_settings("false")))
    workstation = _Workstation(home, WindowsTaskSupervisor())
    # The route writes this platform's units; ``is_enabled`` asks only schtasks.
    installed = workstation.scheduler("install")
    assert (installed["installed"], installed["enabled"]) == (True, False)

    body = workstation.health()

    assert (body["scheduler_installed"], body["scheduler_enabled"]) == (True, False)
    assert body["next_check_at"] is None
    fake.assert_only_the_query_ran()


def test_paper_health_names_the_next_check_for_a_registered_and_enabled_task(home, fresh_keyring, schtasks):
    fake = schtasks(_pipe(REGISTERED))
    workstation = _Workstation(home, WindowsTaskSupervisor())
    installed = workstation.scheduler("install")
    assert (installed["installed"], installed["enabled"]) == (True, True)

    body = workstation.health()

    assert (body["scheduler_installed"], body["scheduler_enabled"]) == (True, True)
    next_check = body["next_check_at"]
    assert isinstance(next_check, int)
    assert NOW < next_check <= NOW + 3600
    local = time.localtime(next_check)
    assert (local.tm_min, local.tm_sec) == (1, 0)
    fake.assert_only_the_query_ran()

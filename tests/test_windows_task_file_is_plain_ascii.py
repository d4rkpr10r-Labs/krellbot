r"""The Windows task files are ASCII under a first line that names no encoding.

On a Windows 11 computer, ``schtasks /Create /XML`` refused the hourly check's
task file at its first line, ``<?xml version="1.0" encoding="UTF-8"?>``::

    ERROR: The task XML is malformed.

    (1,40)::ERROR: unable to switch the encoding

Microsoft's own example for ``schtasks /create /XML`` starts
``<?xml version="1.0" ?>`` and names no encoding:
https://learn.microsoft.com/en-us/windows/win32/taskschd/daily-trigger-example--xml-

So the hourly check's and the missed-check alert's task files start
``<?xml version="1.0"?>`` and hold nothing but ASCII. A character outside
ASCII in the home or the executable is written as an XML character reference,
so the bytes read as the same text in any encoding that agrees with ASCII;
these tests show it for ASCII, UTF-8, cp1252 and cp437. Parsed, each file is
the document it was before, and for ASCII paths the first line is the only
change. A path holding a lone surrogate is still refused: a lone surrogate is
not a character, so UTF-8 cannot write it and XML cannot refer to it. A
surrogate pair is refused while its halves are two code points in the text
the renderer is handed, and written as one character reference once they are
joined, as Python 3.13 on Windows joins them in a ``PureWindowsPath``. Install
and Enable still rewrite a file v0.9.9 wrote for this home, now in this form,
and leave a file in this form as it is.

The renderers are pure, and the repair runs with ``sys.platform`` reading
``win32`` and a fake supervisor, so these tests run on every platform.
"""

from __future__ import annotations

import hashlib
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath, PureWindowsPath
from xml.sax.saxutils import escape

import pytest

from krellbot.service import render, supervise
from krellbot.service.supervise import FakeSupervisor

FIRST_LINE = b'<?xml version="1.0"?>\n'
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}

# Each task file as the renderers wrote it before this change: the same
# document, declared and encoded as UTF-8, with ``{home}`` and ``{exe}``
# XML-escaped. Typed out here, apart from the code under test; the digests
# below tie them to those bytes.
TICK_UTF8 = r"""<?xml version="1.0" encoding="UTF-8"?>
<Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>krellbot</Author>
    <URI>\krellbot\tick</URI>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T00:01:00</StartBoundary>
      <Repetition>
        <Interval>PT1H</Interval>
        <Duration>P1D</Duration>
      </Repetition>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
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
  <Actions>
    <Exec>
      <Command>%SystemRoot%\System32\cmd.exe</Command>
      <Arguments>/d /c set "KRELLBOT_HOME={home}" &amp;&amp; "{exe}" tick</Arguments>
      <WorkingDirectory>{home}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""

HEARTBEAT_UTF8 = r"""<?xml version="1.0" encoding="UTF-8"?>
<Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>krellbot</Author>
    <URI>\krellbot\heartbeat</URI>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T00:00:00</StartBoundary>
      <Repetition>
        <Interval>PT15M</Interval>
        <Duration>P1D</Duration>
      </Repetition>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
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
  <Actions>
    <Exec>
      <Command>%SystemRoot%\System32\cmd.exe</Command>
      <Arguments>/d /c set "KRELLBOT_HOME={home}" &amp;&amp; "{exe}" service heartbeat</Arguments>
      <WorkingDirectory>{home}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""

RENDERERS = [
    pytest.param(render.render_windows, id="tick"),
    pytest.param(render.render_heartbeat_windows, id="heartbeat"),
]
TASKS = [
    pytest.param(render.render_windows, TICK_UTF8, id="tick"),
    pytest.param(render.render_heartbeat_windows, HEARTBEAT_UTF8, id="heartbeat"),
]

POSIX_INPUTS = ("/usr/local/bin/krellbot", PurePosixPath("/home/op/.krellbot"))
LATIN_INPUTS = (
    r"C:\Users\Jürgen & Co\AppData\Local\Krellbot\krellbot.exe",
    PureWindowsPath(r"C:\Users\Jürgen & Co\.krellbot <x>"),
)
ASCII_PATHS = [
    pytest.param(*POSIX_INPUTS, id="POSIX paths"),
    pytest.param(r"C:\Program Files\krellbot\krellbot.exe", PureWindowsPath(r"C:\Users\me\kb home"), id="spaces"),
    pytest.param(r"C:\x&y\k<r>.exe", PureWindowsPath(r"C:\a&b<c>"), id="ampersand and angle brackets"),
]
OTHER_PATHS = [
    pytest.param(*LATIN_INPUTS, id="Latin letters"),
    pytest.param(
        r"C:\Users\ユーザー\AppData\Local\Krellbot\krellbot.exe",
        PureWindowsPath(r"C:\Users\ユーザー\.krellbot"),
        id="Japanese",
    ),
    pytest.param(
        # U+1D4B3 and U+1F600, outside the Basic Multilingual Plane.
        "C:\\Users\\\U0001d4b3\\krellbot.exe",
        PureWindowsPath("C:\\Users\\\U0001f600 x\\.krellbot"),
        id="outside the Basic Multilingual Plane",
    ),
]
ALL_PATHS = ASCII_PATHS + OTHER_PATHS

# Codecs a reader may take bytes with no declared encoding in: ASCII, UTF-8,
# and the ANSI and OEM code pages of a Western European Windows.
CODECS = ("ascii", "utf-8", "cp1252", "cp437")


def _before(template: str, executable: str, home) -> bytes:
    return template.format(home=escape(str(home)), exe=escape(executable)).encode("utf-8")


def _tree(body: bytes) -> list[tuple]:
    """Every element in document order: its tag, attributes, text and tail."""
    return [(el.tag, sorted(el.attrib.items()), el.text, el.tail) for el in ET.fromstring(body).iter()]


def _exec(body: bytes) -> dict[str, str | None]:
    action = ET.fromstring(body).find("t:Actions/t:Exec", NS)
    assert action is not None
    return {name: action.findtext(f"t:{name}", namespaces=NS) for name in ("Command", "Arguments", "WorkingDirectory")}


# sha256 of what ``render_windows`` and ``render_heartbeat_windows`` returned
# before this change, from ``git show 9a0aee3:src/krellbot/service/render.py``
# (this branch's head then). The first is the digest
# ``test_the_tick_unit_bytes_are_unchanged`` pinned then.
@pytest.mark.parametrize(
    ("template", "executable", "home", "digest"),
    [
        pytest.param(
            TICK_UTF8, *POSIX_INPUTS, "05d572bd253fdb4c9c2a3f49c1820215005cdd6af9e8d3a417a5255a08c5bb74", id="tick"
        ),
        pytest.param(
            TICK_UTF8,
            *LATIN_INPUTS,
            "163d2a2eb673056e1212e093e2e7ae6608f4a8f2d1895180c6b94b34dab5d5e1",
            id="tick, Latin letters",
        ),
        pytest.param(
            HEARTBEAT_UTF8,
            *POSIX_INPUTS,
            "c5e6ad82c3c65edb836f1500d2164fa24ddf2fe2c52fa8c785b273278267fdab",
            id="heartbeat",
        ),
        pytest.param(
            HEARTBEAT_UTF8,
            *LATIN_INPUTS,
            "a2768cf4294de7313089e0ddd072b39e16694379aec805c1832f735738d0693e",
            id="heartbeat, Latin letters",
        ),
    ],
)
def test_the_utf8_fixtures_are_the_bytes_the_renderers_wrote_before(template, executable, home, digest):
    assert hashlib.sha256(_before(template, executable, home)).hexdigest() == digest


# ---- the first line and the bytes -------------------------------------------


@pytest.mark.parametrize("render_task", RENDERERS)
@pytest.mark.parametrize(("executable", "home"), ALL_PATHS)
def test_the_first_line_declares_no_encoding(render_task, executable, home):
    body = render_task(executable, home)

    # Exactly this line, then LF: no byte-order mark before it, and no
    # ``encoding`` or ``standalone`` in it.
    assert body.split(b"\n", 1)[0] + b"\n" == FIRST_LINE
    assert b"encoding=" not in body


@pytest.mark.parametrize("render_task", RENDERERS)
@pytest.mark.parametrize(("executable", "home"), ALL_PATHS)
def test_every_byte_is_ascii(render_task, executable, home):
    body = render_task(executable, home)

    assert body.isascii(), [hex(byte) for byte in body if byte >= 0x80]


@pytest.mark.parametrize("render_task", RENDERERS)
@pytest.mark.parametrize(("executable", "home"), ALL_PATHS)
def test_the_bytes_read_as_the_same_text_in_ascii_utf8_and_windows_code_pages(render_task, executable, home):
    body = render_task(executable, home)

    assert {codec: body.decode(codec) for codec in CODECS} == dict.fromkeys(CODECS, body.decode("ascii"))


# ---- the document -----------------------------------------------------------


@pytest.mark.parametrize(("render_task", "template"), TASKS)
@pytest.mark.parametrize(("executable", "home"), ALL_PATHS)
def test_parsed_it_is_the_document_the_renderer_wrote_before(render_task, template, executable, home):
    body = render_task(executable, home)
    before = _before(template, executable, home)

    assert _tree(body) == _tree(before)
    action = _exec(body)
    assert action == _exec(before)
    # Character for character, the paths as they were given.
    assert action["Command"] == r"%SystemRoot%\System32\cmd.exe"
    assert action["Arguments"].startswith(f'/d /c set "KRELLBOT_HOME={home}" && "{executable}" ')
    assert action["WorkingDirectory"] == str(home)


@pytest.mark.parametrize(("render_task", "template"), TASKS)
@pytest.mark.parametrize(("executable", "home"), ASCII_PATHS)
def test_for_ascii_paths_the_first_line_is_the_only_change(render_task, template, executable, home):
    before = _before(template, executable, home)

    assert render_task(executable, home) == FIRST_LINE + before.split(b"\n", 1)[1]


# ---- surrogates, and a character outside the Basic Multilingual Plane -------


def _paths_holding(text: str, where: str) -> tuple[str, PureWindowsPath]:
    """An executable and a home, with ``text`` inside the one ``where`` names."""
    if where == "home":
        return r"C:\Users\me\krellbot.exe", PureWindowsPath(f"C:\\Users\\me{text}\\.krellbot")
    return f"C:\\Users\\me{text}\\krellbot.exe", PureWindowsPath(r"C:\Users\me\.krellbot")


def _handed(executable: str, home, where: str) -> str:
    """The text of the path ``where`` names, as the renderer reads it."""
    return str(home) if where == "home" else executable


def _holds_a_surrogate(text: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


GRINNING_FACE = "\U0001f600"
GRINNING_FACE_REFERENCE = b"&#128512;"
# The same character held as its two UTF-16 halves, U+D83D and U+DE00.
SURROGATE_PAIR = "\ud83d\ude00"


def _assert_written_as_one_reference(body: bytes, executable: str, home, where: str) -> None:
    """U+1F600 in the path ``where`` names is one character reference, and parses back as U+1F600."""
    assert body.isascii(), [hex(byte) for byte in body if byte >= 0x80]
    # Once in ``Arguments`` for either path, and once more in
    # ``WorkingDirectory`` for the home. Never as two references to its
    # UTF-16 halves (U+D83D is 55357, U+DE00 is 56832).
    assert body.count(GRINNING_FACE_REFERENCE) == (2 if where == "home" else 1), body
    assert b"&#55357;" not in body and b"&#56832;" not in body
    action = _exec(body)
    assert GRINNING_FACE in action["Arguments"]
    assert action["Arguments"].startswith(f'/d /c set "KRELLBOT_HOME={home}" && "{executable}" ')
    assert action["WorkingDirectory"] == str(home)
    if where == "home":
        assert GRINNING_FACE in action["WorkingDirectory"]


@pytest.mark.parametrize("render_task", RENDERERS)
@pytest.mark.parametrize("where", ["home", "executable"])
def test_a_path_holding_a_lone_surrogate_is_refused(render_task, where):
    # A lone surrogate, as os.fsdecode gives for a byte it can't decode.
    executable, home = _paths_holding("\udcff", where)

    # A lone surrogate is not a character: UTF-8 cannot write it, and a
    # character reference to it is not XML.
    with pytest.raises(ValueError):
        render_task(executable, home)


@pytest.mark.parametrize("render_task", RENDERERS)
@pytest.mark.parametrize("where", ["home", "executable"])
def test_a_character_outside_the_basic_multilingual_plane_is_written_as_one_reference(render_task, where):
    executable, home = _paths_holding(GRINNING_FACE, where)

    _assert_written_as_one_reference(render_task(executable, home), executable, home, where)


@pytest.mark.parametrize("render_task", RENDERERS)
@pytest.mark.parametrize("where", ["home", "executable"])
def test_a_surrogate_pair_is_refused_while_its_halves_are_apart_and_is_one_reference_once_joined(render_task, where):
    executable, home = _paths_holding(SURROGATE_PAIR, where)
    handed = _handed(executable, home, where)

    # What the renderer is handed decides the outcome, not the platform.
    # ``executable`` is a plain ``str`` and keeps the two halves everywhere.
    # ``str(home)`` keeps them too, except where ``PureWindowsPath`` splits
    # the path with ``nt._path_splitroot_ex`` (Python 3.13 on Windows; 3.10's
    # pathlib splits in Python): that takes the text through UTF-16
    # ``wchar_t`` and back, which joins a pair into the one character U+1F600,
    # as a Windows file name holds it.
    if _holds_a_surrogate(handed):
        assert SURROGATE_PAIR in handed
        with pytest.raises(ValueError):
            render_task(executable, home)
    else:
        assert handed == _handed(*_paths_holding(GRINNING_FACE, where), where)
        _assert_written_as_one_reference(render_task(executable, home), executable, home, where)


# ---- the files v0.9.9 wrote -------------------------------------------------


def _write_owner(krellbot_home: Path, executable: str) -> None:
    """The owner file as ``service.install`` writes it: this home, the hourly check and ``executable``."""
    owner = krellbot_home / "service" / "owners" / "default.owner"
    owner.parent.mkdir(parents=True, exist_ok=True)
    body = (
        "# krellbot supervised execution owner\n"
        f"executable={executable}\nkrellbot_home={krellbot_home}\ninterval=hourly\n"
    )
    owner.write_bytes(body.encode("utf-8"))


def _record_replacements(monkeypatch) -> list[str]:
    """Record the target of every ``os.replace``, which still runs."""
    real_replace = os.replace
    replaced: list[str] = []

    def replace(src, dst, *args, **kwargs):
        replaced.append(str(dst))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    return replaced


@pytest.mark.parametrize("route", ["install", "enable"])
@pytest.mark.parametrize(
    ("folder", "executable"),
    [
        pytest.param("kb home", r"C:\Users\tester\AppData\Local\Programs\Krellbot\krellbot.exe", id="ASCII paths"),
        pytest.param(
            "Jürgen & Co", r"C:\Users\Jürgen & Co\AppData\Local\Programs\Krellbot\krellbot.exe", id="Latin letters"
        ),
    ],
)
def test_a_v0_9_9_file_is_rewritten_in_this_form_and_a_file_in_this_form_is_left_as_it_is(
    home, monkeypatch, route, folder, executable
):
    krellbot_home = home / folder / ".krellbot"
    tasks = home / "user-home" / "Tasks"
    tasks.mkdir(parents=True)
    # v0.9.9's bytes, from the frozen copies the repair recognises, which
    # test_windows_legacy_task_files_repair.py pins to the shipped builds.
    files = {
        tasks / "krellbot-tick.xml": (supervise._legacy_windows_tick_xml, render.render_windows),
        tasks / "krellbot-heartbeat.xml": (supervise._legacy_windows_heartbeat_xml, render.render_heartbeat_windows),
    }
    for path, (shipped, _current) in files.items():
        path.write_bytes(shipped(executable, krellbot_home))
    _write_owner(krellbot_home, executable)
    monkeypatch.setattr(sys, "platform", "win32")
    replaced = _record_replacements(monkeypatch)
    scheduler = supervise.install_scheduler if route == "install" else supervise.enable_scheduler

    def run() -> dict[str, object]:
        return scheduler(krellbot_home, write_root=tasks.parent, supervisor=FakeSupervisor(), executable=executable)

    status = run()

    assert status["installed"] is True and status["last_error"] is None, status
    for path, (_shipped, current) in files.items():
        body = path.read_bytes()
        assert body.startswith(FIRST_LINE), body[:60]
        assert body.isascii()
        assert body == current(executable, krellbot_home)
    assert sorted(dst for dst in replaced if Path(dst).parent == tasks) == sorted(map(str, files))

    # Again: a file in this form is not taken for v0.9.9's, so it stays put.
    replaced.clear()
    before = {path: path.read_bytes() for path in files}

    assert run()["last_error"] is None
    assert {path: path.read_bytes() for path in files} == before
    assert [dst for dst in replaced if Path(dst).parent == tasks] == []

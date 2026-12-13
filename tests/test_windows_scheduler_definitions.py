"""Check Windows scheduler XML without registering or starting any task."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

from krellbot.service.render import render_heartbeat_windows, render_windows

NS = {"": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
EXE = r"C:\Users\Zoë & 家\AppData\Local\Krellbot\krellbot.exe"
HOME = Path(r"C:\Users\Zoë & 家\.krellbot")


@pytest.mark.parametrize(
    ("render", "start", "interval", "catch_up", "args"),
    [
        (render_windows, "00:01:00", "PT1H", "true", "tick"),
        (render_heartbeat_windows, "00:00:00", "PT15M", "false", "service heartbeat"),
    ],
)
def test_windows_calendar_repeats_each_day_as_the_current_user(render, start, interval, catch_up, args):
    task = ElementTree.fromstring(render(EXE, HOME))
    # https://learn.microsoft.com/windows/win32/taskschd/task-scheduler-schema
    assert task.get("version") in (None, "1.3")
    trigger = task.find("Triggers/CalendarTrigger", NS)
    assert trigger is not None
    assert trigger.findtext("ScheduleByDay/DaysInterval", namespaces=NS) == "1"
    assert trigger.findtext("StartBoundary", namespaces=NS) == f"2026-01-01T{start}"
    assert trigger.findtext("Repetition/Interval", namespaces=NS) == interval
    assert trigger.findtext("Repetition/Duration", namespaces=NS) == "P1D"
    assert task.findtext("Settings/StartWhenAvailable", namespaces=NS) == catch_up
    assert task.findtext("Settings/Hidden", namespaces=NS) == "false"
    assert task.find("Principals", NS) is None
    actions = task.find("Actions", NS)
    assert actions is not None and "Context" not in actions.attrib
    assert actions.findtext("Exec/Command", namespaces=NS) == r"%SystemRoot%\System32\cmd.exe"
    assert actions.findtext("Exec/Arguments", namespaces=NS) == f'/d /c set "KRELLBOT_HOME={HOME}" && "{EXE}" {args}'
    assert actions.findtext("Exec/WorkingDirectory", namespaces=NS) == str(HOME)


@pytest.mark.parametrize("render", [render_windows, render_heartbeat_windows])
def test_windows_task_avoids_encoding_switch_and_preserves_paths(render):
    xml = render(EXE, HOME)
    assert xml.splitlines()[0] == b'<?xml version="1.0"?>'
    assert xml.isascii()
    task = ElementTree.fromstring(xml)
    assert task.findtext("Actions/Exec/WorkingDirectory", namespaces=NS) == str(HOME)
    with pytest.raises(UnicodeEncodeError):
        render(EXE + "\ud800", HOME)


@pytest.mark.skipif(sys.platform != "win32", reason="requires the Windows Task Scheduler XML parser")
@pytest.mark.parametrize("render", [render_windows, render_heartbeat_windows])
def test_windows_accepts_task_xml_in_memory(render):
    # NewTask returns a blank ITaskDefinition. Setting XmlText parses it in
    # memory. No task folder, registration, activation or settings writes.
    parse = """
        $ErrorActionPreference = 'Stop'
        $service = New-Object -ComObject Schedule.Service
        $service.Connect()
        $definition = $service.NewTask(0)
        $definition.XmlText = [Console]::In.ReadToEnd()
        if ($definition.Triggers.Count -ne 1 -or $definition.Actions.Count -ne 1) {
            throw 'Expected one trigger and one action'
        }
    """
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", parse],
        input=render(EXE, HOME),
        check=False,
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr

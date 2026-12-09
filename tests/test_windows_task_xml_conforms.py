"""The Windows task XMLs conform to Microsoft's Task Scheduler schema.

``schtasks /Create /XML`` registers the hourly check (``\\krellbot\\tick``)
and the missed-check alert (``\\krellbot\\heartbeat``) from these documents.
The published schema
(https://learn.microsoft.com/en-us/windows/win32/taskschd/task-scheduler-schema)
requires a calendar trigger to name its schedule (``ScheduleByDay`` or one of
the other three), after the ``triggerBaseType`` elements in their order. It
lets ``Actions/@Context`` name only a ``Principal`` the task declares, and it
fixes the optional ``Task/@version`` at ``1.3``.

The fix keeps each task's cadence (the tick every hour at minute 1, the
heartbeat every 15 minutes, both in local time), its settings, its ``cmd.exe``
wrapping and who it runs as. The renderers are pure, so these tests run on
every platform.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import PureWindowsPath

import pytest

from krellbot.service import render

TASK_NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
NS = {"t": TASK_NS}

EXECUTABLE = r"C:\Users\tester\AppData\Local\Programs\Krellbot\krellbot.exe"
HOME = PureWindowsPath(r"C:\Users\tester\.krellbot")

# triggerBaseType's xs:sequence, then calendarTriggerType's optional RandomDelay.
TRIGGER_SEQUENCE = ["Enabled", "StartBoundary", "EndBoundary", "Repetition", "ExecutionTimeLimit", "RandomDelay"]
# calendarTriggerType's required xs:choice, which closes the sequence.
SCHEDULES = {"ScheduleByDay", "ScheduleByWeek", "ScheduleByMonth", "ScheduleByMonthDayOfWeek"}

BOTH_TASKS = [
    pytest.param(render.render_windows, id="tick"),
    pytest.param(render.render_heartbeat_windows, id="heartbeat"),
]


def _local(tag: str) -> str:
    return tag.removeprefix(f"{{{TASK_NS}}}")


def _task(render_task) -> ET.Element:
    task = ET.fromstring(render_task(EXECUTABLE, HOME))
    assert task.tag == f"{{{TASK_NS}}}Task"
    return task


def _trigger(render_task) -> ET.Element:
    triggers = _task(render_task).find("t:Triggers", NS)
    assert triggers is not None
    assert [_local(trigger.tag) for trigger in triggers] == ["CalendarTrigger"]
    return triggers[0]


@pytest.mark.parametrize("render_task", BOTH_TASKS)
def test_the_calendar_trigger_names_one_schedule_after_its_base_elements(render_task):
    children = [_local(child.tag) for child in _trigger(render_task)]

    schedules = [name for name in children if name in SCHEDULES]
    assert len(schedules) == 1, children
    assert children[-1] == schedules[0], "the schedule closes the trigger's sequence"
    base = children[:-1]
    assert set(base) <= set(TRIGGER_SEQUENCE), base
    positions = [TRIGGER_SEQUENCE.index(name) for name in base]
    assert positions == sorted(set(positions)), f"each at most once, in the schema's order: {base}"
    assert "StartBoundary" in base, "a calendar trigger requires its start boundary"


@pytest.mark.parametrize(
    ("render_task", "minute", "interval"),
    [
        pytest.param(render.render_windows, 1, "PT1H", id="tick: every hour at minute 1"),
        pytest.param(render.render_heartbeat_windows, 0, "PT15M", id="heartbeat: :00, :15, :30 and :45"),
    ],
)
def test_each_trigger_fires_all_day_every_day(render_task, minute, interval):
    trigger = _trigger(render_task)

    start = datetime.fromisoformat(trigger.findtext("t:StartBoundary", namespaces=NS))
    assert start.tzinfo is None, "no offset: Task Scheduler reads it in the computer's local time"
    assert (start.minute, start.second) == (minute, 0)
    # A daily schedule whose repetition lasts the whole day: not once a day.
    assert trigger.findtext("t:ScheduleByDay/t:DaysInterval", namespaces=NS) == "1"
    repetition = {_local(child.tag): child.text for child in trigger.find("t:Repetition", NS)}
    assert repetition == {"Interval": interval, "Duration": "P1D"}
    assert trigger.find("t:EndBoundary", NS) is None
    assert trigger.findtext("t:Enabled", default="true", namespaces=NS) == "true"


@pytest.mark.parametrize("render_task", BOTH_TASKS)
def test_actions_name_no_principal_the_task_does_not_declare(render_task):
    task = _task(render_task)

    contexts = [element.get("Context") for element in task.iter() if element.get("Context") is not None]
    principal_ids = [principal.get("id") for principal in task.findall("t:Principals/t:Principal", NS)]
    assert all(context in principal_ids for context in contexts), (contexts, principal_ids)


@pytest.mark.parametrize("render_task", BOTH_TASKS)
def test_the_task_names_no_principal_so_who_it_runs_as_is_left_to_schtasks(render_task):
    assert _task(render_task).find("t:Principals", NS) is None


@pytest.mark.parametrize("render_task", BOTH_TASKS)
def test_the_task_carries_no_version_the_schema_does_not_allow(render_task):
    # taskType declares version="1.3" as a fixed value: absent, or exactly 1.3.
    assert _task(render_task).get("version") in (None, "1.3")


SETTINGS_BOTH_KEEP = {
    "MultipleInstancesPolicy": "IgnoreNew",
    "DisallowStartIfOnBatteries": "false",
    "StopIfGoingOnBatteries": "false",
    "AllowHardTerminate": "true",
    "RunOnlyIfNetworkAvailable": "false",
    "AllowStartOnDemand": "true",
    "Enabled": "true",
    "Hidden": "false",
    "RunOnlyIfIdle": "false",
    "WakeToRun": "false",
    "Priority": "7",
}


@pytest.mark.parametrize(
    ("render_task", "uri", "settings", "arguments"),
    [
        pytest.param(
            render.render_windows,
            "\\krellbot\\tick",
            {**SETTINGS_BOTH_KEEP, "StartWhenAvailable": "true", "ExecutionTimeLimit": "PT10M"},
            f'/d /c set "KRELLBOT_HOME={HOME}" && "{EXECUTABLE}" tick',
            id="tick",
        ),
        pytest.param(
            render.render_heartbeat_windows,
            "\\krellbot\\heartbeat",
            {**SETTINGS_BOTH_KEEP, "StartWhenAvailable": "false", "ExecutionTimeLimit": "PT5M"},
            f'/d /c set "KRELLBOT_HOME={HOME}" && "{EXECUTABLE}" service heartbeat',
            id="heartbeat",
        ),
    ],
)
def test_the_settings_and_the_command_are_unchanged(render_task, uri, settings, arguments):
    task = _task(render_task)

    assert task.findtext("t:RegistrationInfo/t:URI", namespaces=NS) == uri
    assert task.findtext("t:RegistrationInfo/t:Author", namespaces=NS) == "krellbot"
    assert {_local(child.tag): child.text for child in task.find("t:Settings", NS)} == settings
    actions = task.find("t:Actions", NS)
    assert [_local(action.tag) for action in actions] == ["Exec"]
    assert {_local(child.tag): child.text for child in actions[0]} == {
        "Command": r"%SystemRoot%\System32\cmd.exe",
        "Arguments": arguments,
        "WorkingDirectory": str(HOME),
    }

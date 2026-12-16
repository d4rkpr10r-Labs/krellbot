"""Both Linux schedules must use the installed launcher and the chosen data home."""

import shlex
from pathlib import PurePosixPath

import pytest

from krellbot.service.render import render_heartbeat_systemd, render_systemd


@pytest.mark.parametrize(
    ("render", "unit", "args"),
    [
        (render_systemd, "krellbot-tick.service", ["tick"]),
        (render_heartbeat_systemd, "krellbot-heartbeat.service", ["service", "heartbeat"]),
    ],
)
def test_systemd_keeps_each_path_together(render, unit, args):
    launcher = "/home/isolated user/100% local/krellbot"
    home = PurePosixPath("/home/isolated user/paper data %h")
    service = render(launcher, home)[unit].decode()
    fields = dict(line.split("=", 1) for line in service.splitlines() if "=" in line)
    # The tokenizer leaves doubled percent signs for systemd's specifier expansion.
    assert shlex.split(fields["ExecStart"]) == [launcher.replace("%", "%%"), *args]
    assert shlex.split(fields["Environment"]) == [f"KRELLBOT_HOME={home}".replace("%", "%%")]

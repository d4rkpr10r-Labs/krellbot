"""The downgrade check compares normalized release strings without external filters."""

import subprocess

from tests.test_downgrade_never_strands_a_live_position import LINUX_INSTALLER, _bash


def test_normalized_version_comparisons_do_not_launch_filters(tmp_path):
    script = LINUX_INSTALLER.read_text(encoding="utf-8")
    start = script.index("kb_version_split() {")
    end = script.index("\n}\n", script.index("kb_version_older() {")) + 3
    probe = tmp_path / "versions.sh"
    probe.write_text(
        "set -u\n"
        + script[start:end]
        + """
kb_version_older ' V1.0-RC.2 ' '1.0' || exit 1
PATH=''
kb_version_older 'v1.0-rc.2' '1.0' || exit 2
kb_version_older '1.0.0' '1.0'
[[ $? == 1 ]] || exit 3
kb_version_older 'bad' '1.0'
[[ $? == 2 ]] || exit 4
""",
        encoding="utf-8",
    )
    result = subprocess.run([_bash(), str(probe)], check=False, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr

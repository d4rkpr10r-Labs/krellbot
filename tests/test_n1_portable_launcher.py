"""The portable runner must report every stage and retain unsuccessful evidence."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

PACKET = Path(__file__).resolve().parents[1] / "docs/n1/fixed-runner"


def test_portable_launcher_is_covered_by_the_manifest():
    launcher = PACKET / "run-bench.sh"
    data = launcher.read_bytes().replace(b"\r\n", b"\n")
    expected = hashlib.sha256(data).hexdigest()
    assert f"{expected}  run-bench.sh" in (PACKET / "SHA256SUMS").read_text().splitlines()
    assert '"$handoff_dir/run-bench.sh"' in (PACKET / "build-package.sh").read_text()


if sys.platform == "linux":

    def test_linux_package_runs_all_stages_and_retains_failures(tmp_path):
        packet = tmp_path / "portable folder"
        subprocess.run(["bash", str(PACKET / "build-package.sh"), str(packet)], check=True)
        checkout = tmp_path / "checkout"
        tools = checkout / ".venv/bin"
        tools.mkdir(parents=True)
        for path in (
            "bench/candidate.json",
            "bench/fixed_host.py",
            "bench/navigation.py",
            "bench/walk_forward.py",
            "frontend/node_modules/@playwright/test/cli.js",
        ):
            target = checkout / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch()
        # Exercise the launcher without installing, contacting providers or timing a workload.
        git = tools / "git"
        git.write_text(
            "#!/bin/bash\n"
            'case "$1 $2" in\n'
            '  "rev-parse --show-toplevel") pwd -P ;;\n'
            '  "rev-parse --verify"|"rev-parse HEAD") echo candidate ;;\n'
            '  "status --porcelain") echo -n "$DIRTY" ;;\n'
            '  "merge-base --is-ancestor") exit 0 ;;\n'
            "  *) exit 3 ;;\n"
            "esac\n"
        )
        python = tools / "python"
        python.write_text('#!/bin/bash\necho "$@"\nif [[ "$2" == "$FAIL_STAGE" ]]; then exit 9; fi\n')
        git.chmod(0o700)
        python.chmod(0o700)

        def launch(output, **options):
            env = dict(os.environ, PATH=f"{tools}:{os.environ['PATH']}", JOE_NAMED_HOST=os.uname().nodename)
            env.update(options)
            command = ["bash", str(packet / "run-bench.sh"), str(output)]
            return subprocess.run(command, check=False, cwd=checkout, env=env).returncode

        out = tmp_path / "fresh"
        assert launch(out, JOE_NAMED_HOST="other-host.invalid") == 2
        assert launch(out, DIRTY="modified") == 2
        assert launch(checkout / "unsafe") == 2
        assert launch(out, FAIL_STAGE="bench.navigation") == 1
        codes = (out / "status.txt").read_text()
        assert codes.splitlines() == ["fixed_host 0", "navigation 9", "walk_forward 0"]
        assert "--candidate candidate" in (out / "fixed_host.log").read_text()
        assert "walk-forward.json" in (out / "walk_forward.log").read_text()
        assert launch(out) != 0
        assert (out / "status.txt").read_text() == codes
        assert launch(tmp_path / "second population") == 0

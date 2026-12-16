"""Exercise the documented Droplet update using disposable Git worktrees and offline Docker responses."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
OLD = "b" * 64
NEW = "a" * 64
FIXTURE = r"""
set -eu
export mode=$1
export testroot=$PWD
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
git init -q
git config user.name offline
git config user.email offline@example.invalid
git config core.autocrlf false
git add deploy
git commit -qm previous
previous=$(git rev-parse HEAD)
echo '# candidate-only configuration' >>deploy/docker/compose.yaml
git commit -qam candidate
export revision=$(git rev-parse HEAD)
git checkout -q --detach "$previous"
cp deploy/digitalocean/compose.droplet.yaml deploy/docker/compose.override.yaml
mkdir -p deploy/docker/secrets

# Resolve a synthetic release to a local commit. No tags, network, daemon or registry.
git() {
    case "$*" in
        "fetch --tags") return 0 ;;
        "rev-parse --verify refs/tags/v2.0.0^{commit}") echo "$revision" ;;
        *) command git "$@" ;;
    esac
}
flock() { return 0; }
docker() {
    echo "$*" >> "$testroot/calls"
    case "$*" in
        "compose --env-file "*' config --quiet') return 0 ;;
        "compose --env-file "*' pull krellbot scheduler')
            grep -q candidate-only compose.yaml || return 41
            grep -q 'KRELLBOT_RELEASE=v2.0.0' "$3" || return 42
            if [[ $mode == pull ]]; then return 9; fi ;;
        "compose pull tailscale") if [[ $mode == tailscale ]]; then return 8; fi ;;
        "compose up -d --no-build"*) return 0 ;;
        "compose up -d")
            git rev-parse HEAD
            if grep -q candidate-only compose.yaml; then echo candidate; else echo old; fi
            . ./.env
            while read -r line; do
                case "$line" in
                    image:*) echo "$line" | sed -e "s/[$][{]KRELLBOT_RELEASE[^}]*}/$KRELLBOT_RELEASE/g" \
                        -e "s/[$][{]KRELLBOT_SHA256[^}]*}/$KRELLBOT_SHA256/g" ;;
                esac
            done <compose.pinned.yaml ;;
        "compose ps -q "*) echo "$4" ;;
        "image inspect "*) echo expected ;;
        "inspect "*'Running'*)
            if [[ $mode == image && $4 == scheduler ]]; then echo 'true wrong'; else echo 'true expected'; fi ;;
        "inspect "*'Health.Status'*) if [[ $mode == health ]]; then echo unhealthy; else echo healthy; fi ;;
        "inspect "*'StartedAt'*) echo 2026-01-01T00:00:00Z ;;
        "exec scheduler python -c "*) if [[ $mode == heartbeat ]]; then return 6; fi ;;
        *) return 43 ;;
    esac
}
declare -f git docker flock > "$testroot/stubs.sh"
export BASH_ENV="$testroot/stubs.sh"
(cd deploy/docker && docker compose up -d) >before
result=0
bash deploy/digitalocean/update.sh v2.0.0 "sha256:$2" || result=$?
(cd deploy/docker && docker compose up -d) >after
exit "$result"
"""


@pytest.mark.parametrize(
    "mode,code", [("pull", 9), ("tailscale", 8), ("image", 1), ("health", 1), ("heartbeat", 6), ("ok", 0)]
)
def test_update_keeps_boot_checkout_and_both_pins_together(tmp_path, mode, code):
    for folder in ("docker", "digitalocean"):
        shutil.copytree(
            DEPLOY / folder,
            tmp_path / "deploy" / folder,
            ignore=shutil.ignore_patterns(".env", "secrets", ".env.pending.*"),
        )
    for script in (tmp_path / "deploy/digitalocean").glob("*.sh"):
        script.write_text(script.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    (tmp_path / "deploy/docker/.env").write_text(
        f"TS_HOSTNAME=test\nCOMPOSE_FILE=compose.yaml:compose.override.yaml:compose.pinned.yaml\nKRELLBOT_RELEASE=v1.0.0\nKRELLBOT_SHA256={OLD}\n",
        encoding="utf-8",
        newline="\n",
    )
    (tmp_path / "test.sh").write_text(FIXTURE, encoding="utf-8", newline="\n")
    bash = str(Path(os.environ["ProgramFiles"]) / "Git" / "bin" / "bash.exe") if os.name == "nt" else "bash"
    proc = subprocess.run(
        [bash, "test.sh", mode, NEW], cwd=tmp_path, check=False, capture_output=True, text=True, timeout=45
    )
    assert proc.returncode == code, (proc.stdout, proc.stderr)
    before, after, calls = [(tmp_path / name).read_text(encoding="utf-8") for name in ("before", "after", "calls")]
    assert "pull krellbot scheduler" in calls
    assert before.count(f"krellbot:v1.0.0@sha256:{OLD}") == 2
    if code:
        assert after == before
        assert "Verified workstation" not in proc.stdout
        if mode in ("pull", "tailscale"):
            assert "--no-build" not in calls
    else:
        assert "candidate" in after and after.count(f"krellbot:v2.0.0@sha256:{NEW}") == 2
        assert "exec scheduler python" in calls and ".State.Health.Status" in calls
        assert "Verified workstation and scheduler" in proc.stdout


def test_heartbeat_must_be_written_after_container_start_even_within_one_second(tmp_path):
    from deploy.digitalocean.heartbeat import ready, start_ns

    path = tmp_path / "scheduler_heartbeat.json"
    second = 1767225600
    start = start_ns("2026-01-01T00:00:00.900000123Z")
    assert start == second * 10**9 + 900000123
    now = (second + 1) * 10**9
    path.write_text('{"kind":"container","updated_at":1767225600}', encoding="utf-8")
    old = second * 10**9 + 100000000
    os.utime(path, ns=(old, old))
    assert not ready(path, start, now)
    fresh = second * 10**9 + 950000000
    os.utime(path, ns=(fresh, fresh))
    assert ready(path, start, now)
    assert not ready(path, fresh, now)
    path.write_text('{"kind":"container","updated_at":1767225599}', encoding="utf-8")
    os.utime(path, ns=(fresh, fresh))
    assert not ready(path, start, now)

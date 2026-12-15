"""Exercise the Droplet image selection offline with no registry or Git writes."""

import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
DROPLET = DEPLOY / "digitalocean"
DIGEST = "sha256:" + "a" * 64
TAG = "v1.0.0-beta.4"
ORIGINAL = "TS_HOSTNAME=example\nKRELLBOT_IMAGE=krellbot:local\n"
STUBS = """
git() {
    if [[ $3 == HEAD ]]; then echo "$current"; else echo pinned; fi
}
docker() {
    echo "$*" >>calls
    [[ $1 == compose && $2 == --env-file && -s $3 ]] || exit 42
    if [[ $4 == config && $5 == --quiet ]]; then return 0; fi
    [[ $4 == pull && $5 == krellbot && $6 == scheduler ]] || exit 43
    return "$pull"
}
current=$3
pull=$4
source ./pin-image.sh "$1" "$2"
"""


def run_pin(tmp_path, tag=TAG, digest=DIGEST, current="pinned", pull=0):
    (tmp_path / ".env").write_text(ORIGINAL, encoding="utf-8")
    (tmp_path / "compose.override.yaml").touch()
    (tmp_path / "compose.pinned.yaml").touch()
    (tmp_path / "pin-image.sh").write_text(
        (DROPLET / "pin-image.sh").read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
    )
    return subprocess.run(
        ["bash", "-c", STUBS, "pin", tag, digest, current, str(pull)],
        check=False,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_both_services_use_the_same_digest_and_never_build():
    overlay = (DEPLOY / "docker/compose.pinned.yaml").read_text(encoding="utf-8")
    reference = 'image: "ghcr.io/d4rkpr10r-labs/krellbot:${KRELLBOT_RELEASE:?Missing release}@sha256:${KRELLBOT_SHA256:?Missing image digest}"'
    workstation, scheduler = overlay.split("  scheduler:")
    assert "build: !reset null" in workstation
    assert reference in workstation and reference in scheduler
    cloud = (DROPLET / "cloud-init.yaml").read_text(encoding="utf-8")
    assert "[[ ! -e compose.pinned.yaml ]] || fail" in cloud
    assert cloud.index('pin-image.sh "$tag" "$IMAGE_DIGEST"') < cloud.index("systemctl enable --now krellbot.service")


def test_pin_survives_restart_in_droplet_env(tmp_path):
    proc = run_pin(tmp_path)
    assert proc.returncode == 0, proc.stderr
    env = (tmp_path / ".env").read_text(encoding="utf-8").splitlines()
    assert "TS_HOSTNAME=example" in env
    assert "KRELLBOT_IMAGE=krellbot:local" not in env
    assert "COMPOSE_FILE=compose.yaml:compose.override.yaml:compose.pinned.yaml" in env
    assert f"KRELLBOT_RELEASE={TAG}" in env
    assert f"KRELLBOT_SHA256={DIGEST[7:]}" in env
    calls = (tmp_path / "calls").read_text(encoding="utf-8").splitlines()
    assert len(calls) == 2 and calls[0].endswith("config --quiet") and calls[1].endswith("pull krellbot scheduler")


@pytest.mark.parametrize(
    "kwargs",
    [{"tag": "main"}, {"digest": ""}, {"digest": "sha256:bad"}, {"digest": DIGEST + "a"}, {"current": "other"}],
)
def test_rejects_unpinned_or_wrong_revision_before_docker(tmp_path, kwargs):
    assert run_pin(tmp_path, **kwargs).returncode != 0
    assert not (tmp_path / "calls").exists()
    assert (tmp_path / ".env").read_text(encoding="utf-8") == ORIGINAL


def test_pull_failure_preserves_old_configuration(tmp_path):
    assert run_pin(tmp_path, pull=9).returncode == 9
    assert (tmp_path / ".env").read_text(encoding="utf-8") == ORIGINAL
    assert not list(tmp_path.glob(".env.pending.*"))

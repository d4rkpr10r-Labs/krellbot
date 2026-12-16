"""The release upload is narrower than the native verification matrix."""

import json
from pathlib import Path

from scripts.ci_release_notes_from_signing_status import build_notes

ROOT = Path(__file__).resolve().parents[1]


def test_upload_is_limited_to_verified_desktop_zips():
    workflow = (ROOT / ".github/workflows/release-frozen.yml").read_text(encoding="utf-8")
    build, publish = workflow.split("\n  publish:\n")
    assert "archive_name: krellbot-linux-x86_64.zip" in build
    assert publish.split("zips=(", 1)[1].split(")", 1)[0].split() == [
        "release-assets/krellbot-windows-x86_64.zip",
        "release-assets/krellbot-macos-arm64.zip",
    ]
    assert publish.index("--verify-archives") < publish.index("gh release create")
    assert 'gh release upload "${GITHUB_REF_NAME}" "${zips[@]}"' in publish


def test_signed_notes_describe_only_uploaded_platforms(tmp_path):
    for platform in ("macos", "windows", "linux"):
        marker = {"platform": platform, "signed": platform != "linux", "sha": "abc"}
        (tmp_path / f"signing-status-{platform}.json").write_text(json.dumps(marker), encoding="utf-8")
    notes = build_notes(root=tmp_path, sha="abc")
    assert "Linux" not in notes
    assert "macOS" in notes and "Windows" in notes


def test_release_target_preflight_with_stubbed_github(tmp_path):
    import os
    import subprocess
    import textwrap

    workflow = (ROOT / ".github/workflows/release-frozen.yml").read_text(encoding="utf-8")
    upload = textwrap.dedent(workflow.split("- name: Upload zips to the tag release", 1)[1].split("run: |\n", 1)[1])
    assets = tmp_path / "release-assets"
    assets.mkdir()
    for suffix in ("linux-x86_64", "windows-x86_64", "macos-arm64"):
        (assets / f"krellbot-{suffix}.zip").write_bytes(b"fixture")
    stub = r"""
GITHUB_REF_NAME=fixture
GITHUB_REPOSITORY=offline/example
GITHUB_SHA=fixture
scenario=$1
python3() { echo notes; }
gh() {
    echo "$*" >>calls
    case "$1 $2" in
        "release view")
            if [[ $scenario == fresh && ! -e created ]]; then return 1; fi
            echo https://api.github.com/repos/offline/example/releases/123 ;;
        "release create") touch created ;;
        "api --paginate")
            [[ $3 == repos/offline/example/releases/123/assets ]] || return 50
            if [[ $scenario == unavailable ]]; then return 51; fi
            if [[ $scenario != fresh ]]; then echo krellbot-windows-x86_64.zip; fi
            if [[ $scenario == linux ]]; then echo krellbot-Linux-x86_64.zip; fi ;;
        "release upload") echo "$*" >uploaded ;;
        *) exit 52 ;;
    esac
}
"""
    script = tmp_path / "fixture.sh"
    script.write_text(stub + upload, encoding="utf-8", newline="\n")
    bash = str(Path(os.environ["ProgramFiles"]) / "Git" / "bin" / "bash.exe") if os.name == "nt" else "bash"
    for scenario in ("fresh", "clean", "linux", "unavailable"):
        for name in ("created", "calls", "uploaded"):
            (tmp_path / name).unlink(missing_ok=True)
        proc = subprocess.run(
            [bash, script.name, scenario], cwd=tmp_path, capture_output=True, text=True, check=False, timeout=15
        )
        assert (tmp_path / "created").exists() == (scenario == "fresh")
        assert "api --paginate" in (tmp_path / "calls").read_text(encoding="utf-8")
        uploaded = tmp_path / "uploaded"
        if scenario in ("fresh", "clean"):
            assert proc.returncode == 0, proc.stderr
            assert uploaded.read_text(encoding="utf-8").split()[3:5] == [
                "release-assets/krellbot-windows-x86_64.zip",
                "release-assets/krellbot-macos-arm64.zip",
            ]
        else:
            assert proc.returncode != 0
            assert not uploaded.exists()
            if scenario == "linux":
                assert "already contains a Linux ZIP" in proc.stdout

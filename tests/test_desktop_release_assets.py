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

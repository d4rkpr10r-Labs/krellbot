"""Build honest GitHub Release notes from signing-status markers.

Reads ``signing-status-*.json`` artifacts produced by
``release-frozen.yml`` and prints a single notes string to stdout.
Never claims notarized / Authenticode unless both macOS and Windows
markers report ``signed: true``.

``--channel`` is the workflow's ``RELEASE_CHANNEL``. ``prerelease`` (the
default) notes always suit ``--prerelease``. ``ga`` notes a normal release
and refuses one unless the archives are verified and every platform with a
signature route (``VERIFIED_SIGNATURE``: macOS and Windows) is signed. Linux
is checksum-pinned by policy and is not on the release. No other channel has
release notes: ``restricted`` publishes nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    from .ci_verify_frozen_archive import NATIVE_TARGETS, VERIFIED_SIGNATURE, verify_manifest
except ImportError:
    from ci_verify_frozen_archive import NATIVE_TARGETS, VERIFIED_SIGNATURE, verify_manifest

CHANNEL_PRERELEASE = "prerelease"
CHANNEL_GA = "ga"
PUBLISHING_CHANNELS = (CHANNEL_PRERELEASE, CHANNEL_GA)


def verified_markers(root: Path, sha: str) -> list[dict]:
    markers = []
    for target, (_, arch) in NATIVE_TARGETS.items():
        name = f"{target}-{arch}"
        manifest = json.loads((root / f"manifest-{name}.json").read_text(encoding="utf-8"))
        marker = json.loads((root / f"signing-status-{name}.json").read_text(encoding="utf-8"))
        archive = root / f"krellbot-{name}.zip"
        digest = verify_manifest(archive, manifest, target=target, source=sha)
        if (
            marker.get("platform") != target
            or marker.get("arch") != arch
            or marker.get("sha") != sha
            or marker.get("sha256") != digest
            or marker.get("size") != manifest["size"]
            or marker.get("install_smoke") != "passed"
            or (target != "macos" and marker.get("browser_smoke") != "passed")
            or type(marker.get("signing_requested")) is not bool
            or type(marker.get("signed")) is not bool
        ):
            raise ValueError(f"Missing or mismatched native release evidence for {name}")

        expected_signed = marker["signing_requested"] and target in VERIFIED_SIGNATURE
        if marker["signed"] is not expected_signed or (
            expected_signed and marker.get("detail") != VERIFIED_SIGNATURE[target]
        ):
            raise ValueError(f"Required platform signature was not verified for {name}")
        markers.append(marker)
    if len({marker["signing_requested"] for marker in markers}) != 1:
        raise ValueError("Conflicting signing requests in native release evidence")
    return markers


def build_notes(*, root: Path, sha: str, verify_archives: bool = False, channel: str = CHANNEL_PRERELEASE) -> str:
    if channel not in PUBLISHING_CHANNELS:
        raise ValueError(f"Release channel {channel!r} publishes nothing, so it has no release notes")
    if channel == CHANNEL_GA and not verify_archives:
        raise ValueError("A GA release needs verified archives (--verify-archives)")
    signed: dict[str, bool] = dict.fromkeys(VERIFIED_SIGNATURE, False)
    markers = (
        verified_markers(root, sha)
        if verify_archives
        else [json.loads(path.read_text(encoding="utf-8")) for path in sorted(root.rglob("signing-status-*.json"))]
    )
    for data in markers:
        platform = data.get("platform")
        if platform in signed and data.get("signed") is True and data.get("sha") == sha:
            signed[platform] = True
    macos_signed = signed["macos"]
    windows_signed = signed["windows"]

    base = f"Checksum-pinned build from {sha}. Each ZIP's SHA-256 manifest and signing status are attached beside it."
    if channel == CHANNEL_GA:
        unsigned = sorted(platform for platform, is_signed in signed.items() if not is_signed)
        if unsigned:
            raise ValueError(f"A GA release needs every platform signed; not signed: {', '.join(unsigned)}")
        return (
            f"{base} macOS: Developer ID-signed, notarized, stapled Krellbot.app. "
            "Windows: Authenticode-signed. General availability release."
        )
    if macos_signed and windows_signed:
        return (
            f"{base} macOS: Developer ID-signed, notarized, stapled Krellbot.app. "
            "Windows: Authenticode-signed. Still a prerelease — not GA."
        )
    return (
        f"{base} Unsigned checksum-pinned build. Not notarized. "
        "Not Authenticode-signed. SHA-256 is the integrity check."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("release-assets"),
        help="directory containing signing-status-*.json markers",
    )
    parser.add_argument("--sha", required=True, help="git commit SHA for the notes")
    parser.add_argument("--verify-archives", action="store_true")
    parser.add_argument(
        "--channel",
        default=CHANNEL_PRERELEASE,
        help="the workflow's RELEASE_CHANNEL: prerelease (default) or ga; any other channel publishes nothing",
    )
    args = parser.parse_args(argv)
    try:
        notes = build_notes(root=args.root, sha=args.sha, verify_archives=args.verify_archives, channel=args.channel)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"::error::{exc}\n")
    sys.stdout.write(notes)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

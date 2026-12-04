"""Release channel honesty for version and signing state.

Signing is a fact per platform. ``ARTIFACTS_SIGNED_BY_PLATFORM`` holds one
entry for each released platform (Linux, macOS, Windows), so a signed macOS
and Windows release can never make a Linux build claim "signed".

Every entry is False, and stays False until the release workflow can bind
the claim to verification of the exact archive it ships, covering signed
and unsigned builds of the same platform. Do not set an entry by hand after
a signed cut: an archive that is already frozen cannot pick up the edit, and
a later unsigned build from the edited source would claim to be signed.

``ARTIFACTS_SIGNED`` is derived, not a switch: it is the entry for the
platform this process runs on, and it is what ``GET /api/v1/version`` and
the workstation's About report. A platform without an entry, or whose entry
is anything but ``True``, is unsigned.

Public non-prerelease (GA) releases require signed artifacts, so until this
platform's entry says signed, this build is an unsigned prerelease and must
say so. ``release-frozen.yml`` may produce signed macOS/Windows artifacts
when secrets are present; that does not change any entry here.
``PAPER_ONLY_RELEASE`` is unrelated and stays owned by ``release_policy``.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Literal

CHANNEL_PRERELEASE = "prerelease"
CHANNEL_GA = "ga"
ReleaseChannel = Literal["prerelease", "ga"]

PLATFORM_LINUX = "linux"
PLATFORM_MACOS = "macos"
PLATFORM_WINDOWS = "windows"
PLATFORM_OTHER = "other"
RELEASE_PLATFORMS: tuple[str, ...] = (PLATFORM_LINUX, PLATFORM_MACOS, PLATFORM_WINDOWS)

# Not a manual switch. Every entry stays False until the release workflow
# binds the claim to verification of the archive it ships (see the module
# docstring). Linux archives are checksum-pinned with no platform code
# signature. Unsigned builds stay prerelease; GA is only honest on a platform
# whose entry is True.
ARTIFACTS_SIGNED_BY_PLATFORM: Mapping[str, bool] = MappingProxyType(
    {
        PLATFORM_LINUX: False,
        PLATFORM_MACOS: False,
        PLATFORM_WINDOWS: False,
    }
)
RELEASE_CHANNEL: ReleaseChannel = CHANNEL_PRERELEASE


def platform_key(sys_platform: str | None = None) -> str:
    """Name the release platform for ``sys_platform`` (default: this process).

    Only the platforms a release builds for map to themselves. Anything
    else (Cygwin, BSDs, WebAssembly) is ``other``, which has no signing fact.
    """

    value = sys.platform if sys_platform is None else sys_platform
    if value.startswith("linux"):
        return PLATFORM_LINUX
    if value == "darwin":
        return PLATFORM_MACOS
    if value == "win32":
        return PLATFORM_WINDOWS
    return PLATFORM_OTHER


def artifacts_signed_for(platform: str, facts: Mapping[str, bool] | None = None) -> bool:
    """Return True only when ``platform``'s own entry is exactly ``True``.

    Another platform's entry never counts, and a missing or non-boolean
    entry reads as unsigned.
    """

    resolved = ARTIFACTS_SIGNED_BY_PLATFORM if facts is None else facts
    return resolved.get(platform) is True


# Derived, not a switch: the entry for the platform this process runs on.
ARTIFACTS_SIGNED: bool = artifacts_signed_for(platform_key())

SCHEMA_VERSION = "1"


class ReleaseChannelHonestyError(RuntimeError):
    """Channel claim does not match artifact signing state."""


def channel_matches_signing(
    *,
    channel: str,
    artifacts_signed: bool,
) -> bool:
    """Return True when the channel claim is honest for the signing state.

    Unsigned artifacts may only claim prerelease. Signed artifacts may claim
    prerelease or GA.
    """

    if channel not in (CHANNEL_PRERELEASE, CHANNEL_GA):
        return False
    if not artifacts_signed:
        return channel == CHANNEL_PRERELEASE
    return True


def ensure_channel_honesty(
    *,
    channel: str | None = None,
    artifacts_signed: bool | None = None,
) -> None:
    """Fail closed when the configured channel lies about signing."""

    resolved_channel = RELEASE_CHANNEL if channel is None else channel
    resolved_signed = ARTIFACTS_SIGNED if artifacts_signed is None else artifacts_signed
    if not channel_matches_signing(
        channel=resolved_channel,
        artifacts_signed=resolved_signed,
    ):
        raise ReleaseChannelHonestyError(
            f"release channel {resolved_channel!r} is dishonest when artifacts_signed={resolved_signed}"
        )


def version_payload() -> dict[str, object]:
    """Closed JSON body for ``GET /api/v1/version`` and UI about.

    ``artifacts_signed`` is this platform's signing fact (``ARTIFACTS_SIGNED``),
    never another platform's.
    """

    from krellbot import __version__

    ensure_channel_honesty()
    payload = {
        "schema_version": SCHEMA_VERSION,
        "version": __version__,
        "channel": RELEASE_CHANNEL,
        "artifacts_signed": ARTIFACTS_SIGNED,
    }
    if getattr(sys, "frozen", False):
        try:
            identity = json.loads((Path(sys._MEIPASS) / "krellbot-build.json").read_text(encoding="utf-8"))
            commit = identity.get("source_commit")
            if isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit):
                payload["source_commit"] = commit
        except (OSError, ValueError, AttributeError, TypeError):
            pass
    return payload

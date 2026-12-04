"""Signing claims are per platform.

Pins:

1. Each released platform (Linux, macOS, Windows) has its own signing fact,
   and no platform is claimed signed from source: every fact stays False
   until the release workflow binds the claim to verification of the exact
   archive it ships, so a hand edit that sets one fails here.
2. A platform is signed only by its own fact: a signed macOS and Windows
   release never makes a Linux build, or an unknown platform, claim signed.
3. ``ARTIFACTS_SIGNED``, which ``GET /api/v1/version`` and About report, is
   the running platform's fact. In a probe copy of the source with macOS
   and Windows set signed, the Linux endpoint still answers unsigned with
   the same closed body, and a GA claim on Linux is still refused.
4. The bundled ``INSTALL.txt`` states signing per platform, with a section
   for each of Windows, macOS and Linux that matches that platform's fact.
5. ``install-krellbot.sh`` tells a Linux install it is not signed, and on
   macOS it refuses and points at the macOS section of ``INSTALL.txt``.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

import krellbot
from krellbot import release_channel

REPO_ROOT = Path(__file__).resolve().parent.parent
RELEASE_CHANNEL_SOURCE = REPO_ROOT / "src" / "krellbot" / "release_channel.py"
INSTALLERS_DIR = REPO_ROOT / "scripts" / "installers"
INSTALL_TXT = INSTALLERS_DIR / "INSTALL.txt"
LINUX_INSTALLER = INSTALLERS_DIR / "install-krellbot.sh"
TEST_PORT = 8080
IS_LINUX = sys.platform.startswith("linux")

# INSTALL.txt section heading for each release platform.
INSTALL_SECTIONS = {"windows": "Windows", "macos": "macOS", "linux": "Linux"}


def _release_with_signed(*platform_constants: str) -> str:
    """Return a probe copy of release_channel.py with the named platforms' facts set to signed."""

    source = RELEASE_CHANNEL_SOURCE.read_text(encoding="utf-8")
    for constant in platform_constants:
        line = f"        {constant}: False,\n"
        assert source.count(line) == 1, f"cannot find {constant}'s signing fact in release_channel.py"
        source = source.replace(line, f"        {constant}: True,\n")
    return source


def _load_release_module(source: str, *, tmp_path: Path, sys_platform: str, monkeypatch) -> ModuleType:
    """Import ``source`` as a fresh module while ``sys.platform`` reads ``sys_platform``."""

    path = tmp_path / f"release_channel_probe_{sys_platform}.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(f"release_channel_probe_{sys_platform}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", sys_platform)
        spec.loader.exec_module(module)
    return module


def _get(app, path: str) -> tuple[int, bytes]:
    captured: dict[str, object] = {"status": 500, "body": b""}
    sent = {"done": False}

    async def receive():
        if sent["done"]:
            return {"type": "http.disconnect"}
        sent["done"] = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            captured["status"] = int(message["status"])
        elif message["type"] == "http.response.body":
            captured["body"] = bytes(captured["body"]) + message.get("body", b"")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", f"127.0.0.1:{TEST_PORT}".encode("latin-1"))],
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", TEST_PORT),
    }
    asyncio.run(app(scope, receive, send))
    return int(captured["status"]), bytes(captured["body"])


def _install_sections() -> dict[str, str]:
    """Split INSTALL.txt into ``{heading: body}`` on dash-underlined headings."""

    lines = INSTALL_TXT.read_text(encoding="utf-8").splitlines()
    sections: dict[str, str] = {}
    current: str | None = None
    body: list[str] = []
    for index, line in enumerate(lines):
        underline = lines[index + 1] if index + 1 < len(lines) else ""
        if line.strip() and re.fullmatch(r"-{3,}", underline.strip()):
            if current is not None:
                sections[current] = "\n".join(body)
            current, body = line.strip(), []
            continue
        if re.fullmatch(r"-{3,}", line.strip()):
            continue
        body.append(line)
    if current is not None:
        sections[current] = "\n".join(body)
    return sections


def _signing_note(section: str) -> str:
    """The section's ``Signing:`` paragraph, lowercased and joined on one line."""

    match = re.search(r"^Signing:(.*?)(?:\n\s*\n|\Z)", section.strip("\n"), flags=re.DOTALL | re.MULTILINE)
    assert match is not None, f"no 'Signing:' note in section:\n{section}"
    return " ".join(match.group(1).split()).lower()


def _make_payload(dest: Path) -> Path:
    dest.mkdir(parents=True)
    launcher = dest / "krellbot"
    launcher.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    launcher.chmod(0o755)
    (dest / "_internal").mkdir()
    (dest / "_internal" / "runtime.marker").write_text("payload\n", encoding="utf-8")
    helper = dest / "install-krellbot.sh"
    shutil.copyfile(LINUX_INSTALLER, helper)
    helper.chmod(0o755)
    return dest


def _run_installer(payload: Path, home: Path, *, path_prefix: Path | None = None) -> subprocess.CompletedProcess:
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is required to run install-krellbot.sh")
    search_path = os.environ.get("PATH", "/usr/bin:/bin")
    if path_prefix is not None:
        search_path = f"{path_prefix}{os.pathsep}{search_path}"
    env = {
        "PATH": search_path,
        "HOME": str(home),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "LANG": "C.UTF-8",
        "TMPDIR": str(home),
    }
    return subprocess.run(
        [bash, str(payload / "install-krellbot.sh"), str(home / "installed" / "Krellbot")],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(payload),
        env=env,
        timeout=120,
    )


def test_each_release_platform_has_its_own_read_only_fact() -> None:
    facts = dict(release_channel.ARTIFACTS_SIGNED_BY_PLATFORM)
    assert set(facts) == {"linux", "macos", "windows"}
    assert set(release_channel.RELEASE_PLATFORMS) == set(facts)
    with pytest.raises(TypeError):
        release_channel.ARTIFACTS_SIGNED_BY_PLATFORM["linux"] = True  # type: ignore[index]


def test_no_platform_is_claimed_signed_from_source() -> None:
    # A source fact outlives the archive it described: set after a signed cut,
    # it cannot reach that frozen archive, and a later unsigned build from the
    # same source would claim signed. A True claim has to come from verifying
    # the exact archive the release workflow ships, so every entry stays False.
    signed = sorted(name for name, value in release_channel.ARTIFACTS_SIGNED_BY_PLATFORM.items() if value is not False)
    assert signed == [], f"signing is claimed from source for {signed}; it must come from verifying the shipped archive"


@pytest.mark.parametrize(
    ("sys_platform", "expected"),
    [
        ("linux", "linux"),
        ("darwin", "macos"),
        ("win32", "windows"),
        ("cygwin", "other"),
        ("freebsd14", "other"),
        ("emscripten", "other"),
    ],
)
def test_platform_key_names_only_the_released_platforms(sys_platform: str, expected: str) -> None:
    assert release_channel.platform_key(sys_platform) == expected


def test_a_platform_is_signed_only_by_its_own_fact() -> None:
    facts = {"linux": False, "macos": True, "windows": True}
    assert release_channel.artifacts_signed_for("macos", facts) is True
    assert release_channel.artifacts_signed_for("windows", facts) is True
    assert release_channel.artifacts_signed_for("linux", facts) is False
    assert release_channel.artifacts_signed_for("other", facts) is False
    # Only an exact True signs; a truthy stand-in or a missing entry does not.
    assert release_channel.artifacts_signed_for("linux", {"linux": 1}) is False  # type: ignore[dict-item]
    assert release_channel.artifacts_signed_for("linux", {"linux": "true"}) is False  # type: ignore[dict-item]
    assert release_channel.artifacts_signed_for("linux", {}) is False


def test_the_reported_claim_is_the_running_platforms_fact() -> None:
    running = release_channel.platform_key()
    assert release_channel.ARTIFACTS_SIGNED is release_channel.artifacts_signed_for(running)
    assert release_channel.version_payload()["artifacts_signed"] is release_channel.ARTIFACTS_SIGNED


def test_signed_macos_and_windows_release_leaves_linux_about_unsigned(home: Path, tmp_path: Path, monkeypatch) -> None:
    source = _release_with_signed("PLATFORM_MACOS", "PLATFORM_WINDOWS")
    on_linux = _load_release_module(source, tmp_path=tmp_path, sys_platform="linux", monkeypatch=monkeypatch)

    assert on_linux.ARTIFACTS_SIGNED is False
    assert on_linux.version_payload()["artifacts_signed"] is False

    # The About surface reads GET /api/v1/version; serve it from the probe
    # on Linux and keep the closed body shape.
    from krellbot.api.app import create_app

    monkeypatch.setitem(sys.modules, "krellbot.release_channel", on_linux)
    monkeypatch.setattr(krellbot, "release_channel", on_linux)
    app = create_app(home=home, port=TEST_PORT, bootstrap_token="boot-signing")
    status, body = _get(app, "/api/v1/version")
    assert status == 200, body
    decoded = json.loads(body)
    assert set(decoded) == {"schema_version", "version", "channel", "artifacts_signed"}
    assert decoded["artifacts_signed"] is False
    assert decoded["channel"] == "prerelease"

    # A GA claim stays dishonest on Linux even though macOS and Windows are signed.
    monkeypatch.setattr(on_linux, "RELEASE_CHANNEL", "ga")
    with pytest.raises(on_linux.ReleaseChannelHonestyError):
        on_linux.version_payload()


@pytest.mark.parametrize(
    ("sys_platform", "signed"),
    [("darwin", True), ("win32", True), ("linux", False), ("freebsd14", False), ("cygwin", False)],
)
def test_signed_macos_and_windows_release_claims_signed_only_there(
    tmp_path: Path, monkeypatch, sys_platform: str, signed: bool
) -> None:
    source = _release_with_signed("PLATFORM_MACOS", "PLATFORM_WINDOWS")
    module = _load_release_module(source, tmp_path=tmp_path, sys_platform=sys_platform, monkeypatch=monkeypatch)
    assert module.ARTIFACTS_SIGNED is signed
    assert module.version_payload()["artifacts_signed"] is signed


def test_signed_linux_fact_does_not_sign_macos_or_windows(tmp_path: Path, monkeypatch) -> None:
    source = _release_with_signed("PLATFORM_LINUX")
    for sys_platform, signed in (("linux", True), ("darwin", False), ("win32", False)):
        module = _load_release_module(source, tmp_path=tmp_path, sys_platform=sys_platform, monkeypatch=monkeypatch)
        assert module.ARTIFACTS_SIGNED is signed, sys_platform


def test_install_notes_state_signing_for_each_platform() -> None:
    sections = _install_sections()
    for platform, heading in INSTALL_SECTIONS.items():
        assert heading in sections, f"INSTALL.txt has no {heading} section; headings: {sorted(sections)}"
        note = _signing_note(sections[heading])
        if release_channel.artifacts_signed_for(platform):
            assert "not signed" not in note, f"{heading} is signed but INSTALL.txt says otherwise: {note}"
        else:
            assert "not signed" in note, f"{heading} is unsigned but INSTALL.txt does not say so: {note}"
    # macOS has no installer script; its section says how to run the archive.
    macos = sections["macOS"].lower()
    assert "./krellbot" in macos
    assert "gatekeeper" in macos
    assert "install-krellbot.sh" in macos


def test_install_notes_never_let_one_platform_vouch_for_another() -> None:
    sections = _install_sections()
    for heading in INSTALL_SECTIONS.values():
        note = _signing_note(sections[heading])
        others = [other for other in INSTALL_SECTIONS.values() if other != heading]
        for other in others:
            assert other.lower() not in note, f"{heading}'s signing note talks about {other}: {note}"


def test_linux_installer_says_this_linux_build_is_not_signed(tmp_path: Path) -> None:
    if not IS_LINUX:
        pytest.skip("the Linux installer installs only on Linux")
    assert release_channel.artifacts_signed_for("linux") is False
    home = tmp_path / "home"
    home.mkdir()
    payload = _make_payload(tmp_path / "archive" / "krellbot")
    proc = _run_installer(payload, home)
    assert proc.returncode == 0, f"stdout={proc.stdout!r}\nstderr={proc.stderr!r}"
    match = re.search(r"^Signing:(.*?)(?:\n\s*\n|\Z)", proc.stdout, flags=re.DOTALL | re.MULTILINE)
    assert match is not None, proc.stdout
    note = " ".join(match.group(1).split()).lower()
    assert "linux" in note and "not signed" in note
    assert "sha-256" in note
    assert "macos" not in note and "windows" not in note


def test_linux_installer_on_macos_points_at_the_macos_install_notes(tmp_path: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("a fake POSIX uname on PATH needs a POSIX shell host")
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    uname = fake_bin / "uname"
    uname.write_text("#!/bin/sh\nprintf 'Darwin\\n'\n", encoding="utf-8")
    uname.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    payload = _make_payload(tmp_path / "archive" / "krellbot")
    proc = _run_installer(payload, home, path_prefix=fake_bin)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "this installer is for Linux" in proc.stderr
    assert "Installation did not complete" in proc.stderr
    assert "macOS" in proc.stderr
    assert "INSTALL.txt" in proc.stderr
    assert not (home / "installed").exists()

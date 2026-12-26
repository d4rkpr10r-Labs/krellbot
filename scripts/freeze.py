"""Build a PyInstaller one-dir frozen binary for the krellbot release.

This script is invoked by release CI on each of macOS / Windows / Linux.
It produces a one-dir tree (PyInstaller's default for `--onedir`) at
`<repo>/dist/krellbot/` containing the executable plus the bundled
runtime, the built workstation shell, and keyring backends. The companion script
`scripts/release_archive.py` then zips that tree into an immutable
release archive with a manifest.

This script does NOT claim code signing, does NOT upload anything, and
does NOT publish or push. CI is responsible for uploading the archive
and manifest as workflow artifacts.

Why one-dir (not one-file)?

* The built workstation shell (`frontend/dist`) ships as ordinary
  files inside the directory; the API shell resolver finds it under
  `sys._MEIPASS` at runtime.
* keyring backend discovery (`--collect-all keyring`) drops platform
  backends alongside the binary, so the user agent can resolve them.
* Build is faster and reproducible; the directory layout is what
  PyInstaller itself recommends for "real" installers.

Why a dedicated `scripts/frozen_main.py`?

* Avoids any reliance on `krellbot/__main__.py` shenanigans, which would
  couple the frozen build to internal packaging choices.
* Gives the entry point a single, unambiguous symbol
  (`from krellbot.cli import entry`).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

# PyInstaller splits add-data args on the OS path separator. On POSIX
# this is `:`; on Windows it is `;`. Hard-coding the wrong one will
# silently split on the wrong character (Windows sees `:` in URLs, for
# instance) and produce a broken bundle.
_SEP = ";" if sys.platform == "win32" else ":"

# Installer / launch helpers staged verbatim into the one-dir bundle so
# the extracted archive is installable without developer tooling. The
# shell helper must land executable.
_INSTALLER_FILES = (
    "Install-Krellbot.cmd",
    "Install-Krellbot.ps1",
    "install-krellbot.sh",
    "INSTALL.txt",
)

# Package data the runtime reads via importlib.resources. PyInstaller's
# static analysis does not include non-Python package data on its own;
# without these flags the frozen binary 500s on the starter catalogue
# (ModuleNotFoundError: krellbot.packs.examples) and cannot lint packs
# (schema.json) or run rehearsal fixtures (rehearsal_resources).
_RUNTIME_DATA_PACKAGES = (
    "krellbot.packs.examples",
    "krellbot.packs.modes",
    "krellbot.pack",
    "krellbot.ai",
    "krellbot.application.rehearsal_resources",
)

# `krellbot mcp` serves over the MCP SDK. Collect every SDK subpackage, and
# the separate `mcp_types` distribution its types come from, so nothing the
# server reaches is stripped. `mcp.cli` is left out: it needs the `mcp[cli]`
# extra (typer), which Krellbot does not install, and importing it without
# typer calls sys.exit(1), which aborts PyInstaller's submodule scan. That is
# why this is not a plain `--collect-submodules mcp`.
_MCP_SDK_PACKAGES = (
    "mcp.client",
    "mcp.os",
    "mcp.server",
    "mcp.shared",
    "mcp.types",
    "mcp_types",
)


def _build_args(*, entry: Path, dist_root: Path, work_root: Path, spec_root: Path, repo_root: Path) -> list[str]:
    """Assemble the PyInstaller CLI args for our one-dir build."""
    frontend_dist_src = (repo_root / "frontend" / "dist").resolve()
    frontend_dist_dest = Path("frontend") / "dist"

    args: list[str] = [
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        "krellbot",
        # Where PyInstaller writes the bundle.
        "--distpath",
        str(dist_root.resolve()),
        # Build scratch (hashed, regenerable; safe to delete).
        "--workpath",
        str(work_root.resolve()),
        # Spec files: don't litter the repo with .spec outputs.
        "--specpath",
        str(spec_root.resolve()),
        "--add-data",
        f"{frontend_dist_src}{_SEP}{frontend_dist_dest}",
        "--add-data",
        f"{(repo_root / 'uv.lock').resolve()}{_SEP}{Path('krellbot') / 'research'}",
        # keyring backend discovery: copies every backend's Python files
        # and metadata into the bundle so any platform's keyring works.
        "--collect-all",
        "keyring",
        # The runtime imports these explicitly; collect their submodules
        # so PyInstaller's static analysis can't strip them.
        "--collect-submodules",
        "cryptography",
        "--collect-submodules",
        "jsonschema",
        # The MCP SDK that `krellbot mcp` serves over (see _MCP_SDK_PACKAGES).
        *[flag for package in _MCP_SDK_PACKAGES for flag in ("--collect-submodules", package)],
        # Hidden imports that PyInstaller's static analysis misses.
        "--hidden-import",
        "cryptography",
        "--hidden-import",
        "jsonschema",
        # `cli.cmd_mcp` imports the stdio server inside the function.
        "--hidden-import",
        "krellbot.mcp.stdio",
        # Package data consumed through importlib.resources at runtime:
        # the starter catalogue JSONs, the pack schema, and the
        # rehearsal fixtures. These must resolve from the installed
        # bundle, never from a source checkout.
        *[flag for package in _RUNTIME_DATA_PACKAGES for flag in ("--collect-data", package)],
        # The frozen entry point.
        str(entry.resolve()),
    ]
    return args


def _pyinstaller() -> str:
    """Return the path to the pyinstaller executable, or raise."""
    exe = shutil.which("pyinstaller")
    if exe is None:
        # Fall back to `python -m PyInstaller` so the build still works
        # in environments that don't have pyinstaller on PATH (e.g. uv
        # venvs). The dev group pins pyinstaller so this is reliable.
        return sys.executable
    return exe


def _invoke_pyinstaller(args: list[str]) -> int:
    """Invoke pyinstaller with the given args. Returns the exit code."""
    pyi = _pyinstaller()
    if pyi == sys.executable:
        cmd = [sys.executable, "-m", "PyInstaller", *args]
    else:
        cmd = [pyi, *args]
    proc = subprocess.run(cmd, check=False)
    return proc.returncode


def _resolve_paths(repo_root: Path) -> tuple[Path, Path, Path, Path]:
    """Return (entry, dist_root, work_root, spec_root) for the build."""
    entry = repo_root / "scripts" / "frozen_main.py"
    dist_root = repo_root / "dist"
    work_root = repo_root / "build" / "pyinstaller"
    spec_root = repo_root / "build" / "spec"
    return entry, dist_root, work_root, spec_root


def _stage_installers(bundle: Path, *, repo_root: Path) -> Path:
    """Copy the local-install helpers into the one-dir bundle root.

    The extracted archive must be installable as-is: ``Install-Krellbot.cmd``
    (Windows) and ``install-krellbot.sh`` (Linux) sit next to the frozen
    executable, with ``INSTALL.txt`` documenting the no-developer-tools
    flow. Staging happens here, inside ``freeze()``, so the packaging is
    automatic — never a manual post-build hand-patching step.

    Raises SystemExit when the helpers are missing from the repo (a
    freeze that silently ships an un-installable archive is worse than
    a loud failure). The shell helper is copied executable so users can
    run it straight from the extracted archive.
    """
    source_dir = repo_root / "scripts" / "installers"
    missing = [name for name in _INSTALLER_FILES if not (source_dir / name).is_file()]
    if missing:
        raise SystemExit(
            f"installer helpers missing from scripts/installers: {', '.join(missing)} (looked under {source_dir})"
        )
    for name in _INSTALLER_FILES:
        target = bundle / name
        shutil.copyfile(source_dir / name, target)
        if name.endswith(".sh"):
            target.chmod(0o755)
    return bundle


def _clean_source_commit(repo_root: Path) -> str | None:
    """Return the commit only for a clean checkout."""
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo_root, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    if dirty or not re.fullmatch(r"[0-9a-f]{40}", commit):
        return None
    return commit


def _stage_build_identity(bundle: Path, *, repo_root: Path, expected_commit: str | None) -> None:
    """Claim a commit only if the checkout stayed clean throughout the build."""
    if expected_commit is None or _clean_source_commit(repo_root) != expected_commit:
        return
    path = bundle / "_internal" / "krellbot-build.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"source_commit": expected_commit}) + "\n", encoding="utf-8")


def freeze(*, repo_root: Path | None = None) -> Path:
    """Build the frozen one-dir tree at `repo_root / dist / krellbot`.

    Returns the path to the bundle directory (ready for
    `scripts.release_archive.build_archive` to validate and zip).
    Raises SystemExit if the built paper shell is missing, the
    entry script does not exist, pyinstaller fails, or the
    bundle is missing.
    """
    repo_root = repo_root or Path(__file__).resolve().parents[1]
    entry, dist_root, work_root, spec_root = _resolve_paths(repo_root)

    if not entry.is_file():
        raise SystemExit(f"entry script not found: {entry}")

    # Refuse to invoke PyInstaller when the Vite build is missing.
    # CI is expected to run ``npm --prefix frontend run build``
    # before this script; if the operator forgot, the freeze
    # would still succeed and the bundle would ship an empty
    # ``frontend/dist``. The named command in the error message
    # points at the right fix.
    frontend_index = (repo_root / "frontend" / "dist" / "index.html").resolve()
    if not frontend_index.is_file():
        raise SystemExit(
            "frontend paper shell is not built: "
            f"{frontend_index} is missing. Run `npm --prefix frontend run build` "
            "before `uv run python scripts/freeze.py`."
        )

    # The ignored frontend/dist directory may belong to another commit.
    # Rebuild it from this clean checkout before claiming source identity.
    source_commit = _clean_source_commit(repo_root)
    if source_commit is not None:
        try:
            subprocess.run(
                ["npm.cmd" if sys.platform == "win32" else "npm", "run", "build"],
                cwd=repo_root / "frontend",
                check=True,
            )
        except (OSError, subprocess.CalledProcessError) as exc:
            raise SystemExit("frontend rebuild failed; cannot make a source-identified bundle") from exc
        if _clean_source_commit(repo_root) != source_commit:
            raise SystemExit("source checkout changed during frontend build")

    # Clean previous build artifacts so the run is reproducible.
    # We deliberately do NOT touch ``frontend/dist`` — the Vite
    # artefact is the source of truth for the bundle and must
    # survive every freeze run.
    for stale in (dist_root, work_root, spec_root):
        if stale.exists():
            shutil.rmtree(stale)

    args = _build_args(
        entry=entry,
        dist_root=dist_root,
        work_root=work_root,
        spec_root=spec_root,
        repo_root=repo_root,
    )

    rc = _invoke_pyinstaller(args)
    if rc != 0:
        raise SystemExit(f"pyinstaller exited with code {rc}")

    # PyInstaller names the bundle after `--name`. On POSIX it's
    # `dist/krellbot/`; on Windows it's `dist/krellbot/`. Both are
    # directories because we used --onedir.
    bundle = dist_root / "krellbot"
    if not bundle.is_dir():
        raise SystemExit(f"expected bundle directory not found: {bundle}")

    # Stage the local-install helpers beside the executable so the
    # extracted archive is installable without any developer tooling.
    _stage_installers(bundle, repo_root=repo_root)
    _stage_build_identity(bundle, repo_root=repo_root, expected_commit=source_commit)

    return bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a PyInstaller one-dir frozen krellbot binary.")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="path to the krellbot source checkout (default: parent of this script)",
    )
    args = parser.parse_args(argv)

    bundle = freeze(repo_root=args.repo_root)
    print(f"built: {bundle}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

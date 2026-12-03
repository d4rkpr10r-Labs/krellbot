"""Pack discovery under `$KRELLBOT_HOME/packs/`.

The CLI's `arm` and `disarm` operate on a pack path or id. `catalog.discover`
returns every spot DSL pack file under `<home>/packs/` plus `<home>/packs/community/`.
Prediction and legacy packs are listed separately by `pack.discover`.
"""

from __future__ import annotations

import json
from pathlib import Path

from krellbot.pack.formats import pack_format


def discover(home: Path) -> list[Path]:
    """Return absolute paths to every runnable DSL pack file under home/packs/."""
    roots = [home / "packs", home / "packs" / "community"]
    out: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if pack_format(data) != "spot":
                continue
            out.append(path)
    return out


def is_community(path: Path, home: Path) -> bool:
    """True if the pack is installed under packs/community/."""
    try:
        path.resolve().relative_to((home / "packs" / "community").resolve())
        return True
    except ValueError:
        return False


def is_fixture(path: Path) -> bool:
    """True if the pack lives under the in-repo tests/fixtures/ tree."""
    parts = path.resolve().parts
    return "fixtures" in parts and "tests" in parts


def requires_license_for(path: Path, home: Path) -> bool:
    """True only for a pack installed from the paid catalog.

    A pack you wrote does not need a license. Neither does a community pack.
    Paid catalog packs live under ``packs/catalog/``. ``arm_pack`` can still
    override this with an explicit flag.
    """
    if is_community(path, home) or is_fixture(path):
        return False
    try:
        path.resolve().relative_to((home / "packs" / "catalog").resolve())
    except ValueError:
        return False
    return True


def load_pack_dict(path: Path) -> dict:
    """Read and parse a pack JSON file. Raises on bad JSON."""
    return json.loads(path.read_text(encoding="utf-8"))

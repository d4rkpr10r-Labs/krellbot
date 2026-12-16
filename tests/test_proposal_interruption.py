"""A dead writer must not poison the admission scan or erase reviewed drafts."""

import subprocess
import sys

import pytest

from krellbot.application import workstation_drafts as drafts

WATCH = {"action": "save", "provider": "kalshi", "market_id": "ABC", "title": "Local"}

_CRASH = """
import os
import sys
from pathlib import Path
from krellbot.application import workstation_drafts as drafts

home = Path(sys.argv[1])
replace = os.replace

def interrupt(src, dst):
    if Path(dst).parent == home / "workstation-drafts-v1":
        if sys.argv[2] == "after":
            replace(src, dst)
        os._exit(42)
    return replace(src, dst)

os.replace = interrupt
drafts.save(home, "watchlist", dict(action="save", provider="kalshi", market_id="NEW", title="Local"), 1)
"""


@pytest.mark.parametrize("point", ["before", "after"])
def test_process_exit_at_commit_allows_next_distinct_save(tmp_path, point):
    first = drafts.save(tmp_path, "watchlist", WATCH, 1)
    root = tmp_path / "workstation-drafts-v1"
    reviewed = root / (first["draft_id"] + ".json")
    original = reviewed.read_bytes()
    child = subprocess.run([sys.executable, "-c", _CRASH, str(tmp_path), point], check=False, timeout=30)
    assert child.returncode == 42
    assert len(list(root.glob("*.json"))) == (2 if point == "after" else 1)
    result = drafts.save(tmp_path, "watchlist", {**WATCH, "market_id": "NEXT"}, 2)
    assert (root / (result["draft_id"] + ".json")).is_file()
    assert reviewed.read_bytes() == original
    assert all(entry.is_file() for entry in root.iterdir())


def test_unrecognized_directory_still_blocks_admission(tmp_path):
    unknown = tmp_path / "workstation-drafts-v1" / "tmp-unknown"
    unknown.mkdir(parents=True)
    with pytest.raises(ValueError):
        drafts.save(tmp_path, "watchlist", WATCH, 1)
    assert list(unknown.parent.iterdir()) == [unknown]

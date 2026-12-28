"""A release comparison uses the exact Git snapshot and cannot run branch code."""

import pytest

from scripts.n1_release import BASE, GATE, PROTECTED, current_report, inspect_release, report

TIP = "b" * 40
HEAD = "c" * 40


def files(ref, path):
    if path == GATE:
        return b"def check_live_send():\n    return False\n\ndef kill_state():\n    return False\n"
    return b"unchanged"


def rows():
    return [{"number": 897, "headRefOid": HEAD, "state": "OPEN", "headRefName": "n1/R-01-test"}]


def test_compares_main_and_each_open_head_and_tracks_shared_gate_delta():
    def content(ref, path):
        result = files(ref, path)
        if ref == HEAD and path == GATE:
            return result + b"\ndef entry_commit():\n    return False\n"
        return result

    result = report(rows(), TIP, content)
    assert "897" in result and "1 open" in result
    assert HEAD in result and TIP in result and BASE in result
    assert "entry_commit" in result
    assert all(path in result for path in PROTECTED)
    assert "entry_commit" not in report(rows(), TIP, files)


@pytest.mark.parametrize("ref", [TIP, HEAD])
@pytest.mark.parametrize("path", PROTECTED)
def test_changed_protected_bytes_cannot_produce_evidence(ref, path):
    def content(rev, name):
        return files(rev, name) + (b" " if rev == ref and name == path else b"")

    with pytest.raises(ValueError, match=path):
        report(rows(), TIP, content)


@pytest.mark.parametrize(
    "change",
    [
        b"def check_live_send(): return True",
        b"def check_live_send(): return False\ndef check_live_send(): return True",
        b"def replacement(): return False",
        b"check_live_send = lambda: True",
    ],
)
def test_changed_owner_check_or_duplicate_definition_refuses(change):
    with pytest.raises(ValueError):
        inspect_release(files(BASE, GATE), change)


def test_incomplete_data_does_not_certify_anything():
    for missing in (
        [],
        [{**rows()[0], "state": "CLOSED"}],
        [{**rows()[0], "headRefOid": "branch"}],
        [{**rows()[0], "number": True}],
        rows() * 2,
    ):
        with pytest.raises(ValueError):
            report(missing, TIP, files)


def test_lock_helpers_preserve_the_gate_and_private_rebinding_refuses():
    source = files(BASE, GATE)
    extension = b"\nimport threading\n_ENTRY_LOCK = '.entry-freeze.lock'\n_entry_holders = threading.local()\n"
    assert inspect_release(source, source + extension) == []
    with pytest.raises(ValueError, match="module scope"):
        inspect_release(source, source + extension + b"check_live_send = other\n")


def test_reordered_setup_is_not_identical():
    with pytest.raises(ValueError, match="initialization"):
        inspect_release(b"a = 1\nb = a", b"b = a\na = 1")


def test_absolute_import_cannot_turn_into_relative_import():
    with pytest.raises(ValueError, match="initialization"):
        inspect_release(b"from krellbot import release_policy", b"from .krellbot import release_policy")


def test_current_inventory_lists_approved_drift_without_certifying_the_gate():
    def content(sha, path):
        if path.endswith("/release_policy.py"):
            return b"PAPER_ONLY_RELEASE = True"
        return b"branch" if sha == HEAD and path == GATE else b"observed source"

    text = current_report(rows(), TIP, content)
    assert f"[{GATE}]" in text and "runtime behavior" in text
    assert "same bytes as the control" not in text


def test_current_inventory_refuses_a_changed_release_flag_even_with_approved_gate_drift():
    def content(sha, path):
        if path.endswith("/release_policy.py"):
            return b"PAPER_ONLY_RELEASE = False" if sha == HEAD else b"PAPER_ONLY_RELEASE = True"
        return b"observed source"

    with pytest.raises(ValueError, match="release_policy.py"):
        current_report(rows(), TIP, content)

"""Restored evidence uses the same physical record boundaries as the running tick."""

import json

from krellbot.run.reconcile import _tick_records, tick_records_in


def test_unicode_line_separator_in_a_note_is_not_a_journal_boundary(tmp_path):
    journal = tmp_path / "journal"
    journal.mkdir()
    tick = {"kind": "tick", "detail": {"note": "before\u2028after", "exit_qty": "1"}}
    text = json.dumps(tick, ensure_ascii=False) + "\r\n"
    (journal / "saved.jsonl").write_bytes(text.encode())
    assert list(_tick_records(tmp_path, include_gaps=True)) == [tick]
    assert list(tick_records_in(text)) == [tick]

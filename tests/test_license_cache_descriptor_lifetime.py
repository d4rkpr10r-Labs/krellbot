"""Each Operations poll and entry check must release its licence cache descriptor."""

import os
from unittest.mock import Mock

import pytest

from krellbot import license


@pytest.mark.parametrize("fault", [None, "oversize", "invalid_json", "fstat", "read"])
def test_cache_descriptor_closed_on_every_poll(home, monkeypatch, fault):
    path = license.write_cache(home, status="active", period_end=100, grace_until=200)
    if fault == "oversize":
        path.write_bytes(b" " * (license.CACHE_MAX_BYTES + 1))
    elif fault == "invalid_json":
        path.write_bytes(b"{")

    # Trace only this module. A real descriptor can be reused on the very
    # next open, so check the close before each subsequent poll.
    watched = Mock(wraps=os)
    monkeypatch.setattr(license, "os", watched)
    if fault in ("fstat", "read"):
        getattr(watched, fault).side_effect = OSError("fixture I/O failure")
    opened = []

    def track_open(*args, **kwargs):
        fd = os.open(*args, **kwargs)
        opened.append(fd)
        return fd

    watched.open.side_effect = track_open
    for poll in (license.read_cache, license.cache_broken) * 2:
        watched.reset_mock()
        opened.clear()
        result = poll(home)
        assert len(opened) == 1
        watched.close.assert_called_once_with(opened[0])
        if poll is license.cache_broken:
            assert result is (fault is not None)
        else:
            assert license.entries_allowed(result, now=1) is (fault is None)

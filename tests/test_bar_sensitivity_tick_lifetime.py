"""A sensitivity read cannot checkpoint a WAL held by a previous tick."""

import gc

import pytest

from tests.test_bar_fill_sensitivity import URL
from tests.test_paper_vs_replay_attribution import (
    J10_ROWS,
    _build_app,
    _eth_engine_run,
    _get,
    _session,
    _store_dataset,
    _tree,
)


@pytest.mark.usefixtures("fresh_keyring")
def test_collection_during_repeated_sensitivity_reads_preserves_all_home_bytes(home):
    enabled = gc.isenabled()
    gc.disable()
    try:
        _eth_engine_run(home)
        _store_dataset(home, J10_ROWS)
        app = _build_app(home)
        session = _session(app)
        original = _tree(home)
        first = _get(app, URL, session=session)
        assert first[0] == 200 and len(first[1]["variants"]) == 6
        gc.collect()
        assert _tree(home) == original
        assert _get(app, URL, session=session) == first
        gc.collect()
        assert _tree(home) == original
    finally:
        if enabled:
            gc.enable()

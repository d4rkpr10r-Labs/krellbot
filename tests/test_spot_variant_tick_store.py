"""A delayed collection during a stop-model comparison must leave every digest unchanged."""

import gc

import pytest

from tests.test_paper_vs_replay_attribution import (
    J10_ROWS,
    _build_app,
    _eth_engine_run,
    _get,
    _session,
    _store_dataset,
    _tree,
)
from tests.test_spot_stop_variants import URL


@pytest.mark.usefixtures("fresh_keyring")
def test_stop_variant_cannot_checkpoint_a_prior_tick_during_collection(home):
    collecting = gc.isenabled()
    gc.disable()
    try:
        _eth_engine_run(home)
        _store_dataset(home, J10_ROWS)
        app = _build_app(home)
        session = _session(app)
        before = _tree(home)
        for model in ("static_v1", "ratcheted_v1"):
            status, body = _get(app, URL + model, session=session)
            assert status == 200 and body["status"] == "simulated"
            gc.collect()
            assert before == _tree(home)
    finally:
        if collecting:
            gc.enable()

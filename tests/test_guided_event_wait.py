"""The exact two-stage recordings shipped in the UI run offline against the real paper engine."""

import json
from pathlib import Path

import pytest

from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_record_replay import PATH

EXAMPLES = Path(__file__).parents[1] / "frontend/src/features/markets/waitExamples.json"


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_shipped_examples_retain_then_fill_only_on_a_later_provider_book(provider, tmp_path, monkeypatch):
    example = json.loads(EXAMPLES.read_text(encoding="utf-8"))[provider]
    source = example["recording"]
    assert source["provider"] == provider and source["source"] == "Fixture"
    app = _build_app(tmp_path)
    headers = session(app)
    monkeypatch.setattr("urllib.request.build_opener", lambda *a, **k: pytest.fail("provider request during replay"))
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    frames = source["observations"]
    assert frames[0]["book"]["observed_at_ms"] == frames[1]["book"]["observed_at_ms"]
    assert frames[2]["book"]["observed_at_ms"] > frames[0]["captured_at_ms"]
    for count in (2, 3):
        source["observations"] = frames[:count]
        status, _, report = call(app, PATH, headers, "POST", json.dumps(example).encode())
        assert status == 200, report
        assert report["pending_at_end"] is (count == 2)
        assert [e["reason"] for e in report["events"][:2]] == ["awaiting_post_intent_book"] * 2
        if count == 2:
            assert report["account"]["orders"] == [] and report["account"]["cash"] == "100"
        else:
            assert report["events"][-1]["status"] == "filled"
            assert report["events"][-1]["order"]["filled"] == "5"
            assert report["account"]["fees"] != "0"
            assert report["account"]["realized_pnl"] == "0"
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

"""Recorded refusals survive a draft export without opening a free-text channel."""

import json

import pytest

from krellbot.application import experiment_transfer as transfer
from krellbot.application.experiment_verifier import record, verify
from krellbot.research import experiment_manifest as manifest
from tests.test_experiment_verifier import seal
from tests.test_prediction_exact_replay import exact, tape


@pytest.mark.parametrize(
    ("index", "reason"),
    [(0, "no_recorded_book"), (1, "no_recorded_book"), (1, "off_grid_limit"), (1, "no_conservative_price_limit")],
)
def test_verified_refusal_across_two_homes(tmp_path, index, reason):
    pack = exact()["pack"]
    data = tape()
    rows = data["observations"]
    if reason == "no_recorded_book":
        rows[index]["book"] = None
    else:
        ask, inverse = ("0.49", "0.51") if reason == "off_grid_limit" else ("0.02", "0.98")
        for field, price in (("yes_bids", "0.01"), ("no_asks", "0.99"), ("yes_asks", ask), ("no_bids", inverse)):
            rows[0]["book"][field][0]["price"] = price
        rows[1]["market"]["price_grid"]["bands"][0]["step"] = "0.05"
    body = record(tmp_path / "source", pack, data)
    observed = body["sequence"][index]
    assert (observed["status"], observed["reason"]) == ("refused", reason)
    raw = transfer.export(body)
    assert transfer.inspect(raw)["status"] == "draft"
    assert b'"observations"' not in raw and b'"market_id"' not in raw
    restored, source = transfer.attach(raw, pack=pack, data=data)
    assert (restored, source) == (body, data)
    assert verify(tmp_path / "destination", restored, source)["status"] == "verified"


def test_similar_refusal_cannot_carry_private_text_in_either_direction(tmp_path):
    body = record(tmp_path, exact()["pack"], tape())
    draft = json.loads(transfer.export(body))
    for obj in [body, draft["draft"]]:
        obj["sequence"][0]["reason"] = "no_recorded_book_private"
    with pytest.raises(ValueError):
        transfer.export(seal(body))
    draft["draft"]["sequence_sha256"] = manifest.digest(draft["draft"]["sequence"])
    del draft["transfer_sha256"]
    draft["transfer_sha256"] = manifest.digest(draft)
    with pytest.raises(ValueError):
        transfer.inspect(json.dumps(draft).encode())

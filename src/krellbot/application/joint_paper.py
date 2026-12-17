"""One frozen joint decision using the isolated event-paper ledger."""

from __future__ import annotations

import json

from krellbot.application.btc_events import bind
from krellbot.application.cross_market_study import study
from krellbot.pack.joint import check_joint
from krellbot.research.experiment_manifest import MAX_BYTES, digest


def study_case(pack, data):
    """Derive one ordinary BTC case without accepting caller-supplied mappings or clocks."""
    if check_joint(pack) or not isinstance(data, dict) or set(data) != {"spot", "recording"}:
        raise ValueError("Expected a joint v3 paper pack, spot history and an event recording.")
    clocks = {key: pack[key] for key in ("decision_ms", "as_of_ms")}
    try:
        anchor = bind(data["recording"], pack["spot_input"], **clocks)
    except (TypeError, KeyError, AttributeError) as exc:
        raise ValueError("Invalid recording.") from exc
    if anchor["rules_sha256"] != pack["rules_sha256"] or anchor["decision_ms"] >= anchor["close_ms"]:
        raise ValueError("Expected the specified rules for an open event.")
    return {**data, **clocks, "mapping": pack["spot_input"], "pack": pack["event_contract"]}


def replay(home, pack, data):
    item = study_case(pack, data)
    return receipt(pack, item, study(home, [item]))


def receipt(pack, data, report):
    """Project the fresh local decision using the same evidence domains for replay and study."""
    row = report["decisions"][0]
    body = {
        "format": "krellbot.joint-paper.v1",
        "engine": report["engine"],
        "pack_sha256": digest(pack),
        "recording_sha256": digest(data["recording"]),
        "spot_sha256": digest(data["spot"]),
        "contract_sha256": row["contract"]["contract_sha256"],
        "study_sha256": report["study_sha256"],
        "probe": row["probe"],
        "probability_yes": row["probabilities"]["spot"],
        "paper": row["executions"]["spot"],
    }
    return {**body, "receipt_sha256": digest(body)}


def verify(home, pack, data, receipt):
    """Re-run with this home's holdouts. A checksum alone conveys no trust."""
    return digest(receipt) == digest(replay(home, pack, data))


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated field.")
    return result


def _load(path, limit):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Joint paper input exceeds limit.")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)


def from_files(home, pack_path, data_path):
    return replay(home, _load(pack_path, 65536), _load(data_path, MAX_BYTES))

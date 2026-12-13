"""Detached BTC study drafts. Verification reruns only explicit local inputs."""

from __future__ import annotations

import json
from copy import deepcopy
from itertools import pairwise, zip_longest

from krellbot.application import joint_paper
from krellbot.application.cross_market_study import study
from krellbot.application.forecast_assessment import sparse
from krellbot.research import experiment_manifest as manifest

FORMAT = "krellbot.btc-study-transfer.v1"
_MODES = ("market", "spot", "removed")
_SKIPS = [
    "missing_decision_depth",
    "missing_later_depth",
    "missing_midpoint",
    "too_late",
    "past_cutoff",
    "no_available_close",
    "stale_close",
]
_STATUSES = [
    "waiting",
    "holding",
    "refused",
    "no_trade",
    "filled",
    "partial",
    "cancelled",
    "unresolved",
    "pending",
    "settled",
]


def _schema():
    # Carry all numeric economics, while leaving free text, contract terms,
    # identifiers and original data on the originating machine.
    obj = manifest._object
    sha = manifest._hash
    fields = deepcopy(manifest._step["properties"])
    del fields["reason"]
    fields.update(
        reason_sha256=sha,
        status={"enum": _STATUSES},
        intent={"enum": [None, "buy_yes", "buy_no"]},
        stop={"type": "null"},
    )
    fields["fills"]["items"]["properties"].update(side={"enum": ["buy_yes", "buy_no"]}, is_stop={"const": False})
    costs = deepcopy(manifest._event)
    costs["properties"].update(execution={"type": "null"}, fill_model={"const": "prediction-paper-ioc-v1"})
    replay = obj(
        skip={"type": "null"},
        sequence={"type": "array", "minItems": 2, "maxItems": 3, "items": obj(**fields)},
        costs=costs,
        pack_sha256=sha,
        ledger_sha256=sha,
        sequence_sha256=sha,
    )
    skipped = obj(skip={"enum": _SKIPS}, sequence={"const": []})
    decision = obj(
        input_sha256=sha,
        decision_sha256=sha,
        effect={"enum": ["helped", "failed", "too_late", "unknown", "unchanged", "unavailable"]},
        executions=obj(**{mode: {"oneOf": [replay, skipped]} for mode in _MODES}),
    )
    return obj(
        format={"const": FORMAT},
        engine=manifest.SCHEMA["properties"]["engine"],
        decisions={"type": "array", "minItems": 1, "maxItems": 128, "items": decision},
        study_sha256=sha,
        transfer_sha256=sha,
    )


_VALIDATOR = manifest._validator.evolve(schema=_schema())


def _project(row):
    executions = {}
    for mode in _MODES:
        path = row["executions"][mode]
        sequence = []
        for event in path["sequence"]:
            item = dict(event)
            item["reason_sha256"] = manifest.digest(item.pop("reason"))
            sequence.append(item)
        executions[mode] = {**path, "sequence": sequence}
    return {
        "input_sha256": row["input_sha256"],
        "decision_sha256": manifest.digest(row),
        "effect": row["effect"],
        "executions": executions,
    }


def _parse(raw):
    if not isinstance(raw, bytes) or len(raw) > manifest.MAX_BYTES:
        raise ValueError("Choose a bounded JSON document.")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=manifest._unique)
        manifest.canonical(value)
        return value
    except (ValueError, RecursionError, TypeError):
        raise ValueError("Invalid study JSON.") from None


def _read(raw):
    doc = _parse(raw)
    if not _VALIDATOR.is_valid(doc) or doc.pop("transfer_sha256") != manifest.digest(doc):
        raise ValueError("Invalid study draft.")
    inputs = set()
    for row in doc["decisions"]:
        if row["input_sha256"] in inputs:
            raise ValueError("Repeated study case.")
        inputs.add(row["input_sha256"])
        for path in row["executions"].values():
            if any(a["at_ms"] >= b["at_ms"] for a, b in pairwise(path["sequence"])):
                raise ValueError("Unordered study steps.")
    return doc


def _local_report(home, cases, joint):
    report = study(home, cases)
    if joint is not None:
        pack, expected = joint
        if joint_paper.receipt(pack, cases[0], report)["receipt_sha256"] != expected:
            raise ValueError("The joint replay changed.")
    return report


def export(home, cases, *, _joint=None):
    """Build evidence locally. Never serialize a caller-supplied report."""
    report = _local_report(home, cases, _joint)
    doc = {
        "format": FORMAT,
        "engine": report["engine"],
        "study_sha256": report["study_sha256"],
        "decisions": [_project(row) for row in report["decisions"]],
    }
    doc["transfer_sha256"] = manifest.digest(doc)
    raw = manifest.canonical(doc)
    _read(raw)
    return raw


def inspect(raw):
    doc = _read(raw)
    return {
        "status": "draft",
        "count": len(doc["decisions"]),
        "study_sha256": doc["study_sha256"],
        "inputs": [row["input_sha256"] for row in doc["decisions"]],
    }


def _difference(reason, index=None, mode=None, step=None):
    return {"status": "mismatch", "reason": reason, "index": index, "alternative": mode, "step": step}


def _compare(index, before, after):
    for mode in _MODES:
        left, right = (row["executions"][mode] for row in (before, after))
        if left["skip"] != right["skip"]:
            return _difference("skip", index, mode)
        for i, (a, b) in enumerate(zip_longest(left["sequence"], right["sequence"])):
            if a != b:
                reason = "fill" if a and b and a["fills"] != b["fills"] else "step"
                return _difference(reason, index, mode, i)
        for name in ("costs", "pack_sha256", "sequence_sha256", "ledger_sha256"):
            if left.get(name) != right.get(name):
                return _difference(name, index, mode)
    for name in ("effect", "decision_sha256"):
        if before[name] != after[name]:
            return _difference(name, index)
    return None


def _check(doc, cases):
    if doc["engine"] != manifest.engine_identity():
        return _difference("engine")
    if not isinstance(cases, list) or len(cases) != len(doc["decisions"]):
        return _difference("count")
    for index, (item, row) in enumerate(zip(cases, doc["decisions"], strict=True)):
        if manifest.digest(item) != row["input_sha256"]:
            return _difference("input", index)
    return None


def verify(home, raw, cases, *, _joint=None):
    """Check every comparison and the full study, including shared cohort scores."""
    doc = _read(raw)
    if failure := _check(doc, cases):
        return failure
    report = _local_report(home, cases, _joint)
    fills = skips = 0
    for index, (before, row) in enumerate(zip(doc["decisions"], report["decisions"], strict=True)):
        if difference := _compare(index, before, _project(row)):
            return difference
        for path in row["executions"].values():
            skips += int(path["skip"] is not None)
            fills += sum(len(step["fills"]) for step in path["sequence"])
    if doc["study_sha256"] != report["study_sha256"]:
        return _difference("study_sha256")
    return {"status": "verified", "study_sha256": report["study_sha256"], "fills": fills, "skips": skips}


def rerun(home, raw, cases, index, *, _joint=None):
    """One local reproduction cannot verify other cases or their aggregate score."""
    doc = _read(raw)
    if type(index) is not int or not 0 <= index < len(doc["decisions"]):
        raise ValueError("Choose a study decision.")
    if failure := _check(doc, cases):
        return failure
    actual = _project(_local_report(home, [cases[index]], _joint)["decisions"][0])
    before = doc["decisions"][index]
    result = _compare(index, before, actual) or {"status": "decision_reproduced", "index": index}
    return {**result, "draft": before, "actual": actual}


def _summary(report):
    """Project local score evidence without private source labels or market data."""
    common = report["common_scores"]
    n, groups = common["market"]["n"], common["market"]["clusters"]
    # Every resolved case has a prior. A missing midpoint or spot input
    # cannot shrink the denominator for the pairing requirement.
    coverage = sparse(n, n, groups) or sparse(report["scores"]["removed"]["n"], n, groups)
    metrics = () if coverage else ("brier", "difference", "interval")
    return {
        "status": "compared",
        "study_sha256": report["study_sha256"],
        "common": n,
        "clusters": groups,
        "coverage_only": coverage,
        "scores": {
            mode: {
                "available": report["scores"][mode]["n"],
                **{name: common[mode][name] for name in metrics},
            }
            for mode in _MODES
        },
        "decisions": [
            {
                **{name: row[name] for name in ("input_sha256", "effect", "target_yes", "probabilities")},
                "cutoff_ms": row["contract"]["cutoff_ms"],
                "skips": {mode: row["executions"][mode]["skip"] for mode in _MODES},
            }
            for row in report["decisions"]
        ],
    }


def operate(home, action, *, draft=None, cases=None, index=None, joint=None):
    """Byte boundary for explicit workstation actions. Never accept a path or infer verification."""
    if action == "inspect" and cases is None and index is None and joint is None:
        return inspect(draft)
    if joint is None:
        items = _parse(cases)
    else:
        if not isinstance(cases, bytes) or len(cases) > manifest.MAX_BYTES:
            raise ValueError("Choose a bounded input file.")
        # Match the joint upload's strict UTF-8 decoding, including its optional byte-order mark.
        data = _parse(cases.removeprefix(b"\xef\xbb\xbf"))
        items = [joint_paper.study_case(joint[0], data)]
    if action == "compare" and draft is None and index is None:
        return _summary(_local_report(home, items, joint))
    if action == "export" and draft is None and index is None:
        raw = export(home, items, _joint=joint)
        return {**inspect(raw), "document": raw.decode("utf-8")}
    if action == "verify" and index is None:
        return verify(home, draft, items, _joint=joint)
    if action == "rerun":
        return rerun(home, draft, items, index, _joint=joint)
    raise ValueError("Choose one study operation.")

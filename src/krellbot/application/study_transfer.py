"""Share a frozen BTC study without its inputs, and check it again from local inputs (ADR 1306).

Only the Markets study routes (`api/studies.py`) call it, never a run or command. A draft carries what the study
decided and computed, in order, but none of its inputs: no market names, packs, contract terms, recordings, spot
rows or free text, only their digests. It reuses the experiment manifest's byte and field rules. `export`, `verify`
and `rerun` take an optional ``check``, called with the study's report as soon as the study has run and before
anything is compared, written or returned; whatever it raises stops the call. The joint study routes use it to check
a fresh joint receipt (ADR 1309).

Reading a draft never runs a strategy. Verification runs the whole study again on the caller's cases
and compares every field of the draft with the local result. A draft's own digests are never evidence.
A decision the draft says the sending home blocked holds only the closed shape a block writes, so it
carries nothing to compare, and it is named only when no other decision differs. Malformed input
raises ValueError.
"""

from __future__ import annotations

import json
from itertools import pairwise, zip_longest

from krellbot.application.cross_market_study import ALTERNATIVES, MAX_CASES, study
from krellbot.application.experiment_verifier import _GROUPS, ExperimentRefused
from krellbot.application.forecast_scores import SEED
from krellbot.application.forecasts import PROBABILITY
from krellbot.research import experiment_manifest as manifest

FORMAT = "krellbot.btc-study-transfer.v1"
# The experiment manifest's byte limit. A draft of 128 decisions, each step at the schema's longest, stays under it.
MAX_BYTES = manifest.MAX_BYTES
# A replay reads the decision reading, the first later reading and the first final after it.
_STEPS = 3
_EFFECTS = ["blocked", "failed", "helped", "skipped", "too_late", "unchanged", "unknown"]
# What a draft keeps of each decision. Everything else is bound only by `decision_sha256`.
_KEPT = (
    "decision_ms",
    "as_of_ms",
    "input_sha256",
    "probabilities",
    "executions",
    "outcome",
    "target_yes",
    "effect",
    "reason",
)
_AGGREGATES = ("effects", "coverage", "common")
# What a one-case rerun cannot check: it studies one case, and these need every case.
UNCHECKED = ("other_decisions", *_AGGREGATES, "study")

_null = {"type": "null"}
_count = manifest._integer(MAX_CASES)
# A score as the scorer writes it: normalized, and negative for a difference.
_signed = manifest._text(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?")
_mean = manifest._optional(_signed)


def _each(rule):
    """One rule for each alternative."""
    return manifest._object(**{mode: rule for mode in ALTERNATIVES})


def _counts(names, most=MAX_CASES):
    # The count comes first, so a map with too many keys is refused before any key is read.
    return {
        "type": "object",
        "maxProperties": most,
        "propertyNames": names,
        "additionalProperties": manifest._integer(MAX_CASES, 1),
    }


_ran = manifest._object(
    status={"const": "ran"},
    reason=_null,
    probability_yes=manifest._amount,
    pack_sha256=manifest._hash,
    input_sha256=manifest._hash,
    costs=manifest._event,
    sequence={"type": "array", "minItems": 2, "maxItems": _STEPS, "items": manifest._step},
    sequence_sha256=manifest._hash,
    ledger_sha256=manifest._hash,
)
_idle = manifest._object(
    status={"enum": ["skipped", "blocked"]},
    reason=manifest._code,
    probability_yes=_null,
    pack_sha256=_null,
    input_sha256=_null,
    costs=_null,
    sequence={"type": "array", "maxItems": 0},
    sequence_sha256=_null,
    ledger_sha256=_null,
)
# Why a home blocks a decision (`cross_market_study._case`): it withholds the forecast or its event family,
# or a holdout lock covers the spot window the decision reads.
_BLOCKS = ("forecast_withheld", "holdout_overlap")


def _closed(reason):
    """What a home that blocks a decision writes: no forecast and no outcome, each execution blocked for its reason.

    A block is the sending home's claim, which no other home can check, so it may carry nothing else. A
    decision the study evaluates can still have every execution blocked, for missing depth, say.
    """
    blocked = {"properties": {"status": {"const": "blocked"}, "reason": {"const": reason}}}
    return {
        "properties": {
            "reason": {"const": reason},
            "probabilities": _each(_null),
            "executions": _each(blocked),
            "outcome": _null,
            "target_yes": _null,
        }
    }


_decision = {
    **manifest._object(
        decision_ms=manifest._ms,
        as_of_ms=manifest._ms,
        input_sha256=manifest._hash,
        probabilities=_each(manifest._optional(manifest._text(PROBABILITY.pattern))),
        executions=_each({"oneOf": [_ran, _idle]}),
        outcome=manifest._optional(manifest._code),
        target_yes={"enum": [None, "0", "1"]},
        effect={"enum": _EFFECTS},
        reason=manifest._optional(manifest._code),
        decision_sha256=manifest._hash,
    ),
    "if": {"properties": {"effect": {"const": "blocked"}}},
    "then": {"anyOf": [_closed(reason) for reason in _BLOCKS]},
}
_coverage = manifest._object(
    decisions=_count,
    forecasts=_count,
    resolved=_count,
    no_forecast=_counts(manifest._code),
    ran=_count,
    not_run=_counts(manifest._code),
)
_score = manifest._object(
    n=_count,
    brier=_mean,
    paired=_count,
    unmatched=_count,
    paired_brier=_mean,
    midpoint_brier=_mean,
    difference=_mean,
    clusters=_count,
    seed=manifest._integer(SEED, SEED),
    interval=manifest._optional({"type": "array", "minItems": 2, "maxItems": 2, "items": _signed}),
    deciles={"type": "array", "maxItems": 10, "items": manifest._object(n=_count, forecast=_mean, observed=_mean)},
    spreads={"type": "array", "maxItems": 10, "items": manifest._object(n=_count, brier=_mean, midpoint_brier=_mean)},
)
_engine = manifest.SCHEMA["properties"]["engine"]["properties"]
SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    **manifest._object(
        format={"const": FORMAT},
        # The study's engine identity, which leaves out the Python version.
        engine=manifest._object(**{key: rule for key, rule in _engine.items() if key != "python"}),
        decisions={"type": "array", "minItems": 1, "maxItems": MAX_CASES, "items": _decision},
        effects=_counts({"enum": _EFFECTS}, len(_EFFECTS)),
        coverage=_each(_coverage),
        common=manifest._object(n=_count, scores=_each(_score)),
        study_sha256=manifest._hash,
        transfer_sha256=manifest._hash,
    ),
}
# The manifest's own validator class, whose integers are never floats or booleans. `evolve` would pick
# the plain draft 2020-12 class from the schema's "$schema" and accept 1.0 as an integer.
_VALIDATOR = type(manifest._validator)(SCHEMA)


def _most(rule):
    """The most objects and arrays, keys and array items a value valid under ``rule`` can hold, by its limits."""
    branches = rule.get("anyOf") or rule.get("oneOf")
    if branches:
        return tuple(max(column) for column in zip(*(_most(branch) for branch in branches)))
    if rule.get("type") == "object":
        if "properties" in rule:
            parts = [_most(part) for part in rule["properties"].values()]
        else:
            parts = [_most(rule["additionalProperties"])] * rule["maxProperties"]
        return 1 + sum(p[0] for p in parts), len(parts) + sum(p[1] for p in parts), sum(p[2] for p in parts)
    if rule.get("type") == "array":
        most = rule["maxItems"]
        containers, keys, items = _most(rule.get("items", {}))
        return 1 + most * containers, most * keys, most * (1 + items)
    return 0, 0, 0


# No string in a valid draft holds "{", "[", ":" or ",", so those bytes count its structure, before parsing:
# one "{" or "[" per object or array, one ":" per key, and fewer "," than keys and array items together.
_MAX_CONTAINERS, _MAX_KEYS, _MAX_ITEMS = _most(SCHEMA)
_MAX_SEPARATORS = 2 * _MAX_KEYS + _MAX_ITEMS

# The order a mismatch is looked for in. Each step is compared by the experiment verifier's own groups.
_CLOCK = (("clock", ("decision_ms", "as_of_ms")),)
_RUN = (("run", ("status", "reason")), ("replay", ("probability_yes", "pack_sha256", "input_sha256", "costs")))
_LEDGER = (("ledger", ("sequence_sha256", "ledger_sha256")),)
_LABEL = (("outcome", ("outcome", "target_yes")), ("effect", ("effect", "reason")), ("evidence", ("decision_sha256",)))
_TOTALS = (("engine", "engine"), *((key, key) for key in _AGGREGATES), ("study", "study_sha256"))


def _constant(name):
    raise ValueError(f"Non-finite number {name}.")


def _parse(raw):
    """Bounded UTF-8 JSON with unique keys and finite numbers, sized and counted before it is parsed."""
    if (
        not isinstance(raw, bytes)
        or len(raw) > MAX_BYTES
        or raw.count(b"{") + raw.count(b"[") > _MAX_CONTAINERS
        or raw.count(b":") + raw.count(b",") > _MAX_SEPARATORS
    ):
        raise ValueError("Invalid study draft bytes.")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=manifest._unique, parse_constant=_constant)
    except (RecursionError, ValueError):
        raise ValueError("Invalid study draft.") from None


def _read(raw):
    doc = _parse(raw)
    try:
        valid = _VALIDATOR.is_valid(doc)
    except RecursionError:
        valid = False
    if not valid:
        raise ValueError("Invalid study draft.")
    if doc["transfer_sha256"] != manifest.digest({k: v for k, v in doc.items() if k != "transfer_sha256"}):
        raise ValueError("Study draft hash mismatch.")
    rows = doc["decisions"]
    if len({row["input_sha256"] for row in rows}) != len(rows):
        # One case twice is one contract twice, which no study accepts.
        raise ValueError("Repeated study case.")
    for row in rows:
        for run in row["executions"].values():
            if any(a["at_ms"] >= b["at_ms"] for a, b in pairwise(run["sequence"])):
                raise ValueError("Unordered study steps.")
    return doc


def _project(row):
    return {**{key: row[key] for key in _KEPT}, "decision_sha256": manifest.digest(row)}


def _draft(report):
    doc = {
        "format": FORMAT,
        "engine": report["engine"],
        "decisions": [_project(row) for row in report["decisions"]],
        **{key: report[key] for key in _AGGREGATES},
        "study_sha256": report["study_sha256"],
    }
    return {**doc, "transfer_sha256": manifest.digest(doc)}


def export(home, cases, *, check=None):
    """Run the study on ``cases`` in ``home`` and return its draft as canonical bytes.

    Raises ValueError for malformed cases, or `ExperimentRefused` when the home's forecast registry, a
    sealed holdout's family links or the holdout locks cannot be read. A study the reader would refuse is
    never returned.
    """
    report = study(home, cases)
    if check is not None:
        check(report)
    raw = manifest.canonical(_draft(report))
    _read(raw)
    return raw


def _sender_blocked(doc):
    """The decisions the draft says the sending home blocked. They carry no evidence to check."""
    return [index for index, row in enumerate(doc["decisions"]) if row["effect"] == "blocked"]


def inspect(raw):
    """What an untrusted draft claims: digests, a count and the decisions no home can verify. Nothing runs."""
    doc = _read(raw)
    return {
        "status": "draft",
        "count": len(doc["decisions"]),
        "study_sha256": doc["study_sha256"],
        "inputs": [row["input_sha256"] for row in doc["decisions"]],
        "blocked": _sender_blocked(doc),
    }


def _result(status, group=None, index=None, alternative=None, step=None, expected=None, actual=None, **extra):
    return {
        "status": status,
        "group": group,
        "index": index,
        "alternative": alternative,
        "step": step,
        "expected": expected,
        "actual": actual,
        **extra,
    }


def _first(groups, before, after):
    for group, keys in groups:
        expected, actual = ({key: row[key] for key in keys} for row in (before, after))
        if expected != actual:
            return group, expected, actual
    return None


def _compare(index, draft, local):
    """The first field of one decision that differs, in order, or None."""
    if found := _first(_CLOCK, draft, local):
        return _result("mismatch", found[0], index, None, None, *found[1:])
    for mode in ALTERNATIVES:
        if draft["probabilities"][mode] != local["probabilities"][mode]:
            return _result(
                "mismatch", "forecast", index, mode, None, draft["probabilities"][mode], local["probabilities"][mode]
            )
        before, after = draft["executions"][mode], local["executions"][mode]
        if found := _first(_RUN, before, after):
            return _result("mismatch", found[0], index, mode, None, *found[1:])
        for step, (expected, actual) in enumerate(zip_longest(before["sequence"], after["sequence"])):
            if expected is None or actual is None:
                return _result("mismatch", "count", index, mode, step, expected, actual)
            for group, keys in _GROUPS.items():
                if any(expected[key] != actual[key] for key in keys):
                    return _result("mismatch", group, index, mode, step, expected, actual)
        if found := _first(_LEDGER, before, after):
            return _result("mismatch", found[0], index, mode, None, *found[1:])
    if found := _first(_LABEL, draft, local):
        return _result("mismatch", found[0], index, None, None, *found[1:])
    return None


def _digest(item):
    try:
        return manifest.digest(item)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("Malformed BTC study inputs.") from None


def _check_inputs(doc, cases):
    """The engine, then the number of cases, then each case's digest. Nothing has run yet."""
    if not isinstance(cases, list):
        raise ValueError("Supply the study's cases as a list, in order.")  # noqa: TRY004 - malformed input is a ValueError
    # The study's own identity: the experiment engine without the Python version.
    engine = {key: value for key, value in manifest.engine_identity().items() if key != "python"}
    if doc["engine"] != engine:
        return _result("mismatch", "engine", expected=doc["engine"], actual=engine)
    if len(cases) != len(doc["decisions"]):
        return _result("mismatch", "cases", expected=len(doc["decisions"]), actual=len(cases))
    for index, (item, row) in enumerate(zip(cases, doc["decisions"], strict=True)):
        digest = _digest(item)
        if digest != row["input_sha256"]:
            return _result("mismatch", "input", index, expected=row["input_sha256"], actual=digest)
    return None


def _run(home, cases, check):
    """The local study, or the refusal it gave. A refusal names no path and carries no result."""
    try:
        report = study(home, cases)
    except ExperimentRefused as exc:
        return None, _result("refused", reason=exc.code, message=exc.message)
    if check is not None:
        check(report)
    return report, None


def _blocked(index, row):
    """The receiving home's own block. It carries no forecast, replay or outcome."""
    return _result("blocked", index=index, reason=row["reason"])


def _unverifiable(doc, index):
    """A decision the sending home blocked, with the reason the draft claims. No home can check it."""
    return _result("unverifiable", index=index, reason=doc["decisions"][index]["reason"])


def verify(home, raw, cases, *, check=None):
    """Run the whole study on ``cases`` and compare every field of the draft with the result, in order.

    Returns, after the engine and every input are checked:

    - ``refused`` when the home's registry, a sealed holdout's family links or its locks cannot be read;
    - ``blocked`` naming the first decision the receiving home blocks (a withheld forecast or event
      family, or a holdout lock) among those the draft does not mark blocked, before any decision is
      compared;
    - ``mismatch`` naming the first group that differs, with its case, alternative and step where it has
      them, among the decisions the draft does not mark blocked, in order;
    - ``unverifiable`` naming the first decision the draft says the sending home blocked, only when none of
      the others differs. The effects, coverage, common scores and study digest count the blocked
      decisions, so they are not compared then;
    - ``verified`` when every field matches.

    A decision the draft marks blocked carries no evidence, so the receiving home blocking it as well stops
    no comparison and is not reported. Raises ValueError for a malformed draft or malformed cases.
    """
    doc = _read(raw)
    if failure := _check_inputs(doc, cases):
        return failure
    report, refusal = _run(home, cases, check)
    if refusal:
        return refusal
    local = _draft(report)
    rows, claimed = local["decisions"], _sender_blocked(doc)
    for index, row in enumerate(rows):
        if row["effect"] == "blocked" and index not in claimed:
            return _blocked(index, row)
    for index, (draft, row) in enumerate(zip(doc["decisions"], rows, strict=True)):
        if index not in claimed and (difference := _compare(index, draft, row)):
            return difference
    if claimed:
        return _unverifiable(doc, claimed[0])
    for group, key in _TOTALS:
        if doc[key] != local[key]:
            return _result("mismatch", group, expected=doc[key], actual=local[key])
    if doc != local:
        # Every field is compared above. This keeps a field added later from verifying unchecked.
        return _result("mismatch", "document")
    runs = [run for row in rows for run in row["executions"].values()]
    return _result(
        "verified",
        decisions=len(rows),
        fills=sum(len(step["fills"]) for run in runs for step in run["sequence"]),
        not_run=sum(run["status"] != "ran" for run in runs),
        study_sha256=local["study_sha256"],
    )


def rerun(home, raw, cases, index, *, check=None):
    """Run the study on the one case at ``index`` and compare its decision with the draft's.

    The inputs are checked as `verify` checks them. A decision depends only on its own case and the home,
    so it is the decision the whole study gives here. The other decisions, the effects, the coverage, the
    common scores and the study digest need every case and are never checked: ``unchecked`` names them.
    Returns ``decision_reproduced`` or ``mismatch`` with both decisions side by side, or ``unverifiable``,
    ``blocked`` or ``refused`` with neither. A decision the draft marks blocked is ``unverifiable`` before
    anything runs. Raises ValueError for a malformed draft, malformed cases or an unknown index.
    """
    doc = _read(raw)
    if type(index) is not int or not 0 <= index < len(doc["decisions"]):
        raise ValueError("Choose a decision in the draft.")
    if failure := _check_inputs(doc, cases):
        return failure
    if index in _sender_blocked(doc):
        return _unverifiable(doc, index)
    report, refusal = _run(home, [cases[index]], check)
    if refusal:
        return refusal
    local = _project(report["decisions"][0])
    if local["effect"] == "blocked":
        return _blocked(index, local)
    draft = doc["decisions"][index]
    found = _compare(index, draft, local) or _result("decision_reproduced", index=index)
    return {**found, "draft": draft, "local": local, "unchecked": list(UNCHECKED)}

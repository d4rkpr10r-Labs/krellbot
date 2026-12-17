"""Binary accuracy and family uncertainty. No positions or simulated returns are inputs."""

from __future__ import annotations

import json
import math
import random
from collections import defaultdict
from contextlib import closing
from decimal import Decimal, localcontext

from krellbot.application.forecast_split import _identity, _read, past_inputs
from krellbot.application.observation_store import ObservationStore
from krellbot.domain.event_contract import PRODUCTION, EventContractId, trading_eligibility
from krellbot.domain.replay_arithmetic import replay_context
from krellbot.execution.family_risk import UNITS
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.replay import _check_tokens, _digest, _frame
from krellbot.storage.read_only import read_sqlite_snapshot


def _text(value):
    return format(value.normalize(), "f") if value is not None else None


def baseline(store, row):
    """The last recorded observation before the decision, with no fallback through a gap."""
    with localcontext(replay_context()) as context:
        context.prec = 48
        return _baseline(store, row)


def _baseline(store, row):
    provider, market, _ = _identity(row)
    through = min(row["as_of_ms"], row["declared_ms"] - 1, row["close_ms"] - 1)
    with closing(store._connect(read_only=True)) as db:
        found = db.execute(
            """SELECT observed_ms,sample,gap FROM observation_v1 WHERE provider=? AND market_id=? AND observed_ms<=?
               ORDER BY observed_ms DESC LIMIT 1""",
            (provider, market, through),
        ).fetchone()
    if not found or not found[1] or found[2] is not None:
        return None
    try:
        data = json.loads(found[1])
        if (data["provider"], data["market_id"]) != (provider, market):
            return None
        (raw,) = data["observations"]
        if found[0] != raw["captured_at_ms"]:
            return None
        return frame_baseline(row, raw)
    except (ValueError, KeyError, ArithmeticError, TypeError, RecursionError, AttributeError):
        return None


def eligible_observation(frame):
    """The recording parser already requires market and book times at or before capture."""
    market = frame.market
    return (
        market.payoff.currency == UNITS[market.id.provider]
        and trading_eligibility(market, now_ms=frame.at_ms).eligible
        and market.observed_at_ms >= market.open_ts_ms
        and (frame.book is None or frame.book["observed_at_ms"] >= market.open_ts_ms)
    )


def frame_baseline(row, raw):
    """Apply the frozen scoring rules directly to a selected observation."""
    with localcontext(replay_context()) as context:
        context.prec = 48
        return _frame_baseline(row, raw)


def _frame_baseline(row, raw):
    provider, market, _ = _identity(row)
    try:
        if not list(past_inputs(row, [raw])):
            return None
        if provider == "polymarket":
            _check_tokens([raw], market)
        frame = _frame(raw, EventContractId(provider, PRODUCTION, market))
        if frame.market.event_ticker != row.get("event_ticker") or frame.market.payoff.notional != 1:
            return None
        if row["declared_ms"] - min(frame.market.observed_at_ms, frame.book["observed_at_ms"]) > MAX_AGE_MS:
            return None
        if not eligible_observation(frame) or row["declared_ms"] >= frame.market.close_ts_ms:
            return None
        bid = max(Decimal(r["price"]) for r in frame.book["yes_bids"])
        ask = min(Decimal(r["price"]) for r in frame.book["yes_asks"])
        if bid >= ask or not all(frame.market.price_grid.check(p).ok for p in (bid, ask)):
            return None
        return {
            "spread": _text(ask - bid),
            "midpoint": _text((ask + bid) / 2),
            "captured_at_ms": frame.at_ms,
            "frame_sha256": _digest(raw),
        }
    except (ValueError, KeyError, ArithmeticError, TypeError, RecursionError, AttributeError):
        return None


def bind_benchmarks(home, split):
    archive = ObservationStore(home, read_only=True) if ObservationStore.exists(home) else None
    for key in ("train", "test"):
        for row in split[key]:
            row["baseline"] = baseline(archive, row) if archive else None


def _mean(values):
    return sum(values, Decimal(0)) / len(values) if values else None


def _interval(groups, seed):
    if len(groups) < 2:
        return None
    pairs = [(sum(groups[k]), len(groups[k])) for k in sorted(groups)]
    rng = random.Random(seed)
    means = []
    for _ in range(1000):
        draws = rng.choices(pairs, k=len(pairs))
        means.append(sum(x for x, _ in draws) / sum(n for _, n in draws))
    means.sort()
    return [_text(means[math.ceil(len(means) * p) - 1]) for p in (0.025, 0.975)]


def _probability(raw):
    if not isinstance(raw, str) or len(raw) > 32:
        raise ValueError("A decimal probability is required.")
    p = Decimal(raw)
    if not p.is_finite() or not 0 <= p <= 1:
        raise ValueError("Probability outside the unit interval.")
    return p


def score(rows, *, seed=4703):
    with localcontext(replay_context()) as context:
        context.prec = 48
        return _score(rows, seed)


def _score(rows, seed):
    seen = set()
    deciles = [[] for _ in range(10)]
    spreads = [[] for _ in range(3)]
    groups = defaultdict(list)
    losses, paired, reference = [], [], []
    for row in sorted(rows, key=_identity):
        key = _identity(row)
        if key in seen:
            raise ValueError("Duplicate forecast.")
        seen.add(key)
        if row["outcome"] != "settled" or row["target_yes"] not in ("0", "1") or row["probability_yes"] is None:
            continue
        p, y = _probability(row["probability_yes"]), Decimal(row["target_yes"])
        error = (p - y) ** 2
        losses.append(error)
        deciles[min(9, int(p * 10))].append((p, y))
        if not row.get("baseline") or not row.get("group"):
            continue
        midpoint = _probability(row["baseline"]["midpoint"])
        spread = _probability(row["baseline"]["spread"])
        loss = (midpoint - y) ** 2
        paired.append(error)
        reference.append(loss)
        groups[row["group"]].append(loss - error)
        bucket = 0 if spread <= Decimal("0.02") else 1 if spread <= Decimal("0.05") else 2
        spreads[bucket].append((error, loss))
    return {
        "n": len(losses),
        "excluded": len(seen) - len(losses),
        "brier": _text(_mean(losses)),
        "paired": len(paired),
        "unmatched": len(losses) - len(paired),
        "paired_brier": _text(_mean(paired)),
        "midpoint_brier": _text(_mean(reference)),
        "difference": _text(_mean(reference) - _mean(paired)) if paired else None,
        "clusters": len(groups),
        "seed": seed,
        "interval": _interval(groups, seed),
        "deciles": [
            {"n": len(b), "forecast": _text(_mean([p for p, _ in b])), "observed": _text(_mean([y for _, y in b]))}
            for b in deciles
        ],
        "spreads": [
            {"n": len(b), "brier": _text(_mean([x for x, _ in b])), "midpoint_brier": _text(_mean([y for _, y in b]))}
            for b in spreads
        ],
    }


def frozen_scores(home):
    saved = read_sqlite_snapshot(home / "ops.sqlite", _read, missing=None)
    if not saved:
        return {"state": "unlocked"}
    data, digest, revealed = saved
    result = {
        "state": "revealed" if revealed else "locked",
        "sha256": digest,
        "cutoff_ms": data["cutoff_ms"],
        "embargo_ms": data["embargo_ms"],
        "purged": len(data["purged"]),
        "test_count": len(data["test"]),
        "train": score(data["train"]),
    }
    if revealed:
        result["test"] = score(data["test"])
    return result

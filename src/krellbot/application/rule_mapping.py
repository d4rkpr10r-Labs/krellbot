"""Local operator review of explicit research terms. No provider or trading authority."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from krellbot import paths
from krellbot.application.markets import _MARKET_IDS
from krellbot.run.lock import TickLock

FIELDS = ("rules", "source", "timezone", "cutoff_ms", "orientation", "void", "settlement")
VENUES = ("kalshi", "polymarket")
# A review of both declarations and both observed contracts, in its own digest domain. Also the value of the
# X-Krellbot-Pair-Review header that asks for it.
NATIVE = "native-pair/v2"


def _canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _hash(data):
    return hashlib.sha256(_canonical(data)).hexdigest()


def _known(key, value):
    if key == "cutoff_ms":
        return type(value) is int and 0 < value < 253402300800000
    if (
        not isinstance(value, str)
        or not value.strip()
        or value.strip().casefold() in ("unknown", "unverified", "unverifiable", "n/a", "none", "null", "missing", "?")
    ):
        return False
    if len(value) > (16384 if key == "rules" else 1024) or not all(c.isprintable() or c in "\r\n\t" for c in value):
        return False
    if key == "timezone" and value != "UTC":
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError, OSError):
            return False
    if key == "orientation":
        return value in ("yes", "no")
    return True


def _nameable(text):
    """Text an identity can bind and an answer can repeat: at most a review term's 1,024 characters, all UTF-8."""
    if not isinstance(text, str) or len(text) > 1024:
        return False
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


def native_identity(frame):
    """What one parsed capture is, apart from price, size and fees, or None when it cannot be named.

    The event and series, the recorded YES label, the settlement cash and, on Polymarket, the complete instrument:
    the condition and the YES and NO tokens in that order. The caller has checked the instrument against the market
    and the book's copy against the capture's (`recorded_leg`). Titles stay display text.
    """
    market = frame.market
    # The market reader leaves the cash unchecked, so it can be any JSON value, and a YES label can hold a lone
    # surrogate. Both keep a review term's length limit and must encode as UTF-8, so an answer never repeats more
    # than that for each capture, and never text it cannot send. The tickers and the instrument are ASCII already.
    label, cash = market.yes_label, market.payoff.currency
    if not (_nameable(label) and _nameable(cash)):
        return None
    return {
        "event_ticker": market.event_ticker,
        "series_ticker": market.series_ticker,
        "yes_label": label,
        "currency": cash,
        "instrument": None if frame.instrument is None else dict(frame.instrument),
    }


def comparison(contracts, native=None):
    """Both declarations and their pair digest. With `native`, both observed identities join them in version 2.

    `native` maps each venue to `native_identity` or None. A decision on one version never names the other.
    """
    if not isinstance(contracts, dict) or set(contracts) != set(VENUES):
        raise ValueError("Specify a Kalshi and a Polymarket contract.")
    terms = {}
    blocked = set()
    for provider in VENUES:
        raw = contracts[provider]
        if not isinstance(raw, dict) or raw.keys() != {*FIELDS, "market_id"}:
            raise ValueError("Each contract requires explicit terms.")
        market = raw["market_id"]
        if not isinstance(market, str) or not _MARKET_IDS[provider].fullmatch(market):
            raise ValueError("Invalid contract.")
        for key in FIELDS:
            if not _known(key, raw[key]):
                blocked.add(key)
        rules = raw["rules"]
        terms[provider] = {
            **raw,
            "rule_sha256": hashlib.sha256(rules.encode()).hexdigest() if _known("rules", rules) else None,
        }
    for key in FIELDS:
        if terms["kalshi"][key] != terms["polymarket"][key]:
            blocked.add(key)
    identity = {"format": "pair-review/v1", "terms": terms}
    if native is not None:
        if not isinstance(native, dict) or set(native) != set(VENUES):
            raise ValueError("Supply both observed contracts.")
        identity = {"format": NATIVE, "terms": terms, "native": native}
        for provider, leg in native.items():
            # Only Polymarket has an instrument. Without an identity nothing names the outcomes.
            if leg is None or (leg["instrument"] is None) != (provider == "kalshi"):
                blocked.add("unverified_frame")
            elif not _known("yes_label", leg["yes_label"]):
                blocked.add("yes_label")
    return {**identity, "sha256": _hash(identity), "blocked": sorted(blocked)}


class RuleReview:
    def __init__(self, home, *, native=None, current=None):
        """Version 1 reviews the declarations. `native` reviews them with both observed identities (version 2).

        A native review must state `current`, so leaving it out never gives a review that can approve. It is False
        when a capture failed the study's checks at the reference time. That blocks approval without changing the
        digest, so a rejection still names the pair. A declaration review checks no capture and takes no `current`.
        """
        if (native is None and current is not None) or (native is not None and type(current) is not bool):
            raise TypeError("Only a native review, and every native review, states whether both captures passed.")
        self.home = Path(home)
        self.folder = self.home / "markets" / "rule-reviews"
        self.native = native
        self.current = current

    def _preview(self, contracts):
        preview = comparison(contracts, self.native)
        if self.current is False:
            preview["blocked"] = sorted({*preview["blocked"], "unverified_frame"})
        return preview

    def _load(self, digest):
        try:
            with (self.folder / (digest + ".json")).open("rb") as handle:
                raw = handle.read(1025)
            if len(raw) > 1024:
                raise ValueError
            item = json.loads(raw)
            if raw != _canonical(item):
                raise ValueError
            if not isinstance(item, dict) or set(item) != {"decision", "sha256", "reviewed_ms", "check"}:
                raise ValueError
            check = item.pop("check")
            if (
                item["sha256"] != digest
                or item["decision"] not in ("approve", "reject")
                or type(item["reviewed_ms"]) is not int
                or item["reviewed_ms"] < 1
                or check != _hash(item)
            ):
                raise ValueError
            return item["decision"], item["reviewed_ms"]
        except FileNotFoundError:
            return "unreviewed", None
        except (ValueError, OSError, RecursionError):
            return "unverifiable", None

    def inspect(self, contracts):
        preview = self._preview(contracts)
        decision, at = self._load(preview["sha256"])
        return {
            **preview,
            "decision": decision,
            "reviewed_ms": at,
            "equivalent": decision == "approve" and not preview["blocked"],
        }

    def decide(self, contracts, sha256, decision):
        check = self._preview(contracts)
        if sha256 != check["sha256"] or decision not in ("approve", "reject"):
            raise ValueError("Review the exact pair first.")
        if decision == "approve" and check["blocked"]:
            raise ValueError("Resolve all differences before review.")
        with TickLock(self.home, "contract-review") as locked:
            if not locked:
                raise ValueError("Concurrent review.")
            record = {"decision": decision, "sha256": sha256, "reviewed_ms": time.time_ns() // 1_000_000}
            self.folder.mkdir(parents=True, exist_ok=True)
            paths.atomic_write(self.folder / (sha256 + ".json"), _canonical({**record, "check": _hash(record)}))
            return self.inspect(contracts)

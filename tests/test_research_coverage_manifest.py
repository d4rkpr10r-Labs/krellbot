"""Every research run names the coverage of the window it scored (F26).

Nothing new enters the receipt, ``ResearchResult.detail`` or the stored
``{legacy_receipt, trace}`` result. Instead:

  * ``data/cache.parse_csv_with_counts`` returns exactly the candles
    ``_parse_csv`` returns, plus how many rows it dropped and how many
    timestamps repeat. ``_parse_csv`` itself is unchanged.
  * ``application/research.coverage_manifest`` describes the scored window
    after window filtering, through ``research/datasets.manifest_for`` and
    ``coverage_label``: first and last bar, bar count, expected bars,
    missing count and the first 20 missing timestamps, duplicate count,
    dropped rows and ``source_kind``. Missing bars are counted over
    distinct timestamps, so a duplicate never hides a gap.
  * The job file keeps it as ``coverage`` beside ``run``, and
    ``GET /api/v1/jobs/{id}/coverage`` serves it.

Every candle below is synthetic local data, never market data, and every
number is a backtest fixture, never market performance.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
from decimal import Decimal
from pathlib import Path

import pytest

import krellbot.backtest.receipt as receipt_module
from krellbot.application.research import (
    SOURCE_KIND_FETCHED,
    SOURCE_KIND_USER_CSV,
    ResearchRequest,
    ResearchService,
    coverage_manifest,
)
from krellbot.data import GapError, check_gaps, write_cache
from krellbot.data.cache import _parse_csv, dataset_version_path, parse_csv_with_counts, read_cache
from krellbot.pack.model import Candle
from krellbot.research.datasets import coverage_label, manifest_for
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _get_job, _submit_job

FIXTURES = Path(__file__).resolve().parent / "fixtures"
HOUR_MS = 3_600_000
# 2026-03-02T00:00:00Z: a synthetic bar-open stamp on the hour.
T0 = 1_772_409_600_000
HEADER = "ts_ms,open,high,low,close,volume"

COVERAGE_KEYS = {
    "schema_version",
    "label",
    "source_kind",
    "venue",
    "pair",
    "tf",
    "timestamp_semantic",
    "data_manifest_sha256",
    "window_sha256",
    "first_bar_ms",
    "last_bar_ms",
    "bar_count",
    "expected_bars",
    "missing_count",
    "missing_first",
    "off_grid_count",
    "duplicate_count",
    "dropped_rows",
}
RECEIPT_KEYS = {
    "engine_version",
    "pack_sha256",
    "data_manifest_sha256",
    "venue",
    "pair",
    "tf",
    "from",
    "to",
    "fee_bps",
    "slippage_bps",
    "slippage_mult",
    "metrics",
    "equity_curve",
}
DETAIL_KEYS = {"schema_version", "venue", "pair", "tf", "bar_count", "trade_count", "trace", "data_source"}


# ---------------------------------------------------------------------------
# Synthetic inputs
# ---------------------------------------------------------------------------


def _row(ts: int, close: str = "100", volume: str = "100") -> str:
    return f"{ts},{close},{close},{close},{close},{volume}"


def _csv(rows: list[str], *, header: bool = True) -> bytes:
    lines = ([HEADER] if header else []) + rows
    return ("\n".join(lines) + "\n").encode("utf-8")


def _hours(*offsets: float) -> list[int]:
    return [T0 + int(offset * HOUR_MS) for offset in offsets]


def _candles(timestamps: list[int]) -> list[Candle]:
    one = Decimal(100)
    return [Candle(ts_ms=ts, open=one, high=one, low=one, close=one, volume=one) for ts in timestamps]


def _window_bytes(candles: list[Candle]) -> bytes:
    rows = "".join(f"{c.ts_ms},{c.open},{c.high},{c.low},{c.close},{c.volume}\n" for c in candles)
    return (HEADER + "\n" + rows).encode("utf-8")


def _pack(*, strategy_id: str = "synthetic-coverage") -> dict:
    return {
        "schema_version": 1,
        "id": strategy_id,
        "version": "1.0.0",
        "label": "Synthetic coverage",
        "author": "krellbot tests",
        "origin": "Synthetic regression data for research coverage; not market data.",
        "timeframe": "1h",
        "indicators": {"sma": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma"],
        "exit": ["close", "crosses_below", "sma"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 10}},
        "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
    }


def _write(path: Path, body: bytes | str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(body, str):
        path.write_text(body, encoding="utf-8")
    else:
        path.write_bytes(body)
    return path


def _pack_file(home: Path) -> Path:
    return _write(home / "inputs" / "pack.json", json.dumps(_pack(), indent=2))


# Ten hourly bars: bar 2 repeats, bar 7 is missing, two junk rows. The
# duplicate keeps the row count at ten, so check_gaps sees no gap at all.
GAPPY_ROWS = [
    _row(T0),
    "not,a,row",
    _row(T0 + HOUR_MS, "101"),
    _row(T0 + 2 * HOUR_MS, "102"),
    _row(T0 + 2 * HOUR_MS, "102"),
    _row(T0 + 3 * HOUR_MS, "103"),
    "1,2,3",
    _row(T0 + 4 * HOUR_MS, "99"),
    _row(T0 + 5 * HOUR_MS, "98"),
    _row(T0 + 6 * HOUR_MS, "104"),
    _row(T0 + 8 * HOUR_MS, "105"),
    _row(T0 + 9 * HOUR_MS, "106"),
]


# ---------------------------------------------------------------------------
# 1. The parse variant
# ---------------------------------------------------------------------------


PARSE_BODIES = {
    "clean": _csv([_row(ts) for ts in _hours(0, 1, 2)]),
    "no header": _csv([_row(ts) for ts in _hours(0, 1, 2)], header=False),
    "crlf": _csv([_row(ts) for ts in _hours(0, 1)]).replace(b"\n", b"\r\n"),
    "blank and padded lines": f"{HEADER}\n\n   \n  {_row(T0)}  \n\n{_row(T0 + HOUR_MS)}\n".encode(),
    "junk rows": _csv(["not,a,row", _row(T0), "1,2,3", "abc,1,1,1,1,1", "1.5,1,1,1,1,1", HEADER, _row(T0 + HOUR_MS)]),
    "duplicates": _csv([_row(ts) for ts in _hours(0, 1, 1, 2, 2, 2)]),
    "header only": _csv([]),
    "empty": b"",
}


@pytest.mark.parametrize("name", sorted(PARSE_BODIES))
def test_parse_variant_returns_exactly_the_candles_parse_csv_returns(name: str) -> None:
    body = PARSE_BODIES[name]
    parsed = parse_csv_with_counts(body)
    assert parsed.candles == _parse_csv(body)
    assert parsed.dropped_rows >= 0
    assert parsed.duplicate_timestamps == len(parsed.candles) - len({c.ts_ms for c in parsed.candles})


def test_parse_variant_counts_dropped_rows_and_duplicate_timestamps() -> None:
    body = _csv(
        [
            _row(T0),
            "",
            "   ",
            "not,a,row",
            _row(T0 + HOUR_MS),
            _row(T0 + HOUR_MS),
            "1,2,3",
            "abc,1,1,1,1,1",
            # A second header is not the header: it is a row that fails to parse.
            HEADER,
            _row(T0 + 2 * HOUR_MS),
            _row(T0 + 2 * HOUR_MS),
            _row(T0 + 2 * HOUR_MS),
            "1.5,1,1,1,1,1",
        ]
    )
    parsed = parse_csv_with_counts(body)
    assert [c.ts_ms for c in parsed.candles] == _hours(0, 1, 1, 2, 2, 2)
    # Blank lines and the header are not rows; five rows failed to parse.
    assert parsed.dropped_rows == 5
    # Six candles over three distinct timestamps.
    assert parsed.duplicate_timestamps == 3
    # Each dropped row is placed by how many candles came before it.
    assert parsed.dropped_at == (1, 3, 3, 3, 6)
    assert parse_csv_with_counts(PARSE_BODIES["clean"]).dropped_rows == 0
    assert parse_csv_with_counts(PARSE_BODIES["empty"]) == parse_csv_with_counts(PARSE_BODIES["header only"])


def test_parse_variant_raises_exactly_where_parse_csv_raises() -> None:
    body = _csv([_row(T0), f"{T0 + HOUR_MS},abc,1,1,1,1"])
    with pytest.raises(ArithmeticError) as parse_error:
        _parse_csv(body)
    with pytest.raises(type(parse_error.value)):
        parse_csv_with_counts(body)


def test_the_cache_reader_still_returns_every_row_parse_csv_returns(home: Path) -> None:
    candles = _candles(_hours(0, 1, 1, 2))
    csv_path, digest = write_cache(home, "kraken", "SUIUSD", "1h", candles)
    cached = read_cache(home, "kraken", "SUIUSD", "1h")
    assert cached is not None
    assert cached == (_parse_csv(csv_path.read_bytes()), digest)
    # Duplicates stay: the cache reader is unchanged and never dedupes.
    assert [c.ts_ms for c in cached[0]] == _hours(0, 1, 1, 2)


# ---------------------------------------------------------------------------
# 2. The coverage manifest of one window
# ---------------------------------------------------------------------------


def _coverage(candles: list[Candle], **overrides) -> dict:
    kwargs = {
        "tf": "1h",
        "venue": "kraken",
        "pair": "SUIUSD",
        "data_manifest_sha256": "a" * 64,
        "source_kind": SOURCE_KIND_USER_CSV,
        "dropped_rows": 0,
    }
    kwargs.update(overrides)
    return coverage_manifest(candles, **kwargs)


def test_a_complete_window_reads_complete_with_no_missing_bars() -> None:
    candles = _candles(_hours(0, 1, 2, 3, 4, 5))
    coverage = _coverage(candles, dropped_rows=2)
    window_sha = hashlib.sha256(_window_bytes(candles)).hexdigest()
    assert coverage == {
        "schema_version": "1",
        "label": "complete",
        "source_kind": "user CSV — venue not verified",
        "venue": "kraken",
        "pair": "SUIUSD",
        "tf": "1h",
        "timestamp_semantic": "bar_open",
        "data_manifest_sha256": "a" * 64,
        "window_sha256": window_sha,
        "first_bar_ms": T0,
        "last_bar_ms": T0 + 5 * HOUR_MS,
        "bar_count": 6,
        "expected_bars": 6,
        "missing_count": 0,
        "missing_first": [],
        "off_grid_count": 0,
        "duplicate_count": 0,
        "dropped_rows": 2,
    }


def test_the_manifest_is_built_through_manifest_for_and_coverage_label() -> None:
    candles = _candles(_hours(0, 1, 3))
    coverage = _coverage(candles)
    manifest = manifest_for(
        _window_bytes(candles),
        source=coverage["source_kind"],
        source_version=coverage["data_manifest_sha256"],
        venue="kraken",
        pair="SUIUSD",
        tf="1h",
        window_from_ms=coverage["first_bar_ms"],
        window_to_ms=coverage["last_bar_ms"],
        timestamp_semantic="bar_open",
        missing_bars=coverage["missing_first"],
    )
    assert coverage["window_sha256"] == manifest.content_sha256
    assert coverage["label"] == coverage_label(manifest) == "incomplete"
    assert coverage["missing_first"] == [T0 + 2 * HOUR_MS]


def test_missing_bars_are_counted_on_the_timeframe_grid_and_the_first_twenty_listed() -> None:
    # Bars 0-2 and 28-30: 25 missing bars (3 to 27), of which the first 20 are listed.
    candles = _candles(_hours(0, 1, 2, 28, 29, 30))
    coverage = _coverage(candles)
    assert coverage["expected_bars"] == 31
    assert coverage["bar_count"] == 6
    assert coverage["missing_count"] == 25
    assert coverage["missing_first"] == [T0 + k * HOUR_MS for k in range(3, 23)]
    assert coverage["label"] == "incomplete"

    daily = _coverage(_candles([T0, T0 + 3 * 86_400_000]), tf="1d")
    assert (daily["expected_bars"], daily["missing_count"]) == (4, 2)
    assert daily["missing_first"] == [T0 + 86_400_000, T0 + 2 * 86_400_000]


def test_duplicate_timestamps_never_mask_a_missing_bar() -> None:
    candles = _candles(_hours(0, 1, 1, 3))
    # check_gaps counts rows, so the duplicate hides the gap from it, and it
    # keeps its threshold: nothing here refuses.
    check_gaps(candles, "1h", pair="SUIUSD")
    coverage = _coverage(candles)
    assert coverage["bar_count"] == 4
    assert coverage["expected_bars"] == 4
    assert coverage["duplicate_count"] == 1
    assert coverage["missing_count"] == 1
    assert coverage["missing_first"] == [T0 + 2 * HOUR_MS]
    assert coverage["label"] == "incomplete"


def test_a_bar_off_the_timeframe_grid_fills_no_missing_slot() -> None:
    coverage = _coverage(_candles(_hours(0, 1.5, 2)))
    assert coverage["expected_bars"] == 3
    assert coverage["missing_count"] == 1
    assert coverage["missing_first"] == [T0 + HOUR_MS]
    assert coverage["off_grid_count"] == 1


def test_a_scored_bar_off_the_grid_is_counted_and_the_window_is_not_complete() -> None:
    # :00, 1:00, 1:01 and 2:00: every slot is filled, and the backtest still
    # scores the fourth candle, so the manifest names it.
    coverage = _coverage(_candles([T0, T0 + HOUR_MS, T0 + HOUR_MS + 60_000, T0 + 2 * HOUR_MS]))
    assert coverage["bar_count"] == 4
    assert coverage["expected_bars"] == 3
    assert coverage["missing_count"] == 0
    assert coverage["off_grid_count"] == 1
    assert coverage["label"] == "incomplete"


def test_a_first_bar_off_the_hour_invents_no_missing_bars() -> None:
    # 00:30, then 01:00 to 03:00 on the hour. The grid is the hour most bars
    # share, not the first bar's half hour: nothing is missing, one bar is off it.
    coverage = _coverage(_candles([T0 + HOUR_MS // 2, T0 + HOUR_MS, T0 + 2 * HOUR_MS, T0 + 3 * HOUR_MS]))
    assert coverage["first_bar_ms"] == T0 + HOUR_MS // 2
    assert coverage["expected_bars"] == 3
    assert coverage["missing_count"] == 0
    assert coverage["missing_first"] == []
    assert coverage["off_grid_count"] == 1
    assert coverage["label"] == "incomplete"

    # A real gap on that grid is still found, on the hour.
    gapped = _coverage(_candles([T0 + HOUR_MS // 2, T0 + HOUR_MS, T0 + 3 * HOUR_MS, T0 + 4 * HOUR_MS]))
    assert gapped["missing_first"] == [T0 + 2 * HOUR_MS]
    assert gapped["expected_bars"] == 4


def test_the_window_digest_is_streamed_to_the_same_bytes() -> None:
    # More rows than one streamed block, so the digest crosses block edges.
    candles = _candles([T0 + k * HOUR_MS for k in range(10_000)])
    coverage = _coverage(candles)
    assert coverage["window_sha256"] == hashlib.sha256(_window_bytes(candles)).hexdigest()
    assert coverage["label"] == "complete"


def test_a_fetched_window_has_no_parsed_rows_to_drop() -> None:
    coverage = _coverage(_candles(_hours(0, 1)), source_kind=SOURCE_KIND_FETCHED, dropped_rows=None)
    assert coverage["dropped_rows"] is None
    assert coverage["source_kind"] == SOURCE_KIND_FETCHED


# ---------------------------------------------------------------------------
# 3. The research service builds it after window filtering
# ---------------------------------------------------------------------------


def _request(pack_path: Path, csv_path: Path, **overrides) -> ResearchRequest:
    kwargs = {"pack_path": pack_path, "venue": "kraken", "dataset_csv": csv_path, "fee_bps": 10, "slippage_bps": 20}
    kwargs.update(overrides)
    return ResearchRequest(**kwargs)


def test_coverage_describes_the_scored_window_after_filtering(home: Path) -> None:
    pack_path = _pack_file(home)
    csv_path = _write(home / "inputs" / "gappy.csv", _csv(GAPPY_ROWS))
    result = ResearchService(home).run(_request(pack_path, csv_path, from_ms=T0 + HOUR_MS, to_ms=T0 + 8 * HOUR_MS))
    assert result.ok, result.refusal
    coverage = result.coverage
    assert set(coverage) == COVERAGE_KEYS
    window = _candles(_hours(1, 2, 2, 3, 4, 5, 6, 8))
    assert coverage["first_bar_ms"] == T0 + HOUR_MS
    assert coverage["last_bar_ms"] == T0 + 8 * HOUR_MS
    assert coverage["bar_count"] == result.detail["bar_count"] == 8
    assert coverage["expected_bars"] == 8
    assert coverage["missing_count"] == 1
    assert coverage["missing_first"] == [T0 + 7 * HOUR_MS]
    assert coverage["duplicate_count"] == 1
    # Of the file's two junk rows, only "1,2,3" (between bars 3 and 4) sits
    # inside the window; "not,a,row" sits between bar 0 and bar 1.
    assert coverage["dropped_rows"] == 1
    assert coverage["off_grid_count"] == 0
    assert coverage["source_kind"] == SOURCE_KIND_USER_CSV
    assert coverage["data_manifest_sha256"] == result.legacy_receipt["data_manifest_sha256"]
    assert coverage["data_manifest_sha256"] == hashlib.sha256(csv_path.read_bytes()).hexdigest()
    # The window digest hashes the filtered candles exactly as parsed.
    parsed_window = [c for c in _parse_csv(csv_path.read_bytes()) if T0 + HOUR_MS <= c.ts_ms <= T0 + 8 * HOUR_MS]
    assert [c.ts_ms for c in parsed_window] == [c.ts_ms for c in window]
    assert coverage["window_sha256"] == hashlib.sha256(_window_bytes(parsed_window)).hexdigest()

    # Nothing new enters the receipt or the detail.
    assert set(result.legacy_receipt) == RECEIPT_KEYS
    assert set(result.detail) == DETAIL_KEYS


def test_the_whole_file_is_the_window_when_no_bounds_are_sent(home: Path) -> None:
    pack_path = _pack_file(home)
    csv_path = _write(home / "inputs" / "gappy.csv", _csv(GAPPY_ROWS))
    result = ResearchService(home).run(_request(pack_path, csv_path))
    assert result.ok, result.refusal
    parsed = parse_csv_with_counts(csv_path.read_bytes())
    assert result.coverage["bar_count"] == len(parsed.candles) == 10
    assert result.coverage["duplicate_count"] == parsed.duplicate_timestamps == 1
    assert result.coverage["dropped_rows"] == parsed.dropped_rows == 2
    assert result.coverage["expected_bars"] == 10
    assert result.coverage["missing_first"] == [T0 + 7 * HOUR_MS]


def test_source_kind_names_the_content_addressed_cache_only_for_its_own_market(home: Path) -> None:
    pack_path = _pack_file(home)
    candles = _candles(_hours(0, 1, 2, 3, 4, 5))
    stable_path, digest = write_cache(home, "kraken", "SUIUSD", "1h", candles)
    version_path = dataset_version_path(home, "kraken", "SUIUSD", "1h", digest)
    assert version_path.is_file()
    service = ResearchService(home)

    cached = service.run(_request(pack_path, version_path))
    assert cached.ok, cached.refusal
    assert cached.coverage["source_kind"] == "content-addressed cache kraken/SUIUSD/1h"

    # The replaceable stable cache file and a copy of the version bytes are user CSVs.
    copy_path = home / "inputs" / f"{digest}.csv"
    copy_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(version_path, copy_path)
    for path in (stable_path, copy_path):
        result = service.run(_request(pack_path, path))
        assert result.ok, result.refusal
        assert result.coverage["source_kind"] == SOURCE_KIND_USER_CSV

    # Another market's version of the same bytes is not this run's market.
    _other_stable, other_digest = write_cache(home, "kraken", "SUIUSD", "4h", candles)
    other_version = dataset_version_path(home, "kraken", "SUIUSD", "4h", other_digest)
    result = service.run(_request(pack_path, other_version))
    assert result.ok, result.refusal
    assert result.coverage["source_kind"] == SOURCE_KIND_USER_CSV


def test_a_refusal_after_the_window_resolves_still_carries_its_coverage(home: Path) -> None:
    pack_path = _pack_file(home)
    csv_path = _write(home / "inputs" / "gappy.csv", _csv(GAPPY_ROWS))
    service = ResearchService(home)

    overlap = service.run(_request(pack_path, csv_path, holdout_from_ms=T0, holdout_to_ms=T0 + HOUR_MS))
    assert not overlap.ok and overlap.refusal["code"] == "holdout_overlap"
    assert overlap.legacy_receipt is None
    assert overlap.coverage is not None and overlap.coverage["bar_count"] == 10

    missing_pack = service.run(_request(home / "no-such-pack.json", csv_path))
    assert not missing_pack.ok and missing_pack.coverage is None


def test_a_window_gap_refusal_names_the_missing_bars(home: Path) -> None:
    # 200 bars with one missing passes the whole-file check (0.5%); the
    # first eleven bars miss one of eleven (9%) and refuse.
    timestamps = [T0 + k * HOUR_MS for k in range(201) if k != 5]
    pack_path = _pack_file(home)
    csv_path = _write(home / "inputs" / "long.csv", _csv([_row(ts) for ts in timestamps]))
    with pytest.raises(GapError):
        check_gaps(_candles(timestamps[:10]), "1h")

    result = ResearchService(home).run(_request(pack_path, csv_path, from_ms=T0, to_ms=T0 + 10 * HOUR_MS))
    assert not result.ok and result.refusal["code"] == "gapped_data"
    assert result.coverage["missing_count"] == 1
    assert result.coverage["missing_first"] == [T0 + 5 * HOUR_MS]
    assert result.coverage["expected_bars"] == 11


def test_a_fetched_run_has_coverage_with_no_dropped_rows(home: Path) -> None:
    pack_path = _pack_file(home)
    candles = _candles(_hours(0, 1, 2, 3))
    service = ResearchService(home, fetch=lambda venue, pair, tf: list(candles))
    result = service.run(ResearchRequest(pack_path=pack_path, venue="kraken"))
    assert result.ok, result.refusal
    assert result.coverage["source_kind"] == SOURCE_KIND_FETCHED
    assert result.coverage["dropped_rows"] is None
    assert result.coverage["bar_count"] == 4


@pytest.mark.parametrize(
    ("bounds", "dropped"),
    [
        ({}, 2),
        ({"from_ms": T0 + HOUR_MS, "to_ms": T0 + 8 * HOUR_MS}, 1),
        ({"from_ms": T0 + 4 * HOUR_MS, "to_ms": T0 + 6 * HOUR_MS}, 0),
        ({"from_ms": T0, "to_ms": T0 + 3 * HOUR_MS}, 1),
    ],
    ids=["whole-file", "middle", "after-both", "first-bars"],
)
def test_dropped_rows_count_only_rows_inside_the_window(home: Path, bounds: dict, dropped: int) -> None:
    # GAPPY_ROWS has "not,a,row" between bars 0 and 1 and "1,2,3" between bars 3 and 4.
    pack_path = _pack_file(home)
    csv_path = _write(home / "inputs" / "gappy.csv", _csv(GAPPY_ROWS))
    result = ResearchService(home).run(_request(pack_path, csv_path, **bounds))
    assert result.ok, result.refusal
    assert result.coverage["dropped_rows"] == dropped
    assert parse_csv_with_counts(csv_path.read_bytes()).dropped_rows == 2


def test_cost_reruns_reuse_the_nominal_coverage(home: Path, monkeypatch) -> None:
    import krellbot.application.research as research_module

    built: list[int] = []
    real = research_module.coverage_manifest

    def counting(candles, **kwargs):
        built.append(len(candles))
        return real(candles, **kwargs)

    monkeypatch.setattr(research_module, "coverage_manifest", counting)
    pack_path = _pack_file(home)
    csv_path = _write(home / "inputs" / "gappy.csv", _csv(GAPPY_ROWS))
    result = ResearchService(home).run_with_cost_reruns(_request(pack_path, csv_path))
    assert result.ok, result.refusal
    # One manifest for the nominal run; the two reruns build none.
    assert built == [10]
    assert result.coverage is not None
    assert result.costs["gross_return_pct"] is not None
    assert result.costs["stressed"]["return_pct"] is not None


def _rewrite_after_first_read(monkeypatch, csv_path: Path, new_body: bytes, *, before: bool) -> None:
    """Rewrite ``csv_path`` around the research service's first dataset read.

    ``before=True`` rewrites it just before that read (the job layer has
    already hashed the old bytes); ``before=False`` just after it (the
    nominal run read the old bytes, the cost reruns would read the new).
    """

    real = ResearchService._resolve_candles
    calls: list[int] = []

    def resolve(self, request, **kwargs):
        calls.append(1)
        if before and len(calls) == 1:
            csv_path.write_bytes(new_body)
        out = real(self, request, **kwargs)
        if not before and len(calls) == 1:
            csv_path.write_bytes(new_body)
        return out

    monkeypatch.setattr(ResearchService, "_resolve_candles", resolve)


def test_cost_reruns_over_changed_bytes_report_no_return(home: Path, monkeypatch) -> None:
    pack_path = _pack_file(home)
    original = _csv(GAPPY_ROWS)
    csv_path = _write(home / "inputs" / "gappy.csv", original)
    changed = _csv([row.replace(",100", ",101") for row in GAPPY_ROWS])
    _rewrite_after_first_read(monkeypatch, csv_path, changed, before=False)

    result = ResearchService(home).run_with_cost_reruns(_request(pack_path, csv_path))
    assert result.ok, result.refusal
    original_sha = hashlib.sha256(original).hexdigest()
    # Receipt, coverage and the nominal costs name the bytes the run scored...
    assert result.legacy_receipt["data_manifest_sha256"] == original_sha
    assert result.coverage["data_manifest_sha256"] == original_sha
    assert result.costs["net_return_pct"] is not None
    # ...and no rerun reports a return over the bytes that replaced them.
    assert result.costs["gross_return_pct"] is None
    assert result.costs["stressed"]["return_pct"] is None
    assert csv_path.read_bytes() == changed


def test_a_refused_job_names_the_bytes_its_coverage_names(home: Path, monkeypatch) -> None:
    pack_path = _pack_file(home)
    csv_path = _write(home / "inputs" / "gappy.csv", _csv(GAPPY_ROWS))
    changed = _csv([row.replace(",100", ",101") for row in GAPPY_ROWS])
    # The job layer hashes the old bytes; the run then reads the new ones.
    _rewrite_after_first_read(monkeypatch, csv_path, changed, before=True)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(
        app,
        csrf,
        session,
        _payload(pack_path, csv_path, holdout_from_ms=T0 + 2 * HOUR_MS, holdout_to_ms=T0 + 3 * HOUR_MS),
        expect="failed",
    )
    coverage = _coverage_body(app, csrf, session, job_id)
    record = _job_file(home, job_id)["run"]
    changed_sha = hashlib.sha256(changed).hexdigest()
    assert coverage["data_manifest_sha256"] == changed_sha
    assert record["inputs"]["data_manifest_sha256"] == changed_sha


# ---------------------------------------------------------------------------
# 4. Existing receipts stay byte-identical
# ---------------------------------------------------------------------------

DETERMINISM_CSV = FIXTURES / "candles" / "j10_kraken_SOLUSD_1h_rally_crash_chop_synthetic.csv"
DETERMINISM_PACK = FIXTURES / "packs" / "sma_cross.json"
PINNED_ENGINE_VERSION = "0.0.0-determinism-pin"
# receipt_canonical_sha256 of each run below, computed on main's code path
# (data/cache._parse_csv, before coverage existed) with the engine version
# pinned to PINNED_ENGINE_VERSION. Fee 10 bps, slippage 20 bps.
PINNED_RECEIPT_DIGESTS = {
    "full": "eabaf4269cb5af6451d46d9ea67dcabae2db1d3aba86e8bcc1e2fab2f2f305c2",
    "window": "0304f576317df97af273e31f686b228b29911a3eb131a6483b42f98319fdb67f",
    "messy": "a659d4c8081f866ade6c15274e4afd702c564f832348c1502798a92e043d0379",
}
MESSY_CSV_SHA256 = "31ffd1e9f915e1501d78feb78f0a01fd1a4aa7b8758c98665f9883e726681242"
# sha256 of the fixture CSV with LF line endings, the bytes the digests above scored.
DETERMINISM_CSV_SHA256 = "54340f4ca18524d92f6f44c7795cae4bf3009d7e809e3a27f34f4bb0fd7a83ce"


def _lf_bytes(path: Path) -> bytes:
    """``path``'s bytes with LF line endings, whatever line endings the checkout gave it.

    Without a ``.gitattributes`` a Windows checkout writes the fixtures with
    CRLF, and the receipt's ``data_manifest_sha256`` hashes raw bytes, so
    every pinned run reads an LF copy written into the test home.
    """

    return path.read_bytes().replace(b"\r\n", b"\n")


def _messy_fixture_bytes(source: Path) -> bytes:
    """The fixture with a blank line, three junk rows and one repeated bar."""

    lines = _lf_bytes(source).decode("utf-8").splitlines()
    messy = [lines[0], lines[1], "", "not,a,row", lines[2], lines[2], "1,2,3", lines[3], "abc,1,1,1,1,1"]
    return ("\n".join(messy + lines[4:]) + "\n").encode("utf-8")


def _determinism_inputs(home: Path, source: Path = DETERMINISM_CSV) -> tuple[Path, Path, Path]:
    """LF copies of the fixture CSV, its messy variant and the pack, in ``home``."""

    inputs = home / "inputs"
    csv_path = _write(inputs / "fixture.csv", _lf_bytes(source))
    messy = _write(inputs / "messy.csv", _messy_fixture_bytes(source))
    pack_path = _write(inputs / "sma_cross.json", _lf_bytes(DETERMINISM_PACK))
    assert hashlib.sha256(csv_path.read_bytes()).hexdigest() == DETERMINISM_CSV_SHA256
    assert hashlib.sha256(messy.read_bytes()).hexdigest() == MESSY_CSV_SHA256
    return csv_path, messy, pack_path


def _determinism_cases(home: Path, source: Path = DETERMINISM_CSV) -> dict[str, ResearchRequest]:
    csv_path, messy, pack_path = _determinism_inputs(home, source)
    stamps = [int(line.split(",")[0]) for line in csv_path.read_text(encoding="utf-8").splitlines()[1:]]

    def request(dataset: Path, **window) -> ResearchRequest:
        return ResearchRequest(
            pack_path=pack_path,
            venue="kraken",
            dataset_csv=dataset,
            fee_bps=10,
            slippage_bps=20,
            **window,
        )

    return {
        "full": request(csv_path),
        "window": request(csv_path, from_ms=stamps[3], to_ms=stamps[-3]),
        "messy": request(messy),
    }


def _assert_pinned_receipts(home: Path, source: Path = DETERMINISM_CSV) -> None:
    from krellbot.api.jobs import receipt_canonical_sha256

    service = ResearchService(home)
    for name, request in _determinism_cases(home, source).items():
        result = service.run(request)
        assert result.ok, (name, result.refusal)
        assert result.legacy_receipt["engine_version"] == PINNED_ENGINE_VERSION
        assert receipt_canonical_sha256(result.legacy_receipt) == PINNED_RECEIPT_DIGESTS[name], name
        assert set(result.legacy_receipt) == RECEIPT_KEYS
        assert set(result.detail) == DETAIL_KEYS
        # The nominal run of the cost reruns is the same receipt.
        nominal = service.run_with_cost_reruns(request)
        assert receipt_canonical_sha256(nominal.legacy_receipt) == PINNED_RECEIPT_DIGESTS[name], name
    assert service.run(_determinism_cases(home, source)["full"]).legacy_receipt["metrics"]["trade_count"] == 3


def test_existing_receipts_stay_byte_identical(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    _assert_pinned_receipts(home)


def test_a_crlf_checkout_of_the_fixture_pins_the_same_receipts(home: Path, monkeypatch) -> None:
    # What a Windows checkout without .gitattributes hands the suite.
    crlf = _write(home / "checkout" / "fixture-crlf.csv", _lf_bytes(DETERMINISM_CSV).replace(b"\n", b"\r\n"))
    assert b"\r\n" in crlf.read_bytes()
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    _assert_pinned_receipts(home, crlf)


def test_a_web_job_on_the_fixture_stores_the_same_receipt_digest(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    csv_path, _messy, pack_path = _determinism_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(
        app,
        csrf,
        session,
        {
            "kind": "research.backtest",
            "correlation_id": "determinism",
            "pack_path": str(pack_path),
            "dataset_csv": str(csv_path),
            "venue": "kraken",
            "fee_bps": 10,
            "slippage_bps": 20,
        },
    )
    record = _job_file(home, job_id)["run"]
    assert record["receipt_canonical_sha256"] == PINNED_RECEIPT_DIGESTS["full"]


# ---------------------------------------------------------------------------
# 5. The job file and the route
# ---------------------------------------------------------------------------


def _read_headers(csrf: str, session: str) -> list[tuple[str, str]]:
    return [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        ("X-Krellbot-CSRF", csrf),
        ("Cookie", f"krellbot_session={session}"),
    ]


def _get(app, path: str, headers: list[tuple[str, str]]):
    status, _hdrs, body, _cookies = asgi_call(app, method="GET", path=path, headers=headers)
    return status, (json.loads(body) if body else None)


def _wait_terminal(app, csrf: str, session: str, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    snap: dict | None = None
    while time.monotonic() < deadline:
        _s, snap = _get_job(app, csrf, session, job_id)
        if snap["state"] in {"succeeded", "failed", "cancelled", "interrupted"}:
            return snap
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} never finished: {snap}")


def _run(app, csrf: str, session: str, payload: dict, *, expect: str = "succeeded") -> str:
    status, job = _submit_job(app, csrf, session, payload)
    assert status == 200, job
    final = _wait_terminal(app, csrf, session, job["id"])
    assert final["state"] == expect, final
    return job["id"]


def _job_file(home: Path, job_id: str) -> dict:
    return json.loads((home / "research-jobs" / f"{job_id}.json").read_text(encoding="utf-8"))


def _payload(pack_path: Path, csv_path: Path, **overrides) -> dict:
    payload = {
        "kind": "research.backtest",
        "correlation_id": "coverage",
        "pack_path": str(pack_path),
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "fee_bps": 10,
        "slippage_bps": 20,
        "from_ms": T0 + HOUR_MS,
        "to_ms": T0 + 8 * HOUR_MS,
    }
    payload.update(overrides)
    return payload


def _coverage_body(app, csrf: str, session: str, job_id: str) -> dict:
    status, body = _get(app, f"/api/v1/jobs/{job_id}/coverage", _read_headers(csrf, session))
    assert status == 200, body
    assert set(body) == {"schema_version", "job_id", "coverage"}, body
    assert body["schema_version"] == "1"
    assert body["job_id"] == job_id
    assert set(body["coverage"]) == COVERAGE_KEYS
    return body["coverage"]


def test_the_job_file_keeps_coverage_beside_run_and_the_route_serves_it(home: Path) -> None:
    pack_path = _pack_file(home)
    csv_path = _write(home / "inputs" / "gappy.csv", _csv(GAPPY_ROWS))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _payload(pack_path, csv_path))

    coverage = _coverage_body(app, csrf, session, job_id)
    assert coverage["missing_first"] == [T0 + 7 * HOUR_MS]
    assert (coverage["duplicate_count"], coverage["dropped_rows"]) == (1, 1)

    # The stored result is unchanged; coverage is a fourth key beside run.
    status, stored = _get(app, f"/api/v1/jobs/{job_id}/result", _read_headers(csrf, session))
    assert status == 200 and set(stored) == {"legacy_receipt", "trace"}
    assert set(stored["legacy_receipt"]) == RECEIPT_KEYS
    persisted = _job_file(home, job_id)
    assert set(persisted) == {"job", "result", "run", "coverage"}
    assert persisted["result"] == stored
    assert persisted["coverage"] == coverage
    assert coverage["data_manifest_sha256"] == persisted["run"]["inputs"]["data_manifest_sha256"]
    assert sorted(p.name for p in (home / "research-jobs").rglob("*.json")) == [f"{job_id}.json"]

    # A restarted workstation serves the same coverage.
    restarted = _build_app(home)
    csrf2, session2 = _bootstrap_session(restarted)
    assert _coverage_body(restarted, csrf2, session2, job_id) == coverage


def test_a_failed_job_keeps_the_coverage_it_resolved(home: Path) -> None:
    pack_path = _pack_file(home)
    csv_path = _write(home / "inputs" / "gappy.csv", _csv(GAPPY_ROWS))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(
        app,
        csrf,
        session,
        _payload(pack_path, csv_path, holdout_from_ms=T0 + 2 * HOUR_MS, holdout_to_ms=T0 + 3 * HOUR_MS),
        expect="failed",
    )
    assert _job_file(home, job_id)["result"] is None
    coverage = _coverage_body(app, csrf, session, job_id)
    assert coverage["first_bar_ms"] == T0 + HOUR_MS and coverage["missing_count"] == 1

    # A run that never resolved its window has no coverage, never a guessed one.
    early = _run(app, csrf, session, _payload(home / "no-such-pack.json", csv_path), expect="failed")
    status, body = _get(app, f"/api/v1/jobs/{early}/coverage", _read_headers(csrf, session))
    assert status == 404 and body == {"code": "coverage_unavailable"}
    assert _job_file(home, early)["coverage"] is None


def test_coverage_route_is_unavailable_until_the_job_ends(home: Path) -> None:
    release = threading.Event()

    def runner(_request):
        assert release.wait(5)
        return {"ok": True, "result_ref": "r", "legacy_receipt": {}, "trace": []}

    app = _build_app(home, runner=runner)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)

    status, body = _get(app, "/api/v1/jobs/no-such-job/coverage", headers)
    assert status == 404 and body["code"] == "not_found"

    _s, job = _submit_job(app, csrf, session, {"correlation_id": "pending"})
    status, body = _get(app, f"/api/v1/jobs/{job['id']}/coverage", headers)
    assert status == 404 and body == {"code": "coverage_unavailable"}

    release.set()
    assert _wait_terminal(app, csrf, session, job["id"])["state"] == "succeeded"
    # An injected runner reports no coverage: nothing is guessed from it.
    status, body = _get(app, f"/api/v1/jobs/{job['id']}/coverage", headers)
    assert status == 404 and body == {"code": "coverage_unavailable"}
    assert _job_file(home, job["id"])["coverage"] is None


def test_coverage_route_keeps_the_session_and_origin_gate(home: Path) -> None:
    pack_path = _pack_file(home)
    csv_path = _write(home / "inputs" / "gappy.csv", _csv(GAPPY_ROWS))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _payload(pack_path, csv_path))
    path = f"/api/v1/jobs/{job_id}/coverage"
    assert _get(app, path, _read_headers(csrf, session))[0] == 200

    no_session = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Origin", f"http://127.0.0.1:{TEST_PORT}")]
    status, body = _get(app, path, no_session)
    assert status == 403 and body == {"detail": "session required"}
    status, body = _get(app, path, no_session + [("Cookie", "krellbot_session=invented")])
    assert status == 403 and body == {"detail": "session required"}
    foreign_origin = [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", "http://evil.example"),
        ("Cookie", f"krellbot_session={session}"),
    ]
    assert _get(app, path, foreign_origin)[0] == 403
    foreign_host = [("Host", "evil.example"), ("Cookie", f"krellbot_session={session}")]
    assert _get(app, path, foreign_host)[0] == 403


def test_an_older_job_file_without_coverage_still_loads(home: Path) -> None:
    directory = home / "research-jobs"
    directory.mkdir(parents=True)
    job = {
        "schema_version": "1",
        "id": "old-job",
        "kind": "research.backtest",
        "state": "succeeded",
        "created_at": "2026-01-01T00:00:00Z",
        "started_at": "2026-01-01T00:00:00Z",
        "finished_at": "2026-01-01T00:00:00Z",
        "progress": None,
        "result_ref": "backtest:old:old-job",
        "error": None,
        "correlation_id": "old",
    }
    old_result = {"legacy_receipt": {"engine_version": "0.9.0"}, "trace": []}
    old_file = directory / "old-job.json"
    old_file.write_text(json.dumps({"job": job, "result": old_result, "run": None}), encoding="utf-8")
    before = old_file.read_bytes()

    app = _build_app(home, runner=lambda _request: {"ok": False})
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    assert _get(app, "/api/v1/jobs/old-job/result", headers) == (200, old_result)
    status, body = _get(app, "/api/v1/jobs/old-job/coverage", headers)
    assert status == 404 and body == {"code": "coverage_unavailable"}
    assert old_file.read_bytes() == before

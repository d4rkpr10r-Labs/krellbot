"""The workstation's opt-in public paper markets follow the server's registry v2.

The checked-in picker copy holds exactly the rows registry v2 adds or
changes, and the strategy builder writes registry v2 packs that the real
lint and paper admission accept, for paper only.
"""

import json
import subprocess
from pathlib import Path

import pytest

from krellbot.application.venue_capabilities import coverage
from krellbot.pack.lint import check
from krellbot.pack.venue_registry import PUBLIC_MARKETS
from krellbot.run import ArmTerms, arm_terms_from_pack

REPO = Path(__file__).resolve().parents[1]
SNAPSHOT = REPO / "frontend/src/features/paper/expandedCoverage.json"
BUILDER = REPO / "frontend/src/features/strategies/ownedStrategy.ts"


def test_expanded_picker_holds_exactly_what_registry_v2_adds():
    original = coverage(1)["spot"]
    extended = coverage(2)["spot"]
    added = {venue: row for venue, row in extended.items() if original.get(venue) != row}
    assert json.loads(SNAPSHOT.read_text(encoding="utf-8")) == added
    assert original.keys() <= extended.keys()
    assert {venue for venue in added if venue not in original} == set(PUBLIC_MARKETS)
    for venue, row in added.items():
        if venue in PUBLIC_MARKETS:
            assert list(row["instruments"]) == [PUBLIC_MARKETS[venue]]
        else:
            # An original venue only gains pairs; nothing it had changes.
            assert {**row, "instruments": original[venue]["instruments"]} == original[venue]
            for pair, intervals in original[venue]["instruments"].items():
                assert row["instruments"][pair] == intervals


def _built(tmp_path: Path, venue: str, pair: str) -> subprocess.CompletedProcess:
    state = {
        "name": "Public plan",
        "id": "public-plan",
        "venue": venue,
        "pair": pair,
        "secondVenue": "coinbase",
        "secondPair": "",
        "timeframe": "4h",
        "recipe": "close_vs_ma",
        "kind": "sma",
        "fastLength": "10",
        "length": "20",
        "entryComparison": ">",
        "exitComparison": "<",
        "entryNesting": "leaf",
        "exitNesting": "leaf",
        "entryConfirmComparison": ">",
        "exitConfirmComparison": "<",
        "entryConfirmThreshold": "0",
        "exitConfirmThreshold": "0",
        "maxAccountPct": "25",
        "stopKind": "pct",
        "stopPct": "5",
        "atrLen": "14",
        "atrMult": "2",
    }
    script = tmp_path / "build_public_pack.mjs"
    script.write_text(
        f"import * as m from {json.dumps(BUILDER.as_uri())};\n"
        f"const pack = m.buildOwnedStrategyPack({json.dumps(state)}, {{}});\n"
        "if (pack === null) { process.exit(3); }\n"
        "console.log(JSON.stringify(pack));\n",
        encoding="utf-8",
    )
    return subprocess.run(
        ["node", "--experimental-strip-types", str(script)],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )


@pytest.mark.parametrize("venue", sorted(PUBLIC_MARKETS))
def test_strategy_builder_writes_registry_v2_packs_admitted_for_paper_only(tmp_path, venue, capsys):
    proc = _built(tmp_path, venue, PUBLIC_MARKETS[venue])
    assert proc.returncode == 0, proc.stderr
    pack = json.loads(proc.stdout)
    assert pack["venue_registry_version"] == 2
    assert pack["markets"] == [{"venue": venue, "pair": PUBLIC_MARKETS[venue]}]
    assert check(pack) == []
    terms = arm_terms_from_pack(pack, venue=venue, mode="paper")
    assert isinstance(terms, ArmTerms) and terms.pair == PUBLIC_MARKETS[venue]
    assert arm_terms_from_pack(pack, venue=venue, mode="live") == 2
    assert f"unknown venue: {venue}" in capsys.readouterr().out


@pytest.mark.parametrize("venue", sorted(PUBLIC_MARKETS))
def test_strategy_builder_refuses_any_other_pair_on_a_public_market(tmp_path, venue):
    assert _built(tmp_path, venue, "BTC-USD").returncode == 3

"""The teaching catalogue can evolve without invalidating saved pack evidence."""

from pathlib import Path

from krellbot.packs.mode_packs import list_mode_catalogue_rows


def test_mode_labels_and_documentation_describe_the_rules_without_rewriting_pack_bytes():
    docs = Path(__file__).resolve().parents[1] / "docs"
    modes = (docs / "trading-modes.md").read_text(encoding="utf-8")
    rows = list_mode_catalogue_rows()
    assert [(row["label"], row["pack"]["label"]) for row in rows] == [
        ("Buy and hold with a stop", "DCA"),
        ("Range entry and exit", "Grid"),
        ("Moving average switch", "Rebalance"),
    ]
    for row in rows:
        assert row["label"] in modes
    assert "Preview only" in (docs / "tradingview-alerts.md").read_text(encoding="utf-8")
    assert "Price and signals" in (docs / "backtest.md").read_text(encoding="utf-8")

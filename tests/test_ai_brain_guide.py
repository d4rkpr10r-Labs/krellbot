"""Brain guide: provider tiers, model-type notes, the loader and the route that serves it."""

from __future__ import annotations

import copy
import json
import re
from importlib import resources

import pytest

from krellbot.ai import brain_guide
from krellbot.ai.brain_guide import GuideError, classify, load_guide, tier_for
from krellbot.ai.providers import PRESETS
from tests.test_ai_connections_api import Client

RAW = json.loads(resources.files("krellbot.ai").joinpath("brain_guide.json").read_text(encoding="utf-8"))


def test_every_preset_is_in_exactly_one_tier():
    seen: list[str] = []
    for tier in load_guide().raw["tiers"]:
        seen.extend(tier["providers"])
    assert sorted(seen) == sorted(PRESETS)
    assert len(seen) == len(set(seen))
    assert set(load_guide().raw["providers"]) == set(PRESETS)


def test_tiers_follow_the_owner_decision_in_order():
    tiers = load_guide().raw["tiers"]
    assert [t["label"] for t in tiers] == ["Best brains for Krell", "Good", "Depends on the model you pick"]
    by_id = {t["id"]: t["providers"] for t in tiers}
    assert by_id["best"] == ["anthropic", "openai", "gemini", "xai"]
    assert by_id["good"] == ["deepseek", "mistral", "zai", "moonshot"]
    assert set(by_id["depends"]) == {"openrouter", "ollama", "custom_openai", "custom_anthropic"}
    assert tier_for("xai") == "best"
    assert tier_for("zai") == "good"
    assert tier_for("moonshot") == "good"
    assert tier_for("openrouter") == "depends"
    assert tier_for("nope") is None
    assert all(t["reason"].strip() for t in tiers)


def test_the_wording_is_the_owner_approved_text():
    raw = load_guide().raw
    best = next(t for t in raw["tiers"] if t["id"] == "best")
    assert best["reason"] == "Your AI is Krell's brain. These providers handle long, multi-step tool work best."
    # The connect screen already says how each provider connects, so the one-liners don't.
    assert all("connected with" not in p["one_liner"] for p in raw["providers"].values())
    assert (
        raw["providers"]["openai"]["one_liner"] == "The GPT and reasoning families. You can also sign in with ChatGPT."
    )
    assert classify("claude-opus-4-1").speed == "slow"


def test_the_guide_names_three_user_facing_criteria():
    labels = [c["label"] for c in load_guide().raw["criteria"]]
    assert labels == ["Dependable multi-step tool use", "Following strict formats", "Long context"]


def test_zai_and_moonshot_are_api_key_openai_compatible_presets():
    zai, moonshot = PRESETS["zai"], PRESETS["moonshot"]
    assert (zai.label, zai.base_url) == ("Z.ai (GLM)", "https://api.z.ai/api/paas/v4")
    assert (moonshot.label, moonshot.base_url) == ("Moonshot AI (Kimi)", "https://api.moonshot.ai/v1")
    for preset in (zai, moonshot):
        assert (preset.format, preset.signin, preset.lists_models) == ("openai_compatible", "none", True)
        assert preset.token_limit_field == "max_tokens"
        assert not preset.custom


@pytest.mark.parametrize(
    ("model_id", "expected"),
    [
        # reasoning
        ("o1", "reasoning"),
        ("o3-mini", "reasoning"),
        ("o4-mini", "reasoning"),
        ("deepseek-reasoner", "reasoning"),
        ("deepseek-r1", "reasoning"),
        ("kimi-k2-thinking", "reasoning"),
        ("gemini-2.5-flash-thinking", "reasoning"),
        # fast and small
        ("gpt-5-mini", "fast_small"),
        ("gpt-4o-mini", "fast_small"),
        ("gpt-5-nano", "fast_small"),
        ("claude-haiku-4-5", "fast_small"),
        ("gemini-2.5-flash", "fast_small"),
        ("gemini-2.5-flash-lite", "fast_small"),
        ("grok-3-mini", "fast_small"),
        ("grok-4-fast", "fast_small"),
        ("mistral-small-latest", "fast_small"),
        ("ministral-8b-latest", "fast_small"),
        ("glm-4.5-air", "fast_small"),
        ("glm-4.5-flash", "fast_small"),
        # flagship
        ("claude-opus-4-1", "flagship"),
        ("gpt-5", "flagship"),
        ("gpt-5.1", "flagship"),
        ("gemini-2.5-pro", "flagship"),
        ("grok-4", "flagship"),
        ("mistral-large-latest", "flagship"),
        ("kimi-k3-pro", "flagship"),
        ("o3-pro", "reasoning"),
        # balanced default
        ("claude-sonnet-4-5", "balanced"),
        ("gpt-4o", "balanced"),
        ("gpt-4.1", "balanced"),
        ("deepseek-chat", "balanced"),
        ("mistral-medium-latest", "balanced"),
        ("glm-5.3", "balanced"),
        ("kimi-k2-0905-preview", "balanced"),
        ("moonshot-v1-32k", "balanced"),
        ("some-unknown-model", "balanced"),
    ],
)
def test_classify_sorts_common_model_ids(model_id, expected):
    assert classify(model_id).id == expected


def test_classify_ignores_case():
    assert classify("GPT-5-MINI").id == "fast_small"
    assert classify("Claude-Opus-4").id == "flagship"


def test_variants_have_speed_cost_dates_and_sources():
    variants = load_guide().variants
    assert [v.id for v in variants] == ["reasoning", "fast_small", "flagship", "balanced"]
    for v in variants:
        assert v.speed in {"fast", "medium", "slow"}
        assert v.cost in {"low", "medium", "high"}
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", v.as_of)
        assert v.source_url.startswith("https://")
        assert v.strengths.strip() and v.tradeoffs.strip()


def test_every_source_link_is_https_and_dated():
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", RAW["as_of"])
    for pid, entry in RAW["providers"].items():
        assert entry["source_url"].startswith("https://"), pid
        assert entry["one_liner"].strip(), pid


def _note_texts() -> list[str]:
    texts = [c["text"] for c in RAW["criteria"]] + [t["reason"] for t in RAW["tiers"]]
    texts += [p["one_liner"] for p in RAW["providers"].values()]
    for v in RAW["variants"]:
        texts += [v["strengths"], v["tradeoffs"]]
    return texts


def test_notes_carry_no_prices_scores_or_numbers():
    for text in _note_texts():
        assert not re.search(r"\d", text), text
        assert not re.search(r"[$%€£]|\b(?:score|benchmark|tokens?|ranks?)\b", text, re.IGNORECASE), text


def test_the_guide_loads_through_package_data_not_the_working_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    brain_guide.load_guide.cache_clear()
    try:
        assert load_guide().raw["schema_version"] == 1
    finally:
        brain_guide.load_guide.cache_clear()
    assert resources.files("krellbot.ai").joinpath("brain_guide.json").is_file()


def _mutated(change) -> dict:
    raw = copy.deepcopy(RAW)
    change(raw)
    return raw


def test_loading_fails_loudly_on_unknown_preset_ids_and_bad_tiers():
    with pytest.raises(GuideError, match="unknown preset id"):
        brain_guide._validate(_mutated(lambda r: r["tiers"][0]["providers"].append("nope")))
    with pytest.raises(GuideError, match="more than one tier"):
        brain_guide._validate(_mutated(lambda r: r["tiers"][1]["providers"].append("anthropic")))
    with pytest.raises(GuideError, match="missing from the tiers"):
        brain_guide._validate(_mutated(lambda r: r["tiers"][0]["providers"].remove("xai")))
    with pytest.raises(GuideError, match="tiers must be exactly"):
        brain_guide._validate(_mutated(lambda r: r["tiers"].reverse()))
    with pytest.raises(GuideError, match="bad speed or cost"):
        brain_guide._validate(_mutated(lambda r: r["variants"][0].update(speed="instant")))
    with pytest.raises(GuideError, match="default 'balanced'"):
        brain_guide._validate(_mutated(lambda r: r["variants"].pop()))


def test_route_serves_the_guide_behind_the_gate(home):
    client = Client(home)
    body = client.json("GET", "/api/v1/ai/brain-guide")
    assert body["ok"] is True
    assert body["guide"] == RAW
    assert client.call("GET", "/api/v1/ai/brain-guide", cookie=False)[0] == 403
    assert client.call("GET", "/api/v1/ai/brain-guide", origin="https://evil.example")[0] == 403


def test_frozen_build_collects_the_ai_package_data():
    import importlib.util
    from pathlib import Path

    repo_root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("freeze_under_test", repo_root / "scripts" / "freeze.py")
    assert spec is not None and spec.loader is not None
    freeze = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(freeze)
    args = freeze._build_args(
        entry=repo_root / "scripts" / "frozen_main.py",
        dist_root=repo_root / "dist",
        work_root=repo_root / "build" / "pyinstaller",
        spec_root=repo_root / "build" / "spec",
        repo_root=repo_root,
    )
    collected = [args[i + 1] for i, token in enumerate(args) if token == "--collect-data" and i + 1 < len(args)]
    assert "krellbot.ai" in collected, collected

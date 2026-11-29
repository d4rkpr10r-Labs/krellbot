/**
 * The wizard sorts models with the brain guide the engine ships (M39.10):
 * the same classes, matched the same way as `krellbot.ai.brain_guide.classify`
 * (tests/test_ai_brain_guide.py holds the same cases). Providers keep the
 * guide's tiers and order.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import type { AiBrainGuide, AiModelInfo, AiProvider } from "../settings/aiClient";
import { classifyModel, filterModels, groupProviders, sectionModels } from "./brainGuide";

type RawGuide = {
  criteria: Array<{ id: string; label: string; text: string }>;
  tiers: Array<{ id: string; label: string; reason: string; providers: string[] }>;
  providers: Record<string, { one_liner: string }>;
  variants: Array<{
    id: string;
    label: string;
    patterns: string[];
    strengths: string;
    tradeoffs: string;
    speed: string;
    cost: string;
  }>;
};

const RAW = JSON.parse(
  readFileSync(resolve(__dirname, "../../../../src/krellbot/ai/brain_guide.json"), "utf8"),
) as RawGuide;

const GUIDE: AiBrainGuide = {
  criteria: RAW.criteria,
  tiers: RAW.tiers,
  oneLiners: Object.fromEntries(Object.entries(RAW.providers).map(([id, p]) => [id, p.one_liner])),
  variants: RAW.variants,
};

function provider(id: string): AiProvider {
  return {
    id,
    label: id,
    format: "openai_compatible",
    baseUrl: null,
    custom: false,
    credential: "required",
    signin: "none",
    chatgptAccounts: [],
  };
}

function model(id: string, displayName: string | null = null): AiModelInfo {
  return { id, displayName, contextWindow: null };
}

describe("classifyModel follows the shipped guide", () => {
  it.each([
    ["o1", "reasoning"],
    ["o3-mini", "reasoning"],
    ["o4-mini", "reasoning"],
    ["deepseek-reasoner", "reasoning"],
    ["deepseek-r1", "reasoning"],
    ["kimi-k2-thinking", "reasoning"],
    ["gemini-2.5-flash-thinking", "reasoning"],
    ["gpt-5-mini", "fast_small"],
    ["gpt-4o-mini", "fast_small"],
    ["gpt-5-nano", "fast_small"],
    ["claude-haiku-4-5", "fast_small"],
    ["gemini-2.5-flash", "fast_small"],
    ["gemini-2.5-flash-lite", "fast_small"],
    ["grok-3-mini", "fast_small"],
    ["grok-4-fast", "fast_small"],
    ["mistral-small-latest", "fast_small"],
    ["ministral-8b-latest", "fast_small"],
    ["glm-4.5-air", "fast_small"],
    ["glm-4.5-flash", "fast_small"],
    ["claude-opus-4-1", "flagship"],
    ["gpt-5", "flagship"],
    ["gpt-5.1", "flagship"],
    ["gemini-2.5-pro", "flagship"],
    ["grok-4", "flagship"],
    ["mistral-large-latest", "flagship"],
    ["kimi-k3-pro", "flagship"],
    ["o3-pro", "reasoning"],
    ["claude-sonnet-4-5", "balanced"],
    ["gpt-4o", "balanced"],
    ["gpt-4.1", "balanced"],
    ["deepseek-chat", "balanced"],
    ["mistral-medium-latest", "balanced"],
    ["glm-5.3", "balanced"],
    ["kimi-k2-0905-preview", "balanced"],
    ["moonshot-v1-32k", "balanced"],
    ["some-unknown-model", "balanced"],
  ])("%s is %s", (id, expected) => {
    expect(classifyModel(GUIDE, id).id).toBe(expected);
  });

  it("ignores case", () => {
    expect(classifyModel(GUIDE, "GPT-5-MINI").id).toBe("fast_small");
    expect(classifyModel(GUIDE, "Claude-Opus-4").id).toBe("flagship");
  });
});

describe("sectionModels", () => {
  it("recommends the flagship class then the balanced one, and keeps the rest in the guide's order", () => {
    const sections = sectionModels(
      [model("claude-haiku-4-5"), model("o3"), model("claude-sonnet-4-5"), model("claude-opus-4-1"), model("mystery")],
      GUIDE,
    );
    expect(sections.recommended.map((g) => [g.variant?.id, g.models.map((m) => m.id)])).toEqual([
      ["flagship", ["claude-opus-4-1"]],
      ["balanced", ["claude-sonnet-4-5", "mystery"]],
    ]);
    expect(sections.other.map((g) => [g.variant?.id, g.models.map((m) => m.id)])).toEqual([
      ["reasoning", ["o3"]],
      ["fast_small", ["claude-haiku-4-5"]],
    ]);
  });

  it("without a guide, lists every model in one group with no notes", () => {
    const sections = sectionModels([model("b"), model("a")], null);
    expect(sections.recommended).toEqual([]);
    expect(sections.other).toEqual([{ variant: null, models: [model("b"), model("a")] }]);
  });
});

describe("groupProviders", () => {
  it("follows the guide's tiers and order, whatever order the engine lists them in", () => {
    const listed = ["custom_openai", "openrouter", "deepseek", "openai", "anthropic"].map(provider);
    const groups = groupProviders(listed, GUIDE);
    expect(groups.map((g) => [g.tier?.id, g.providers.map((p) => p.id)])).toEqual([
      ["best", ["anthropic", "openai"]],
      ["good", ["deepseek"]],
      ["depends", ["openrouter", "custom_openai"]],
    ]);
  });

  it("keeps presets the guide does not place, after the tiers, and the engine's order without a guide", () => {
    const listed = ["newcomer", "anthropic"].map(provider);
    expect(groupProviders(listed, GUIDE).map((g) => [g.tier?.id ?? null, g.providers.map((p) => p.id)])).toEqual([
      ["best", ["anthropic"]],
      [null, ["newcomer"]],
    ]);
    expect(groupProviders(listed, null).map((g) => g.providers.map((p) => p.id))).toEqual([["newcomer", "anthropic"]]);
  });
});

describe("filterModels", () => {
  it("matches the id or the display name, ignoring case", () => {
    const models = [model("claude-opus-4-1", "Claude Opus 4.1"), model("gpt-5"), model("x-1", "Sonnet")];
    expect(filterModels(models, "OPUS").map((m) => m.id)).toEqual(["claude-opus-4-1"]);
    expect(filterModels(models, "sonnet").map((m) => m.id)).toEqual(["x-1"]);
    expect(filterModels(models, "  ").map((m) => m.id)).toEqual(["claude-opus-4-1", "gpt-5", "x-1"]);
  });
});

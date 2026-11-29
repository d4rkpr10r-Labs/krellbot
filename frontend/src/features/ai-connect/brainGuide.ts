/**
 * The connect wizard's use of the brain guide (M39.10, M39.11): providers in
 * the guide's tiers, and each listed model in the guide's variant class.
 *
 * All copy (tier labels and reasons, one-liners, variant notes) comes from
 * the guide the engine serves; nothing here names a tier or a model family.
 * `classifyModel` matches ids the way `krellbot.ai.brain_guide.classify`
 * does: the first variant with a matching pattern, else the last (default)
 * variant. A pattern matches as a token on its own: not glued to a letter or
 * digit before it, nor to a letter after it, ignoring case.
 */
import type { AiBrainGuide, AiGuideTier, AiGuideVariant, AiModelInfo, AiProvider } from "../settings/aiClient";

/** The variant classes the wizard recommends first, in this order (owner ruling, M39.11). */
export const RECOMMENDED_VARIANTS = ["flagship", "balanced"] as const;

const REGEX_SPECIALS = /[.*+?^${}()|[\]\\]/g;

function patternRegex(patterns: readonly string[]): RegExp | null {
  if (patterns.length === 0) return null;
  const body = patterns.map((p) => p.replace(REGEX_SPECIALS, "\\$&")).join("|");
  return new RegExp(`(?<![a-z0-9])(?:${body})(?![a-z])`, "i");
}

const compiled = new WeakMap<AiGuideVariant, RegExp | null>();

function matches(variant: AiGuideVariant, modelId: string): boolean {
  if (!compiled.has(variant)) compiled.set(variant, patternRegex(variant.patterns));
  return compiled.get(variant)?.test(modelId) ?? false;
}

/** The guide's variant class for a model id. The last variant is the default class. */
export function classifyModel(guide: AiBrainGuide, modelId: string): AiGuideVariant {
  for (const variant of guide.variants) {
    if (matches(variant, modelId)) return variant;
  }
  return guide.variants[guide.variants.length - 1]!;
}

export type ProviderGroup = {
  /** Null when the guide did not load, or for presets the guide does not place. */
  tier: AiGuideTier | null;
  providers: AiProvider[];
};

/**
 * Providers in the guide's tiers and the guide's order within each. Presets
 * the guide does not place follow, ungrouped. Without a guide, one group in
 * the engine's order.
 */
export function groupProviders(providers: readonly AiProvider[], guide: AiBrainGuide | null): ProviderGroup[] {
  if (!guide) return providers.length > 0 ? [{ tier: null, providers: [...providers] }] : [];
  const byId = new Map(providers.map((p) => [p.id, p]));
  const placed = new Set<string>();
  const groups: ProviderGroup[] = [];
  for (const tier of guide.tiers) {
    const members = tier.providers.flatMap((id) => {
      const provider = byId.get(id);
      if (!provider || placed.has(id)) return [];
      placed.add(id);
      return [provider];
    });
    if (members.length > 0) groups.push({ tier, providers: members });
  }
  const rest = providers.filter((p) => !placed.has(p.id));
  if (rest.length > 0) groups.push({ tier: null, providers: rest });
  return groups;
}

export type ModelGroup = {
  /** Null when the guide did not load: the models show with what the provider reports only. */
  variant: AiGuideVariant | null;
  models: AiModelInfo[];
};

export type ModelSections = {
  recommended: ModelGroup[];
  other: ModelGroup[];
};

/**
 * Models in the guide's classes: "Recommended for Krell" holds the flagship
 * then the balanced class; the other classes follow in the guide's order.
 * Within a class the provider's order is kept. Without a guide, every model
 * sits in one unlabelled group.
 */
export function sectionModels(models: readonly AiModelInfo[], guide: AiBrainGuide | null): ModelSections {
  if (!guide) {
    return { recommended: [], other: models.length > 0 ? [{ variant: null, models: [...models] }] : [] };
  }
  const byVariant = new Map<string, AiModelInfo[]>();
  for (const model of models) {
    const variant = classifyModel(guide, model.id);
    const list = byVariant.get(variant.id) ?? [];
    list.push(model);
    byVariant.set(variant.id, list);
  }
  const groupOf = (variant: AiGuideVariant): ModelGroup[] => {
    const list = byVariant.get(variant.id);
    return list && list.length > 0 ? [{ variant, models: list }] : [];
  };
  const recommendedIds: readonly string[] = RECOMMENDED_VARIANTS;
  const recommended = RECOMMENDED_VARIANTS.flatMap((id) => {
    const variant = guide.variants.find((v) => v.id === id);
    return variant ? groupOf(variant) : [];
  });
  const other = guide.variants.filter((v) => !recommendedIds.includes(v.id)).flatMap(groupOf);
  return { recommended, other };
}

/** Case-insensitive match on the id or the display name. */
export function filterModels(models: readonly AiModelInfo[], query: string): AiModelInfo[] {
  const q = query.trim().toLowerCase();
  if (!q) return [...models];
  return models.filter(
    (m) => m.id.toLowerCase().includes(q) || (m.displayName ?? "").toLowerCase().includes(q),
  );
}

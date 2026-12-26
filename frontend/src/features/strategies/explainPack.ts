/**
 * Pure, deterministic explanation of a saved strategy revision's stored pack
 * bytes. This describes what the stored JSON says — nothing more. It never
 * invents performance, costs, research results, or provenance, and it never
 * marks anything "valid" or "safe": unknown constructs are reported as
 * unsupported, with the raw detail shown safely as text.
 */
import { publicPair, publicVenue } from "../paper/marketAvailability";
import { NumberTooLarge, parsePackTerms, RepeatedField } from "./packJson";

export const NOT_SUPPLIED = "not supplied";

export type OperandExplanation =
  | { kind: "price"; text: string }
  | { kind: "volume"; text: string }
  | { kind: "indicator"; text: string }
  | { kind: "number"; text: string }
  | { kind: "unknown"; text: string };

export type ConditionExplanation =
  | {
      kind: "leaf";
      text: string;
      /** Event (`crosses_*`) or state (a comparison): see `operatorTrigger`. */
      trigger: OperatorTrigger;
    }
  | { kind: "group"; text: string; joiner: "all" | "any"; children: ConditionExplanation[] }
  | { kind: "unknown"; text: string };

export type IndicatorExplanation = {
  name: string;
  text: string;
  supported: boolean;
};

export type MarketExplanation = {
  venue: string;
  pair: string;
  supported: boolean;
  text: string;
};

export type StopExplanation = {
  text: string;
  supported: boolean;
  /**
   * What the engine does with this stop today: where it is set, when it is
   * raised and how a missing one is re-placed. Empty when the stop is
   * unsupported. Optional so hand-built results stay valid.
   */
  semantics?: string[];
};

/**
 * How a condition operator fires on closed bars: an "event" is true only on
 * the bar where something changes (`crosses_*`); a "state" is true on every
 * bar while it holds (`>`, `<`, `>=`, `<=`).
 */
export type OperatorTrigger = "state" | "event";

/** One fixed note on when an operator the pack uses is true. */
export type OperatorFiringNote = {
  /** Stable identity: "comparison" covers all four comparison operators. */
  key: "comparison" | "crosses_above" | "crosses_below";
  trigger: OperatorTrigger;
  text: string;
};

export type ExplainResult = {
  /** Revision the explanation was built from, as supplied. */
  revisionId: string | null;
  /** "saved" when a stored revision exists; "unsaved" otherwise. */
  savedStatus: "saved" | "unsaved";
  /** true when the bytes parsed as a JSON object. */
  parsed: boolean;
  /**
   * Why JSON.parse reads the bytes yet nothing is explained (ADR 1117): they name
   * a field twice, or hold a number JSON.parse reads as Infinity. Absent otherwise.
   */
  unstated?: "repeated field" | "number too large";
  /** Stored fields we can show but not verify. */
  metadata: {
    label: string | null;
    packId: string | null;
    version: string | null;
    author: string | null;
    origin: string | null;
  };
  timeframe: { text: string; supported: boolean; interval?: string };
  indicators: IndicatorExplanation[];
  entry: ConditionExplanation;
  exit: ConditionExplanation;
  markets: MarketExplanation[];
  allocation: { text: string; supported: boolean };
  stop: StopExplanation;
  /**
   * Notes on when the operators used by the entry and exit rules are true
   * (see `operatorFiringNotes`). Optional so hand-built results stay valid.
   */
  firing?: OperatorFiringNote[];
  /** True when at least one construct was unsupported or malformed. */
  hasUnknowns: boolean;
  /** Number of characters of the stored bytes. */
  byteLength: number;
};

const PRICE_FIELDS = ["open", "high", "low", "close", "volume"] as const;
// Every operator a leaf may have is one `operatorTrigger` classifies (M31.10).
const KNOWN_OPERATORS = [
  ">",
  "<",
  ">=",
  "<=",
  "crosses_above",
  "crosses_below",
] as const satisfies readonly ClassifiedOperator[];
const KNOWN_SOURCE_FNS = [
  "sma",
  "ema",
  "wma",
  "vwma",
  "stdev",
  "roc",
  "efficiency_ratio",
  "hma",
  "power_mean",
] as const;
const KNOWN_NO_SOURCE_FNS = ["atr"] as const;
const KNOWN_OPTIONAL_SOURCE_FNS = ["highest", "lowest"] as const;
const KNOWN_FNS = [
  ...KNOWN_SOURCE_FNS,
  ...KNOWN_NO_SOURCE_FNS,
  ...KNOWN_OPTIONAL_SOURCE_FNS,
  "roofing_filter",
] as const;
const KNOWN_VENUES = ["kraken", "coinbase", "binance", "gate", "pionex", "okx", "bybit", "kucoin", "ourbit", "toobit", "xt", "mexc", "deepcoin", "lbank", "bitget", "htx", "btcc", "cryptocom", "binanceus", "phemex", "bingx", "coinex", "bitmart", "weex"] as const;
const KNOWN_TIMEFRAMES = ["1h", "4h", "1d"] as const;

const OPERATOR_TEXT: Record<(typeof KNOWN_OPERATORS)[number], string> = {
  ">": "is greater than",
  "<": "is less than",
  ">=": "is at least",
  "<=": "is at most",
  crosses_above: "crosses above",
  crosses_below: "crosses below",
};

type Json = unknown;

function isRecord(value: Json): value is Record<string, Json> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function safelyStringify(value: Json): string {
  try {
    const text = JSON.stringify(value);
    if (typeof text === "string") {
      return text.length > 200 ? `${text.slice(0, 200)}…` : text;
    }
  } catch {
    // circular or otherwise unserializable; fall through
  }
  return String(value);
}

function formatNumber(value: number): string {
  return Number.isFinite(value) ? String(value) : safelyStringify(value);
}

/*
 * An operand in plain words, as the engine reads it (`pack/evaluate`
 * `_operand`): "open", "high", "low" and "close" are that bar's prices,
 * "volume" is that bar's traded volume (not a price), any other name is an
 * indicator, and a number is just that number.
 */
function describeOperand(value: Json): OperandExplanation {
  if (typeof value === "string") {
    if (value === "volume") {
      return { kind: "volume", text: "the volume" };
    }
    if ((PRICE_FIELDS as readonly string[]).includes(value)) {
      return { kind: "price", text: `the ${value} price` };
    }
    return { kind: "indicator", text: `the indicator "${value}"` };
  }
  if (typeof value === "number") {
    return { kind: "number", text: formatNumber(value) };
  }
  if (typeof value === "boolean" || value === null || typeof value === "undefined") {
    return { kind: "unknown", text: `an unusable value (${safelyStringify(value)})` };
  }
  return { kind: "unknown", text: `an unsupported value (${safelyStringify(value)})` };
}

function describeCondition(value: Json, depth: number): ConditionExplanation {
  if (Array.isArray(value)) {
    if (value.length !== 3) {
      return {
        kind: "unknown",
        text: `an unsupported condition (${safelyStringify(value)})`,
      };
    }
    const [left, op, right] = value;
    if (typeof op !== "string" || !(KNOWN_OPERATORS as readonly string[]).includes(op)) {
      return {
        kind: "unknown",
        text: `a comparison with an unsupported operator (${safelyStringify(op)})`,
      };
    }
    const operator = op as (typeof KNOWN_OPERATORS)[number];
    const leftText = describeOperand(left).text;
    const rightText = describeOperand(right).text;
    return {
      kind: "leaf",
      text: `${leftText} ${OPERATOR_TEXT[operator]} ${rightText}`,
      trigger: leafTrigger(operator),
    };
  }
  if (isRecord(value)) {
    const keys = Object.keys(value);
    if (keys.length !== 1 || (keys[0] !== "all" && keys[0] !== "any")) {
      return {
        kind: "unknown",
        text: `an unsupported grouping (${safelyStringify(value)})`,
      };
    }
    const joiner = keys[0] as "all" | "any";
    const list = value[joiner];
    if (!Array.isArray(list) || list.length === 0) {
      return {
        kind: "unknown",
        text: `a "${joiner}" grouping with an unsupported list (${safelyStringify(list)})`,
      };
    }
    if (depth >= 4) {
      return {
        kind: "unknown",
        text: `a "${joiner}" grouping nested deeper than the DSL allows (${safelyStringify(value)})`,
      };
    }
    const children = list.map((child) => describeCondition(child, depth + 1));
    return { kind: "group", text: "", joiner, children };
  }
  return {
    kind: "unknown",
    text: `an unsupported condition (${safelyStringify(value)})`,
  };
}

function flattenCondition(condition: ConditionExplanation): string {
  if (condition.kind === "group") {
    const joinerWord = condition.joiner === "all" ? "and" : "or";
    const parts = condition.children.map((child) => flattenCondition(child));
    const joined = parts.map((part) => `(${part})`).join(` ${joinerWord} `);
    // A single child adds no meaning; keep the text tight.
    return parts.length === 1 ? parts[0] : joined;
  }
  return condition.text;
}

function sentenceFor(condition: ConditionExplanation): string {
  const flat = flattenCondition(condition).trim();
  return flat.length > 0 ? `${flat}.` : "";
}

function isUnknownCondition(condition: ConditionExplanation): boolean {
  if (condition.kind === "unknown") {
    return true;
  }
  if (condition.kind === "group") {
    return condition.children.some((child) => isUnknownCondition(child));
  }
  return false;
}

function describeIndicator(name: string, value: Json): IndicatorExplanation {
  const base = { name };
  if (!isRecord(value)) {
    return { ...base, supported: false, text: `unsupported definition (${safelyStringify(value)})` };
  }
  const fn = value.fn;
  if (typeof fn !== "string" || !(KNOWN_FNS as readonly string[]).includes(fn)) {
    return {
      ...base,
      supported: false,
      text: `an unsupported function (${safelyStringify(fn)})`,
    };
  }
  const len = value.len;
  if (typeof len !== "number" || !Number.isInteger(len) || len < 2 || len > 600) {
    return {
      ...base,
      supported: false,
      text: `function "${fn}" with an unsupported length (${safelyStringify(len)})`,
    };
  }
  const needsSource = (KNOWN_SOURCE_FNS as readonly string[]).includes(fn);
  const optionalSource = (KNOWN_OPTIONAL_SOURCE_FNS as readonly string[]).includes(fn);
  const src = value.src;
  let sourceText: string;
  if (needsSource) {
    if (typeof src !== "string" || !(PRICE_FIELDS as readonly string[]).includes(src)) {
      return {
        ...base,
        supported: false,
        text: `function "${fn}" with an unsupported source (${safelyStringify(src)})`,
      };
    }
    sourceText = ` of ${src}`;
  } else if (optionalSource) {
    if (src === undefined) {
      const implied = fn === "highest" ? "high" : "low";
      sourceText = ` of ${implied} (not supplied; engine default)`;
    } else if (
      typeof src === "string" &&
      (PRICE_FIELDS as readonly string[]).includes(src)
    ) {
      sourceText = ` of ${src}`;
    } else {
      return {
        ...base,
        supported: false,
        text: `function "${fn}" with an unsupported source (${safelyStringify(src)})`,
      };
    }
  } else {
    // atr has no source; roofing_filter requires one.
    if (fn === "roofing_filter") {
      if (typeof src !== "string" || !(PRICE_FIELDS as readonly string[]).includes(src)) {
        return {
          ...base,
          supported: false,
          text: `function "${fn}" with an unsupported source (${safelyStringify(src)})`,
        };
      }
      sourceText = ` of ${src}`;
    } else {
      if (src !== undefined) {
        return {
          ...base,
          supported: false,
          text: `function "${fn}" with an unexpected source (${safelyStringify(src)})`,
        };
      }
      sourceText = "";
    }
  }
  let extras = "";
  if (fn === "power_mean") {
    const p = value.p;
    if (typeof p !== "number" || !Number.isFinite(p)) {
      return {
        ...base,
        supported: false,
        text: `function "${fn}" with an unsupported power (${safelyStringify(p)})`,
      };
    }
    extras = ` with power ${formatNumber(p)}`;
  }
  if (fn === "roofing_filter") {
    const smooth = value.smooth;
    if (smooth === undefined) {
      extras = " with smoothing not supplied";
    } else if (typeof smooth !== "number" || !Number.isInteger(smooth) || smooth < 2 || smooth > 600) {
      return {
        ...base,
        supported: false,
        text: `function "${fn}" with an unsupported smoothing (${safelyStringify(smooth)})`,
      };
    } else {
      extras = ` smoothed over ${smooth} bars`;
    }
  }
  return {
    ...base,
    supported: true,
    text: `"${name}" = ${fn}${sourceText} over the last ${len} bars${extras}`,
  };
}

function describeTimeframe(value: Json): ExplainResult["timeframe"] {
  if (typeof value !== "string" || !(KNOWN_TIMEFRAMES as readonly string[]).includes(value)) {
    return { supported: false, text: `unsupported timeframe (${safelyStringify(value)})` };
  }
  const perBar = value === "1h" ? "hour" : value === "4h" ? "4 hours" : "day";
  return { supported: true, interval: value, text: `${value} (one bar per ${perBar})` };
}

// JSON.parse reads 2.0, 2e0 or 20e-1 as 2, but the engine refuses a registry
// number written with a fraction or exponent. Any such spelling of the key in
// the bytes counts as a value no registry admits.
const NON_INTEGER_REGISTRY = /"venue_registry_version"\s*:\s*-?\d+[.eE]/;

/**
 * Which markets the pack's registry admits. Without `venue_registry_version`
 * the original venues; with the integer 2 exactly one public market
 * (Hyperliquid UBTC-USDC or HollaEx BTC-USDT); any other value none, as the
 * engine refuses it.
 */
function registryAdmits(registry: Json | undefined, count: number, venue: string, pair: unknown): boolean {
  if (registry === undefined) {
    return (KNOWN_VENUES as readonly string[]).includes(venue);
  }
  return registry === 2 && count === 1 && publicVenue(venue) && publicPair(venue) === pair;
}

function describeMarkets(value: Json, registry: Json | undefined): MarketExplanation[] {
  if (!Array.isArray(value) || value.length === 0) {
    return [
      {
        venue: "",
        pair: "",
        supported: false,
        text: `no markets supplied (${safelyStringify(value)})`,
      },
    ];
  }
  return value.map((entry): MarketExplanation => {
    if (!isRecord(entry)) {
      return {
        venue: "",
        pair: "",
        supported: false,
        text: `an unsupported market entry (${safelyStringify(entry)})`,
      };
    }
    const venue = entry.venue;
    const pair = entry.pair;
    const venueOk = typeof venue === "string" && registryAdmits(registry, value.length, venue, pair);
    const pairOk = typeof pair === "string" && /^[A-Z0-9]{2,16}(-[A-Z0-9]{2,16})?$/.test(pair);
    if (!venueOk || !pairOk) {
      return {
        venue: typeof venue === "string" ? venue : "",
        pair: typeof pair === "string" ? pair : "",
        supported: false,
        text: `an unsupported market (${safelyStringify(entry)})`,
      };
    }
    return {
      venue,
      pair,
      supported: true,
      text: `${venue}: ${pair}`,
    };
  });
}

function describeAllocation(value: Json): { text: string; supported: boolean } {
  if (
    typeof value !== "number" ||
    !Number.isInteger(value) ||
    value < 1 ||
    value > 100
  ) {
    return {
      supported: false,
      text: `an unsupported maximum allocation (${safelyStringify(value)})`,
    };
  }
  return {
    supported: true,
    text: `at most ${value}% of the account per entry, sized on the entry fill price`,
  };
}

/*
 * Stop semantics, true of the engine today:
 * - placement: `pack/evaluate._decide` computes the stop from the close of
 *   the signal bar (the closed bar on which the entry condition fired), and
 *   the entry body carries that price; the fill price is not used.
 * - raise: `run.tick` calls `raise_stop` only on a bar whose target is
 *   long (entry condition holds, exit does not) and only when the new price
 *   is above the resting stop. Flat bars leave the stop alone.
 * - repair: a position with no resting stop gets `run._stop_price(pack,
 *   candles)`: `close × (1 − pct/100)` for a percentage stop; for an ATR stop
 *   the entry rule (`pack/evaluate.stop_price`) on the latest closed bars,
 *   never below the stop recorded with the entry. When that rule gives no
 *   price, the recorded stop is re-placed (no stop when none is recorded),
 *   the tick journals `stop_price_unavailable` and Operations raises a
 *   critical alert.
 */
const STOP_RAISE_SENTENCE =
  "After entry it is only raised, never lowered: on each later closed bar where the entry condition still holds, it is recomputed from that bar's close and moves up if the new price is higher. Once the entry condition stops holding, the stop stays where it is.";

const SIGNAL_BAR_SENTENCE =
  "The signal bar is the closed bar on which the entry condition fired; the fill price is not used.";

function pctStopSemantics(pct: number): string[] {
  return [
    `The engine sets this stop from the signal bar's close, ${pct}% below it. ${SIGNAL_BAR_SENTENCE}`,
    STOP_RAISE_SENTENCE,
    `If the position has no resting stop, the engine re-places one ${pct}% below the latest closed bar's close.`,
  ];
}

function atrStopSemantics(len: number, mult: number): string[] {
  return [
    `The engine sets this stop from the signal bar's close, ${formatNumber(mult)} × that bar's ${len}-bar average true range below it. ${SIGNAL_BAR_SENTENCE}`,
    STOP_RAISE_SENTENCE,
    "If the position has no resting stop, the engine re-places one with this same rule on the latest closed bars, never below the stop recorded at entry. If that price cannot be computed, the engine re-places the stop recorded at entry, or places no stop when none was recorded, and raises a critical alert.",
  ];
}

function describeStop(value: Json): StopExplanation {
  if (!isRecord(value)) {
    return {
      supported: false,
      text: `an unsupported stop (${safelyStringify(value)})`,
      semantics: [],
    };
  }
  const type = value.type;
  if (type === "pct") {
    const pct = value.pct;
    if (typeof pct !== "number" || !(pct > 0) || pct > 100) {
      return {
        supported: false,
        text: `a percentage stop with an unsupported value (${safelyStringify(pct)})`,
        semantics: [],
      };
    }
    return {
      supported: true,
      text: `a percentage stop ${pct}% below the entry price`,
      semantics: pctStopSemantics(pct),
    };
  }
  if (type === "atr") {
    const len = value.len;
    const mult = value.mult;
    const lenOk = typeof len === "number" && Number.isInteger(len) && len >= 2 && len <= 600;
    const multOk = typeof mult === "number" && Number.isFinite(mult) && mult > 0 && mult <= 20;
    if (!lenOk || !multOk) {
      return {
        supported: false,
        text: `an ATR stop with unsupported values (len ${safelyStringify(len)}, mult ${safelyStringify(mult)})`,
        semantics: [],
      };
    }
    return {
      supported: true,
      text: `an ATR stop ${formatNumber(mult)} × the ${len}-bar average true range below the entry price`,
      semantics: atrStopSemantics(len, mult),
    };
  }
  return {
    supported: false,
    text: `an unsupported stop type (${safelyStringify(type)})`,
    semantics: [],
  };
}

/*
 * When rules fire, true of the engine today:
 * - `pack/evaluate._eval_leaf`: `crosses_above` is `l1 <= r1 and l0 > r0`
 *   and `crosses_below` is `l1 >= r1 and l0 < r0`, comparing the previous
 *   bar with the bar being evaluated; it is False on bar 0 or when either
 *   side has no value on either bar. `>`, `<`, `>=`, `<=` compare the two
 *   sides on the bar being evaluated only, so they hold on every bar where
 *   the comparison is true.
 * - `pack/evaluate.Target` is long or flat. `backtest/engine.Backtester` and
 *   `run.tick` enter only when the owned quantity is zero and exit or stop
 *   the whole owned quantity; the schema has no short, partial-exit or
 *   scale-in field.
 * - Rules see closed bars only (`cli._closed_signal_reader`; the backtest
 *   fills a signal at the next bar's open). The protective stop is the one
 *   price-triggered order: `Backtester.run` and
 *   `PaperVenue._apply_triggered_stops` fill it on a bar whose low reaches
 *   it, and a live stop rests at the venue.
 */
export const FORMAT_LIMITS_NOTE =
  "This strategy format cannot go short, take partial exits, add to a position, or act inside a bar.";

export const CLOSED_BARS_NOTE =
  "Entry and exit rules are checked only after a bar closes, and any entry or exit order is sent after that check. Only the protective stop can be triggered by price during a bar.";

const COMPARISON_OPERATORS = [">", "<", ">=", "<="] as const;

const FIRING_NOTES: readonly OperatorFiringNote[] = [
  {
    key: "comparison",
    trigger: "state",
    text: 'Comparisons ("is greater than", "is less than", "is at least", "is at most") are true on every closed bar while they hold, not only on the first bar they hold.',
  },
  {
    key: "crosses_above",
    trigger: "event",
    text: '"X crosses above Y" is true only on the closed bar where X moves from at or below Y on the bar before to above Y. It is not true again until X has first gone back to at or below Y.',
  },
  {
    key: "crosses_below",
    trigger: "event",
    text: '"X crosses below Y" is true only on the closed bar where X moves from at or above Y on the bar before to below Y. It is not true again until X has first gone back to at or above Y.',
  },
];

/** The operators `operatorTrigger` classifies: the comparisons and `crosses_*`. */
type ClassifiedOperator = (typeof COMPARISON_OPERATORS)[number] | "crosses_above" | "crosses_below";

/** "event" for `crosses_*`, "state" for a comparison, null otherwise. */
export function operatorTrigger(op: unknown): OperatorTrigger | null {
  if (op === "crosses_above" || op === "crosses_below") {
    return "event";
  }
  if (typeof op === "string" && (COMPARISON_OPERATORS as readonly string[]).includes(op)) {
    return "state";
  }
  return null;
}

/*
 * Collect the operators of the leaves `describeCondition` explains as
 * leaves. A construct it reports as unknown (bad grouping, empty list,
 * deeper than the DSL allows, unsupported operator) contributes nothing.
 */
function collectOperators(value: Json, depth: number, into: Set<string>): void {
  if (Array.isArray(value)) {
    const op = value.length === 3 ? value[1] : undefined;
    if (operatorTrigger(op) !== null) {
      into.add(op as string);
    }
    return;
  }
  if (!isRecord(value)) {
    return;
  }
  const keys = Object.keys(value);
  if (keys.length !== 1 || (keys[0] !== "all" && keys[0] !== "any")) {
    return;
  }
  const list = value[keys[0]];
  if (!Array.isArray(list) || list.length === 0 || depth >= 4) {
    return;
  }
  for (const child of list) {
    collectOperators(child, depth + 1, into);
  }
}

/**
 * Fixed notes on when the operators used by a pack's entry and exit rules
 * are true: one note for the comparisons, one for each `crosses_*` used, in
 * that order. Operators the explanation cannot read get no note.
 */
export function operatorFiringNotes(pack: unknown): OperatorFiringNote[] {
  if (!isRecord(pack)) {
    return [];
  }
  const used = new Set<string>();
  collectOperators(pack.entry, 1, used);
  collectOperators(pack.exit, 1, used);
  const usesComparison = COMPARISON_OPERATORS.some((op) => used.has(op));
  return FIRING_NOTES.filter((note) =>
    note.key === "comparison" ? usesComparison : used.has(note.key),
  ).map((note) => ({ ...note }));
}

/*
 * M31.10 · Trigger kinds. Each condition leaf is an event or a state, from
 * M28.12's `operatorTrigger` above (one operator table, not two), true of
 * `pack/evaluate._eval_leaf` today: a `crosses_*` leaf is true only on the
 * closed bar where its left side moves across its right side, a comparison
 * on every closed bar while it holds. The kind is a field of its own on the
 * leaf; `conditionSentence` and the leaf's `text` do not change.
 */

/** A leaf's kind. `KNOWN_OPERATORS` satisfies `ClassifiedOperator`, so this is never null. */
function leafTrigger(op: ClassifiedOperator): OperatorTrigger {
  return operatorTrigger(op) as OperatorTrigger;
}

/** The kinds in plain words, shown beside each rule and in the Research trace. */
export const TRIGGER_KIND_WORDS: Readonly<Record<OperatorTrigger, string>> = {
  event: "Event: true only on the bar where it crosses",
  state: "State: true while it holds",
};

/** One explained leaf and its kind. */
export type LeafTrigger = { text: string; trigger: OperatorTrigger };

/**
 * Every leaf of an explained condition with its kind, in rule order, through
 * `all`/`any` groups. A construct reported as unknown contributes nothing.
 */
export function conditionLeafTriggers(condition: ConditionExplanation): LeafTrigger[] {
  if (condition.kind === "leaf") {
    return [{ text: condition.text, trigger: condition.trigger }];
  }
  if (condition.kind === "group") {
    return condition.children.flatMap((child) => conditionLeafTriggers(child));
  }
  return [];
}

function readMetadataString(pack: Record<string, Json>, key: string): string | null {
  const value = pack[key];
  return typeof value === "string" && value.length > 0 ? value : null;
}

/**
 * Build the explanation from stored revision bytes. `revisionId` and
 * `savedStatus` come from the caller's saved-revision state; everything else
 * is derived purely from `bytes`.
 */
export function explainPack(bytes: string, revisionId: string | null): ExplainResult {
  const savedStatus = revisionId === null ? "unsaved" : "saved";
  let parsed = false;
  let unstated: ExplainResult["unstated"];
  let pack: Record<string, Json> = {};
  try {
    const value = parsePackTerms(bytes) as Json;
    if (isRecord(value)) {
      pack = value;
      parsed = true;
    }
  } catch (cause) {
    if (cause instanceof RepeatedField) unstated = "repeated field";
    else if (cause instanceof NumberTooLarge) unstated = "number too large";
  }

  const indicatorsInput = pack.indicators;
  let indicators: IndicatorExplanation[] = [];
  if (isRecord(indicatorsInput) && Object.keys(indicatorsInput).length > 0) {
    indicators = Object.entries(indicatorsInput).map(([name, value]) =>
      describeIndicator(name, value),
    );
  } else {
    indicators = [
      {
        name: "",
        supported: false,
        text: `no indicators supplied (${safelyStringify(indicatorsInput)})`,
      },
    ];
  }

  const timeframe = describeTimeframe(pack.timeframe);
  const entry = describeCondition(pack.entry, 1);
  const exit = describeCondition(pack.exit, 1);
  const registry = NON_INTEGER_REGISTRY.test(bytes) ? "not an integer" : pack.venue_registry_version;
  const markets = describeMarkets(pack.markets, registry);
  const allocation = isRecord(pack.risk)
    ? describeAllocation(pack.risk.max_account_pct)
    : { supported: false, text: `an unsupported risk block (${safelyStringify(pack.risk)})` };
  // A scheduled plan's percent caps what all its buys spend from the balance it
  // starts with (`execution.recurring.installment`), never one entry's size.
  if (allocation.supported && pack.schema_version === 1.1 && isRecord(pack.risk) &&
      isRecord(pack.execution) && isRecord(pack.execution.budget_schedule)) {
    allocation.text = `at most ${pack.risk.max_account_pct}% of the paper balance at start, across all of this plan's buys`;
  }
  const stop: StopExplanation = isRecord(pack.risk)
    ? describeStop(pack.risk.stop)
    : {
        supported: false,
        text: `an unsupported risk block (${safelyStringify(pack.risk)})`,
        semantics: [],
      };

  const hasUnknowns =
    !parsed ||
    !timeframe.supported ||
    isUnknownCondition(entry) ||
    isUnknownCondition(exit) ||
    markets.some((market) => !market.supported) ||
    !allocation.supported ||
    !stop.supported ||
    indicators.some((indicator) => !indicator.supported);

  return {
    revisionId,
    savedStatus,
    parsed,
    ...(unstated && { unstated }),
    metadata: {
      label: readMetadataString(pack, "label"),
      packId: readMetadataString(pack, "id"),
      version: readMetadataString(pack, "version"),
      author: readMetadataString(pack, "author"),
      origin: readMetadataString(pack, "origin"),
    },
    timeframe,
    indicators,
    entry,
    exit,
    markets,
    allocation,
    stop,
    firing: operatorFiringNotes(pack),
    hasUnknowns,
    byteLength: bytes.length,
  };
}

/**
 * Render a condition as the sentence shown to the user. Group conditions are
 * joined with "and"/"or" reflecting the stored `all`/`any` joiner.
 */
export function conditionSentence(condition: ConditionExplanation): string {
  return sentenceFor(condition);
}

/**
 * Pure, deterministic explanation of a saved strategy revision's stored pack
 * bytes. This describes what the stored JSON says — nothing more. It never
 * invents performance, costs, research results, or provenance, and it never
 * marks anything "valid" or "safe": unknown constructs are reported as
 * unsupported, with the raw detail shown safely as text.
 */
import { formatVenueName } from "../../components/format/marketName";
import { QUALIFIED_LIVE_VENUES } from "../../markets/qualifiedLiveVenues";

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
  /** Stored fields we can show but not verify. */
  metadata: {
    label: string | null;
    packId: string | null;
    version: string | null;
    author: string | null;
    origin: string | null;
  };
  timeframe: { text: string; supported: boolean };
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
  /**
   * How every paper run of the pack fills its orders, what a live run sends
   * on each qualified live venue among the pack's markets (no other venue
   * gets a line), and the slippage simulated fills assume (see
   * `orderPolicyExplanation`). Optional so hand-built results stay valid.
   */
  orderPolicy?: OrderPolicyExplanation;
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

function describeTimeframe(value: Json): { text: string; supported: boolean } {
  if (typeof value !== "string" || !(KNOWN_TIMEFRAMES as readonly string[]).includes(value)) {
    return { supported: false, text: `unsupported timeframe (${safelyStringify(value)})` };
  }
  const perBar = value === "1h" ? "hour" : value === "4h" ? "4 hours" : "day";
  return { supported: true, text: `${value} (one bar per ${perBar})` };
}

function describeMarkets(value: Json): MarketExplanation[] {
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
    const venueOk = typeof venue === "string" && (KNOWN_VENUES as readonly string[]).includes(venue);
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

/*
 * M32.4 · Order policy. What each venue's live adapter sends for an entry and
 * an exit, which protective stop guards the position, what a run tick does
 * with that adapter when a position has no resting stop, and the slippage
 * simulated fills assume. The `paper` row is the paper wallet, which every
 * paper run uses whatever its venue. A live tick builds only the qualified
 * live venues' adapters (`cli.venue_for_tick`), so every run on any other
 * venue is a paper run: a screen beside a person's own runs shows the paper
 * line (`paperRunOrderPolicyText`) and, for a qualified live venue only, what
 * a live run there sends (`liveRunOrderPolicyText`).
 * A copy of `_ORDER_POLICY_BY_VENUE` and `_MECHANISM_BY_VENUE` in
 * `src/krellbot/domain/capabilities.py`: explainPack.orderPolicy.test.ts
 * reads that file and fails when the two differ.
 * tests/test_order_policy_is_declared_per_venue.py pins the order policy to
 * what the adapters, the paper wallet and the research engine do, and
 * tests/test_protective_stop_mechanism_is_declared_per_venue.py (M32.3) pins
 * each stop mechanism to what its adapter sends.
 */

/** `market`: no field sets a price. `none`: the venue takes no orders from Krellbot. */
export type OrderKind = "market" | "none";

/**
 * What a run tick does, with the venue's adapter, for a position with no
 * resting stop: place a new one when it can (and send a market sell if the
 * venue refuses it), send a market sell because the adapter sends a new stop
 * only with an entry, or nothing, because the venue takes no orders.
 */
export type MissingStopAction = "placed_again" | "sold_at_market" | "none";

/** The protective-stop mechanisms of `capabilities.py` (M32.3). */
export type StopMechanism =
  | "attached_stop_loss"
  | "stop_limit_with_buffer"
  | "trigger_order"
  | "resting_limit_sell"
  | "orders_disabled"
  | "emulated_bar_low";

export type VenueOrderPolicy = {
  entry: OrderKind;
  exit: OrderKind;
  stop: {
    mechanism: StopMechanism;
    /** `unqualified` until the owner proves the mechanism on the real venue. */
    qualification: string;
    limitBufferBps: number | null;
    expirySeconds: number | null;
  };
  missingStop: MissingStopAction;
  simulatedSlippageBps: number;
};

/** Basis points a simulated fill moves against the trade when nothing sets another figure. */
export const SIMULATED_SLIPPAGE_BPS = 5;

/** The adapters set a stop's limit 0.5% under the stop. */
const LIMIT_BUFFER_BPS = 50;
/** Gate's adapter makes its price-triggered order expire after 30 days. */
const GATE_TRIGGER_EXPIRY_SECONDS = 2_592_000;

function policy(
  entry: OrderKind,
  exit: OrderKind,
  missingStop: MissingStopAction,
  mechanism: StopMechanism,
  limitBufferBps: number | null = null,
  expirySeconds: number | null = null,
): VenueOrderPolicy {
  return {
    entry,
    exit,
    stop: { mechanism, qualification: "unqualified", limitBufferBps, expirySeconds },
    missingStop,
    simulatedSlippageBps: SIMULATED_SLIPPAGE_BPS,
  };
}

/** One entry per venue, plus `paper` for the paper wallet every paper run uses. */
export const ORDER_POLICY_BY_VENUE: Readonly<Record<string, VenueOrderPolicy>> = {
  paper: policy("market", "market", "placed_again", "emulated_bar_low"),
  kraken: policy("market", "market", "placed_again", "attached_stop_loss"),
  coinbase: policy("market", "market", "placed_again", "stop_limit_with_buffer", LIMIT_BUFFER_BPS),
  binance: policy("market", "market", "sold_at_market", "stop_limit_with_buffer", LIMIT_BUFFER_BPS),
  bybit: policy("market", "market", "sold_at_market", "stop_limit_with_buffer", LIMIT_BUFFER_BPS),
  okx: policy("market", "market", "sold_at_market", "stop_limit_with_buffer", LIMIT_BUFFER_BPS),
  kucoin: policy("market", "market", "sold_at_market", "stop_limit_with_buffer", LIMIT_BUFFER_BPS),
  gate: policy("market", "market", "sold_at_market", "trigger_order", LIMIT_BUFFER_BPS, GATE_TRIGGER_EXPIRY_SECONDS),
  htx: policy("market", "market", "sold_at_market", "trigger_order"),
  cryptocom: policy("market", "market", "sold_at_market", "trigger_order"),
  pionex: policy("market", "market", "sold_at_market", "resting_limit_sell", LIMIT_BUFFER_BPS),
  ourbit: policy("market", "market", "sold_at_market", "resting_limit_sell", LIMIT_BUFFER_BPS),
  toobit: policy("market", "market", "sold_at_market", "resting_limit_sell", LIMIT_BUFFER_BPS),
  bitget: policy("none", "none", "none", "orders_disabled"),
  deepcoin: policy("none", "none", "none", "orders_disabled"),
  lbank: policy("none", "none", "none", "orders_disabled"),
  mexc: policy("none", "none", "none", "orders_disabled"),
  xt: policy("none", "none", "none", "orders_disabled"),
  binanceus: policy("none", "none", "none", "orders_disabled"),
  bingx: policy("none", "none", "none", "orders_disabled"),
  bitmart: policy("none", "none", "none", "orders_disabled"),
  btcc: policy("none", "none", "none", "orders_disabled"),
  coinex: policy("none", "none", "none", "orders_disabled"),
  phemex: policy("none", "none", "none", "orders_disabled"),
  weex: policy("none", "none", "none", "orders_disabled"),
};

const PAPER_VENUE = "paper";

/**
 * Whole basis points as a percentage without a float artifact: 5 → "0.05%",
 * 50 → "0.5%", 150 → "1.5%". Null for anything else.
 */
export function bpsAsPercent(bps: number): string | null {
  if (!Number.isSafeInteger(bps) || bps < 0) {
    return null;
  }
  const fraction = String(bps % 100)
    .padStart(2, "0")
    .replace(/0+$/, "");
  const whole = Math.floor(bps / 100);
  return fraction === "" ? `${whole}%` : `${whole}.${fraction}%`;
}

/** "1 basis point", "5 basis points". */
export function basisPointWords(bps: number): string {
  return `${bps} basis ${bps === 1 ? "point" : "points"}`;
}

/** An expiry in seconds as whole days or hours when it divides evenly. */
function expiryWords(seconds: number): string {
  const plural = (count: number, unit: string): string => `${count} ${unit}${count === 1 ? "" : "s"}`;
  if (seconds % 86_400 === 0) return plural(seconds / 86_400, "day");
  if (seconds % 3_600 === 0) return plural(seconds / 3_600, "hour");
  return plural(seconds, "second");
}

/**
 * Whose orders a line describes. `adapter`: what the venue's adapter sends,
 * in the present tense, with `paper` the paper wallet ("Paper runs: …").
 * `liveRun`: what a live run on a qualified live venue sends, with every
 * sentence a statement about that live run ("On a live run on Kraken, …"),
 * so that beside a person's own paper runs and backtests none of it reads as
 * something their run does.
 */
type Framing = "adapter" | "liveRun";

function orderTypesSentence(venue: string, name: string, entry: OrderKind, exit: OrderKind, framing: Framing): string {
  if (entry === "none" && exit === "none") {
    return `${name} takes no orders from Krellbot: no entry, exit or stop is sent there.`;
  }
  const simulated = venue === PAPER_VENUE ? "simulated " : "";
  const entryWords = entry === "market" ? `every entry is a ${simulated}market buy` : "no entry is sent";
  const exitWords = exit === "market" ? `every exit a ${simulated}market sell` : "no exit is sent";
  const subject =
    framing === "liveRun" ? `On a live run on ${name},` : `${venue === PAPER_VENUE ? "Paper runs" : name}:`;
  return `${subject} ${entryWords} and ${exitWords}, with no limit price.`;
}

/**
 * How the stop works, as M32.3's tests show it: what Krellbot sends, never
 * which order types a venue offers, and a stop submits a sell rather than
 * promising the sale. Null when no stop is sent, and for a live run on a
 * venue whose only stop is simulated.
 */
function stopSentence(name: string, stop: VenueOrderPolicy["stop"], framing: Framing): string | null {
  const buffer = stop.limitBufferBps === null ? null : bpsAsPercent(stop.limitBufferBps);
  const by = buffer === null ? "" : `${buffer} `;
  const live = framing === "liveRun";
  const afterBuy = live ? "After each live buy" : "After the buy";
  const sends = live ? `Krellbot sends ${name}` : "Krellbot sends";
  switch (stop.mechanism) {
    case "attached_stop_loss":
      return `${live ? "Each live buy order" : "The buy order"} carries the stop: once the price falls to it, ${name} submits a market sell.`;
    case "stop_limit_with_buffer":
      return `${afterBuy}, ${sends} a stop-limit sell that waits at the stop with its limit ${by}under it, so a fast fall can pass the limit unfilled.`;
    case "trigger_order": {
      const then =
        buffer === null
          ? "submits a market sell"
          : `places a limit sell ${by}under the stop, so a fast fall can pass the limit unfilled`;
      const expiry = stop.expirySeconds === null ? null : expiryWords(stop.expirySeconds);
      const lasts =
        expiry === null
          ? ""
          : live
            ? ` The live trigger on ${name} expires after ${expiry}.`
            : ` The trigger expires after ${expiry}.`;
      return `${afterBuy}, ${sends} a trigger order that waits at the stop and then ${then}.${lasts}`;
    }
    case "resting_limit_sell":
      return `${afterBuy}, Krellbot's stop on ${name} is a plain limit sell ${by}under the stop price, not a stop order, and a limit sell under the market price can fill straight away.`;
    case "emulated_bar_low":
      return live ? null : "The stop is simulated: it fills when a price bar's low reaches the stop.";
    case "orders_disabled":
      return null;
  }
}

/** Whether the stop was proven on the real venue. Null for a simulated stop or none. */
function qualificationSentence(name: string, stop: VenueOrderPolicy["stop"], framing: Framing): string | null {
  if (stop.mechanism === "emulated_bar_low" || stop.mechanism === "orders_disabled") {
    return null;
  }
  if (framing === "liveRun") {
    return stop.qualification === "unqualified"
      ? `That live stop hasn't been proven on ${name} yet.`
      : `Whether that live stop was proven on ${name} isn't known.`;
  }
  return stop.qualification === "unqualified"
    ? "That stop hasn't been proven on the real venue yet."
    : "Whether that stop was proven on the real venue isn't known.";
}

/**
 * What a run tick does for a position with no resting stop (`run.tick`'s
 * ensure-stop path), promising no more than the tick does. With `place_stop`
 * the tick places a new stop only when it can: the repair waits while exits
 * are held, leaves a bar the pack exits to that exit, and sends nothing (no
 * stop and no sell, only a critical alert) when the stop rule gives no price
 * and no stop was recorded at entry.
 */
function missingStopSentence(venue: string, name: string, action: MissingStopAction, framing: Framing): string | null {
  const sell = venue === PAPER_VENUE ? "a simulated market sell" : "a market sell";
  const position = framing === "liveRun" ? `a live position on ${name}` : "a position";
  switch (action) {
    case "placed_again": {
      const refuser = venue === PAPER_VENUE ? "the paper wallet" : name;
      return `If ${position} has no resting stop, Krellbot places a new one when it can, and sends ${sell} for the position if ${refuser} refuses it.`;
    }
    case "sold_at_market":
      return `If ${position} has no resting stop, Krellbot sends ${sell} for the position, because it can place a stop on ${name} only together with an entry.`;
    case "none":
      return null;
  }
}

function orderPolicyRow(venue: string): VenueOrderPolicy | undefined {
  return Object.prototype.hasOwnProperty.call(ORDER_POLICY_BY_VENUE, venue) ? ORDER_POLICY_BY_VENUE[venue] : undefined;
}

function orderPolicyText(venue: string, row: VenueOrderPolicy, framing: Framing): string {
  const name = formatVenueName(venue);
  return [
    orderTypesSentence(venue, name, row.entry, row.exit, framing),
    stopSentence(name, row.stop, framing),
    qualificationSentence(name, row.stop, framing),
    missingStopSentence(venue, name, row.missingStop, framing),
  ]
    .filter((sentence): sentence is string => sentence !== null)
    .join(" ");
}

/**
 * One venue's order policy in plain words, as its adapter carries it out:
 * what it sends for an entry and an exit, how the stop works and whether it
 * was proven, and what happens to a position with no resting stop. `paper`
 * is the paper wallet. Null for a venue the table does not name: nothing is
 * claimed about it. The tests read every row's copy through it; neither
 * `explainPack()` nor any screen uses it, because it also describes
 * adapters that no run reaches (they use `paperRunOrderPolicyText` and
 * `liveRunOrderPolicyText`).
 */
export function venueOrderPolicyText(venue: string): string | null {
  const row = orderPolicyRow(venue);
  return row === undefined ? null : orderPolicyText(venue, row, "adapter");
}

/** How every paper run fills its orders, whatever its venue: the paper wallet's line ("Paper runs: …"). */
export function paperRunOrderPolicyText(): string {
  return orderPolicyText(PAPER_VENUE, ORDER_POLICY_BY_VENUE[PAPER_VENUE], "adapter");
}

/**
 * What a live run on `venue` sends, with every sentence a statement about
 * that live run ("On a live run on Kraken, …"). Only a qualified live venue
 * (`QUALIFIED_LIVE_VENUES`) has one: a live tick builds no other venue's
 * adapter (`cli.venue_for_tick`), so every run on another venue is a paper
 * run and nothing is said about an adapter no run reaches. Null for any
 * other venue, and for a venue that takes no orders. It says nothing about
 * whether a live run can be armed.
 */
export function liveRunOrderPolicyText(venue: string): string | null {
  const qualified: readonly string[] = QUALIFIED_LIVE_VENUES;
  const row = orderPolicyRow(venue);
  if (!qualified.includes(venue) || row === undefined || (row.entry === "none" && row.exit === "none")) {
    return null;
  }
  return orderPolicyText(venue, row, "liveRun");
}

/** What paper runs and backtests assume about slippage when nothing sets another figure. */
export function simulatedSlippageText(): string {
  const bps = SIMULATED_SLIPPAGE_BPS;
  const percent = bpsAsPercent(bps) ?? `${bps / 100}%`;
  return (
    `Paper runs and backtests assume ${basisPointWords(bps)} (${percent}) of slippage: ` +
    `a simulated buy fills ${percent} above its price and a simulated sell ${percent} below it, ` +
    "where the price is the latest close in a paper run and the next bar's open in a backtest. " +
    `A simulated stop fills ${percent} below the stop, or below the bar's open when the bar opens under the stop. ` +
    // `venues/paper.py` rounds each buy, sell and stop fill price down (ROUND_DOWN) to the pair's price step.
    "A paper run then rounds each fill price down to the pair's price step. " +
    "A backtest can set its own figure. On a live run the venue sets the fill price."
  );
}

/** What a live run on one qualified live venue the pack names sends (`liveRunOrderPolicyText`). */
export type LiveRunOrderPolicyLine = { venue: string; text: string };

export type OrderPolicyExplanation = {
  /** How every paper run of the pack fills its orders, whatever its venue (`paperRunOrderPolicyText`). */
  paper: string;
  /**
   * What a live run sends, for each qualified live venue among the pack's
   * supported markets, once each, in pack order. Empty when the pack names
   * none.
   */
  liveRuns: LiveRunOrderPolicyLine[];
  /** What simulated fills assume. */
  slippage: string;
};

/**
 * The order policy beside a pack's explanation: how every paper run fills
 * its orders, what a live run sends on each qualified live venue among the
 * pack's supported markets (once each, in pack order), and the slippage
 * simulated fills assume. No other venue gets a line: a live tick builds no
 * other venue's adapter (`cli.venue_for_tick`), so every run there is a
 * paper run. Markets the explanation reports as unsupported get none either.
 */
export function orderPolicyExplanation(markets: MarketExplanation[]): OrderPolicyExplanation {
  const liveRuns: LiveRunOrderPolicyLine[] = [];
  for (const market of markets) {
    if (!market.supported || liveRuns.some((line) => line.venue === market.venue)) {
      continue;
    }
    const text = liveRunOrderPolicyText(market.venue);
    if (text !== null) {
      liveRuns.push({ venue: market.venue, text });
    }
  }
  return { paper: paperRunOrderPolicyText(), liveRuns, slippage: simulatedSlippageText() };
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
  let pack: Record<string, Json> = {};
  try {
    const value = JSON.parse(bytes) as Json;
    if (isRecord(value)) {
      pack = value;
      parsed = true;
    }
  } catch {
    parsed = false;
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
  const markets = describeMarkets(pack.markets);
  const allocation = isRecord(pack.risk)
    ? describeAllocation(pack.risk.max_account_pct)
    : { supported: false, text: `an unsupported risk block (${safelyStringify(pack.risk)})` };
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
    orderPolicy: orderPolicyExplanation(markets),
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

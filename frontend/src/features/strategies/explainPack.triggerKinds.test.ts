/**
 * Each condition leaf is an event or a state, said beside the rule where the
 * strategy is explained and in the Research trace's selected bar.
 *
 * - The pack schema (`src/krellbot/pack/schema.json`, `$defs.leaf`) is the
 *   list of operators a leaf may use. Every one of them must classify: a
 *   `crosses_*` is an event (true only on the closed bar where the left side
 *   moves across the right, `pack/evaluate._eval_leaf`), and a comparison is a
 *   state (true on every closed bar while it holds).
 * - The classification reuses M28.12's `operatorTrigger`; the condition
 *   sentences `conditionSentence` produces stay word for word.
 * - The kind is a new element: the "When it enters" and "When it exits" lists
 *   and the trace's outcome and operand text stay as they were.
 *
 * Plain JSX would need a .tsx file; the Accept path is this .ts file, so the
 * components are rendered with `createElement`.
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { cleanup, fireEvent, isInaccessible, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  TRIGGER_KIND_WORDS,
  conditionLeafTriggers,
  conditionSentence,
  explainPack,
  operatorTrigger,
  type ConditionExplanation,
} from "./explainPack";
import { StrategyExplanation } from "./StrategyExplanation";
import { ResearchView } from "../research/ResearchView";
import type { ResearchClient, StoredResult } from "../research/client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const SCHEMA_PATH = resolve(
  dirname(fileURLToPath(import.meta.url)),
  "../../../../src/krellbot/pack/schema.json",
);

/** The operators the pack schema lets a leaf use, read from the schema itself. */
function schemaOperators(): string[] {
  const schema = JSON.parse(readFileSync(SCHEMA_PATH, "utf8")) as {
    $defs: { leaf: { prefixItems: Array<{ enum?: unknown }> } };
  };
  const ops = schema.$defs.leaf.prefixItems[1].enum;
  if (!Array.isArray(ops) || ops.some((op) => typeof op !== "string")) {
    throw new Error("schema.json $defs.leaf.prefixItems[1] is no longer a list of operator names");
  }
  return ops as string[];
}

const EVENT_WORDS = "Event: true only on the bar where it crosses";
const STATE_WORDS = "State: true while it holds";

const basePack = {
  schema_version: 1,
  id: "trigger-kinds",
  version: "1.0.0",
  label: "Trigger kinds",
  author: "krellbot tests",
  timeframe: "1h",
  indicators: { sma20: { fn: "sma", src: "close", len: 20 } },
  entry: {
    all: [
      ["close", "crosses_above", "sma20"],
      { any: [["volume", ">=", 100], ["close", "<", 50]] },
    ],
  },
  exit: ["close", "crosses_below", "sma20"],
  risk: { max_account_pct: 25, stop: { type: "pct", pct: 5 } },
  markets: [{ venue: "kraken", pair: "SUIUSD" }],
};

function explained(pack: unknown) {
  return explainPack(JSON.stringify(pack), "rev-1");
}

function leafOf(condition: ConditionExplanation) {
  if (condition.kind !== "leaf") {
    throw new Error(`expected a leaf, got ${condition.kind}`);
  }
  return condition;
}

describe("every operator the pack schema allows is an event or a state", () => {
  it("reads the operator list from the schema", () => {
    // The six operators today. A seventh added to the schema must be
    // classified below before this file passes again.
    expect(schemaOperators()).toEqual([">", "<", ">=", "<=", "crosses_above", "crosses_below"]);
  });

  it("classifies crosses_* as an event and every other schema operator as a state", () => {
    for (const op of schemaOperators()) {
      const expected = op.startsWith("crosses_") ? "event" : "state";
      expect(operatorTrigger(op), `operator ${op}`).toBe(expected);
    }
  });

  it("puts that kind on the explained leaf for every schema operator", () => {
    for (const op of schemaOperators()) {
      const result = explained({ ...basePack, entry: ["close", op, "sma20"], exit: [10, op, "close"] });
      expect(leafOf(result.entry).trigger, `entry ${op}`).toBe(operatorTrigger(op));
      expect(leafOf(result.exit).trigger, `exit ${op}`).toBe(operatorTrigger(op));
    }
  });
});

describe("condition leaves carry their kind; sentences stay word for word", () => {
  it("classifies every leaf in nested groups, in rule order", () => {
    const result = explained(basePack);
    expect(conditionLeafTriggers(result.entry)).toEqual([
      { text: 'the close price crosses above the indicator "sma20"', trigger: "event" },
      { text: "the volume is at least 100", trigger: "state" },
      { text: "the close price is less than 50", trigger: "state" },
    ]);
    expect(conditionLeafTriggers(result.exit)).toEqual([
      { text: 'the close price crosses below the indicator "sma20"', trigger: "event" },
    ]);
  });

  it("leaves conditionSentence exactly as it was", () => {
    const result = explained(basePack);
    expect(conditionSentence(result.entry)).toBe(
      '(the close price crosses above the indicator "sma20") and ((the volume is at least 100) or (the close price is less than 50)).',
    );
    expect(conditionSentence(result.exit)).toBe('the close price crosses below the indicator "sma20".');
    const simple = explained({ ...basePack, entry: ["close", ">", "sma20"], exit: ["close", "<", "sma20"] });
    expect(conditionSentence(simple.entry)).toBe('the close price is greater than the indicator "sma20".');
    expect(conditionSentence(simple.exit)).toBe('the close price is less than the indicator "sma20".');
  });

  it("gives no kind to a leaf it cannot read", () => {
    const result = explained({
      ...basePack,
      entry: { all: [["close", "!=", "sma20"], ["close", "crosses_above", 5], ["close", ">"]] },
      exit: { none: [["close", "<", 1]] },
    });
    expect(conditionLeafTriggers(result.entry)).toEqual([
      { text: "the close price crosses above 5", trigger: "event" },
    ]);
    expect(conditionLeafTriggers(result.exit)).toEqual([]);
    expect(conditionLeafTriggers(explainPack("{not json", null).entry)).toEqual([]);
  });

  it("is deterministic", () => {
    const bytes = JSON.stringify(basePack);
    expect(explainPack(bytes, "rev-1")).toEqual(explainPack(bytes, "rev-1"));
    expect(conditionLeafTriggers(explainPack(bytes, "rev-1").entry)).toEqual(
      conditionLeafTriggers(explainPack(bytes, "rev-1").entry),
    );
  });
});

describe("the kinds in plain words", () => {
  it("says what an event and a state mean, with no performance claim", () => {
    expect(TRIGGER_KIND_WORDS).toEqual({ event: EVENT_WORDS, state: STATE_WORDS });
    for (const words of Object.values(TRIGGER_KIND_WORDS)) {
      expect(words).not.toMatch(/%|return|profit|win rate|hit rate|performance/i);
    }
  });
});

describe("StrategyExplanation shows each rule's kind", () => {
  it("lists every entry and exit leaf with its kind, beside the unchanged rule lists", () => {
    render(createElement(StrategyExplanation, { bytes: JSON.stringify(basePack), revisionId: "rev-1" }));
    const kinds = screen.getByTestId("strategy-explanation-trigger-kinds");
    const items = within(kinds).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual([
      `Entry: the close price crosses above the indicator "sma20" ${EVENT_WORDS}`,
      `Entry: the volume is at least 100 ${STATE_WORDS}`,
      `Entry: the close price is less than 50 ${STATE_WORDS}`,
      `Exit: the close price crosses below the indicator "sma20" ${EVENT_WORDS}`,
    ]);
    expect(items.map((li) => li.getAttribute("data-trigger"))).toEqual(["event", "state", "state", "event"]);
    expect(items.map((li) => li.getAttribute("data-side"))).toEqual(["entry", "entry", "entry", "exit"]);

    // Labelled, and inside the "When the rules fire" block.
    const labelId = kinds.getAttribute("aria-labelledby");
    expect(labelId).toBeTruthy();
    expect(document.getElementById(labelId ?? "")?.textContent).toBe("Each rule is an event or a state:");
    expect(screen.getByTestId("strategy-explanation-firing").contains(kinds)).toBe(true);

    // The rule lists are a new element away: their text is unchanged.
    expect(screen.getByTestId("strategy-explanation-exit").textContent).toBe(
      'the close price crosses below the indicator "sma20"',
    );
    for (const id of ["strategy-explanation-entry", "strategy-explanation-exit"]) {
      const list = screen.getByTestId(id);
      expect(list.contains(kinds)).toBe(false);
      expect(list.textContent).not.toMatch(/Event:|State:/);
    }
  });

  it("shows only the kinds it can read, and no list when there are none", () => {
    const { unmount } = render(
      createElement(StrategyExplanation, {
        bytes: JSON.stringify({ ...basePack, entry: ["close", ">", "sma20"], exit: ["close", "!=", 1] }),
        revisionId: "rev-2",
      }),
    );
    const items = within(screen.getByTestId("strategy-explanation-trigger-kinds")).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual([
      `Entry: the close price is greater than the indicator "sma20" ${STATE_WORDS}`,
    ]);
    unmount();

    render(
      createElement(StrategyExplanation, {
        bytes: JSON.stringify({ ...basePack, entry: ["close", "!=", 1], exit: ["close", "=", 1] }),
        revisionId: "rev-3",
      }),
    );
    expect(screen.queryByTestId("strategy-explanation-trigger-kinds")).toBeNull();
    expect(screen.getByTestId("strategy-explanation-firing")).toBeTruthy();
  });
});

describe("the Research trace shows each condition's kind on the selected bar", () => {
  const stored: StoredResult = {
    legacy_receipt: { pack_sha256: "a".repeat(64), fee_bps: 10, slippage_bps: 5, metrics: { trade_count: 0 } },
    trace: [
      {
        bar_ts: 1000,
        input: { ts_ms: 1000, open: 100, high: 101, low: 99, close: 100, volume: 1 },
        conditions: [
          {
            path: "entry.all[0]",
            outcome: true,
            operands: { left: "close", op: "crosses_above", right: "sma2", left_value: 100, right_value: 95 },
          },
          {
            path: "entry.all[1]",
            outcome: false,
            operands: { left: "volume", op: ">=", right: 5, left_value: 1, right_value: 5 },
          },
          { path: "exit", outcome: "unknown", operands: {} },
        ],
        target: { long: false, stop_price: null, reason: "flat" },
      },
    ],
  };

  function client(): ResearchClient {
    return {
      submitRun: vi.fn(),
      cancelJob: vi.fn(),
      getJob: vi.fn(),
      getResultDownload: vi.fn(),
      getResult: vi.fn().mockResolvedValue(stored),
      getFills: vi.fn().mockResolvedValue({ fills: {} }),
    };
  }

  it("names event or state under each rule and leaves outcomes and operands as they were", async () => {
    render(createElement(ResearchView, { client: client(), openedJob: { id: "job-kinds" } }));
    const scroll = await screen.findByTestId("research-trace-scroll");
    fireEvent.click(within(scroll).getByRole("button", { name: "1000" }));
    const detail = await screen.findByTestId("research-bar-detail");

    const rows = Array.from(detail.querySelectorAll(".kbot-research__condition"));
    expect(rows).toHaveLength(3);
    const kindOf = (row: Element) => row.querySelector(".kbot-research__condition-kind");
    expect(kindOf(rows[0])?.textContent).toBe(EVENT_WORDS);
    expect(kindOf(rows[0])?.getAttribute("data-trigger")).toBe("event");
    expect(kindOf(rows[1])?.textContent).toBe(STATE_WORDS);
    expect(kindOf(rows[1])?.getAttribute("data-trigger")).toBe("state");
    // Shown, not just present: not hidden, display:none or aria-hidden, here or above.
    for (const row of rows.slice(0, 2)) {
      const kind = kindOf(row);
      expect(kind).not.toBeNull();
      expect(isInaccessible(kind as Element)).toBe(false);
    }
    // A condition the trace cannot name an operator for gets no kind.
    expect(kindOf(rows[2])).toBeNull();

    // The kind is its own element: outcome tokens (J4.1) and operands stay.
    expect(
      Array.from(detail.querySelectorAll(".kbot-research__condition-outcome")).map((n) => n.textContent),
    ).toEqual(["true", "false", "unknown"]);
    expect(
      Array.from(detail.querySelectorAll(".kbot-research__condition-operands")).map((n) => n.textContent),
    ).toEqual(["close = 100 crosses_above sma2 = 95", "volume = 1 >= 5"]);
    for (const row of rows) {
      expect(row.querySelector(".kbot-research__condition-outcome")?.contains(kindOf(row))).toBe(false);
    }
  });
});

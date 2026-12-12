/**
 * Each venue's order policy, said in plain words where the strategy is
 * explained and beside a research result (KRELL-SIGNAL-20261010).
 *
 * `ORDER_POLICY_BY_VENUE` is a copy of two tables in
 * `src/krellbot/domain/capabilities.py`: `_ORDER_POLICY_BY_VENUE` (entry,
 * exit, what happens to a position with no resting stop, simulated slippage)
 * and `_MECHANISM_BY_VENUE` (the protective stop). The Python file is read
 * here, so a change on either side fails until the other follows.
 * `tests/test_order_policy_is_declared_per_venue.py` pins the Python tables
 * to what each adapter, the paper wallet and the research engine do.
 *
 * Each row describes a venue's live adapter, and `paper` the paper wallet
 * that every paper run uses whatever its venue. A live run reaches only the
 * qualified live venues, so a screen beside a person's own runs says what a
 * live run sends only for those (`liveRunOrderPolicyText`).
 *
 * Every receipt below is a synthetic fixture, never market performance.
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { formatVenueName } from "../../components/format/marketName";
import { QUALIFIED_LIVE_VENUES } from "../../markets/qualifiedLiveVenues";
import { RESEARCH_DEFAULT_SLIPPAGE_BPS } from "../research/client";
import { ResearchView, type ResearchClient, type StoredResult } from "../research/ResearchView";
import {
  ORDER_POLICY_BY_VENUE,
  SIMULATED_SLIPPAGE_BPS,
  bpsAsPercent,
  explainPack,
  liveRunOrderPolicyText,
  paperRunOrderPolicyText,
  simulatedSlippageText,
  venueOrderPolicyText,
  type VenueOrderPolicy,
} from "./explainPack";

afterEach(() => {
  cleanup();
});

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), "../../../..");

/** A repository file's text, with CRLF line endings (a Windows checkout) read as LF. */
function repoFile(path: string): string {
  return readFileSync(resolve(REPO, path), "utf8").replace(/\r\n/g, "\n");
}

const CAPABILITIES = repoFile("src/krellbot/domain/capabilities.py");

// ---- reading the Python tables ---------------------------------------------

type PyValue = string | number;

/** Module-level `NAME = "text"` and `NAME = 123` assignments. */
function pyConstants(source: string): Map<string, PyValue> {
  const found = new Map<string, PyValue>();
  for (const match of source.matchAll(/^([A-Z_][A-Z0-9_]*)\s*=\s*(?:"([^"]*)"|(\d[\d_]*))\s*$/gm)) {
    found.set(match[1], match[2] !== undefined ? match[2] : Number(match[3].replaceAll("_", "")));
  }
  return found;
}

/** The field names of a dataclass, in order. */
function pyFields(source: string, className: string): string[] {
  const start = source.indexOf(`\nclass ${className}:`);
  expect(start, `class ${className} is in capabilities.py`).toBeGreaterThan(0);
  const body = source.slice(start).split("\n").slice(2);
  const fields: string[] = [];
  for (const line of body) {
    if (/^\S/.test(line)) break;
    const field = /^ {4}([a-z_]+): /.exec(line);
    if (field) fields.push(field[1]);
  }
  return fields;
}

/** Each `ctor(...)` call of the dict `name`, as its argument tokens. */
function pyTable(source: string, name: string, ctor: string): string[][] {
  const header = `\n${name}: dict[str, ${ctor}] = {\n`;
  const start = source.indexOf(header);
  expect(start, `${name} is in capabilities.py`).toBeGreaterThan(0);
  const end = source.indexOf("\n}\n", start);
  const block = source
    .slice(start + header.length, end)
    .split("\n")
    .map((line) => line.replace(/#.*$/, ""))
    .join(" ");
  const calls = [...block.matchAll(new RegExp(`\\b${ctor}\\(([^()]*)\\)`, "g"))];
  // Every call was read: none was skipped by the pattern.
  expect(calls.length).toBe(block.split(`${ctor}(`).length - 1);
  return calls.map((call) =>
    call[1]
      .split(",")
      .map((token) => token.trim())
      .filter((token) => token.length > 0),
  );
}

function pyValue(token: string, constants: Map<string, PyValue>): PyValue {
  const quoted = /^"([^"]*)"$/.exec(token);
  if (quoted) return quoted[1];
  if (/^\d[\d_]*$/.test(token)) return Number(token.replaceAll("_", ""));
  const value = constants.get(token);
  if (value === undefined) throw new Error(`capabilities.py: cannot read ${token}`);
  return value;
}

/** Positional arguments, then keyword arguments, resolved. */
function pyCall(tokens: string[], constants: Map<string, PyValue>): { args: PyValue[]; kwargs: Map<string, PyValue> } {
  const args: PyValue[] = [];
  const kwargs = new Map<string, PyValue>();
  for (const token of tokens) {
    const keyword = /^([a-z_]+)=(.+)$/.exec(token);
    if (keyword) {
      kwargs.set(keyword[1], pyValue(keyword[2], constants));
    } else {
      expect(kwargs.size, "a positional argument after a keyword one").toBe(0);
      args.push(pyValue(token, constants));
    }
  }
  return { args, kwargs };
}

function pythonOrderPolicies(): Record<string, VenueOrderPolicy> {
  const constants = pyConstants(CAPABILITIES);
  expect(pyFields(CAPABILITIES, "ProtectiveStopMechanism")).toEqual([
    "venue",
    "mechanism",
    "qualification",
    "limit_buffer_bps",
    "expiry_seconds",
  ]);
  expect(pyFields(CAPABILITIES, "OrderPolicy")).toEqual([
    "venue",
    "entry",
    "exit",
    "missing_stop",
    "simulated_slippage_bps",
  ]);

  const stops = new Map<string, VenueOrderPolicy["stop"]>();
  for (const tokens of pyTable(CAPABILITIES, "_MECHANISM_BY_VENUE", "ProtectiveStopMechanism")) {
    const { args, kwargs } = pyCall(tokens, constants);
    expect(args).toHaveLength(2);
    expect([...kwargs.keys()].every((key) => ["qualification", "limit_buffer_bps", "expiry_seconds"].includes(key))).toBe(
      true,
    );
    const [venue, mechanism] = args as [string, VenueOrderPolicy["stop"]["mechanism"]];
    expect(stops.has(venue), `${venue} has one mechanism`).toBe(false);
    stops.set(venue, {
      mechanism,
      qualification: String(kwargs.get("qualification") ?? constants.get("QUALIFICATION_UNQUALIFIED")),
      limitBufferBps: (kwargs.get("limit_buffer_bps") as number | undefined) ?? null,
      expirySeconds: (kwargs.get("expiry_seconds") as number | undefined) ?? null,
    });
  }

  const policies: Record<string, VenueOrderPolicy> = {};
  for (const tokens of pyTable(CAPABILITIES, "_ORDER_POLICY_BY_VENUE", "OrderPolicy")) {
    const { args, kwargs } = pyCall(tokens, constants);
    expect(args).toHaveLength(4);
    expect([...kwargs.keys()].every((key) => key === "simulated_slippage_bps")).toBe(true);
    const [venue, entry, exit, missingStop] = args as [
      string,
      VenueOrderPolicy["entry"],
      VenueOrderPolicy["exit"],
      VenueOrderPolicy["missingStop"],
    ];
    expect(venue in policies, `${venue} has one order policy`).toBe(false);
    const stop = stops.get(venue);
    expect(stop, `${venue} has a protective stop mechanism`).toBeDefined();
    policies[venue] = {
      entry,
      exit,
      stop: stop as VenueOrderPolicy["stop"],
      missingStop,
      simulatedSlippageBps: Number(kwargs.get("simulated_slippage_bps") ?? constants.get("SIMULATED_SLIPPAGE_BPS")),
    };
  }
  expect(Object.keys(policies).sort()).toEqual([...stops.keys()].sort());
  return policies;
}

/** The venues a pack may name (`src/krellbot/pack/schema.json`). */
function schemaVenues(): string[] {
  const schema = JSON.parse(repoFile("src/krellbot/pack/schema.json")) as {
    $defs: { market: { properties: { venue: { enum: string[] } } } };
  };
  return schema.$defs.market.properties.venue.enum;
}

// ---- the copy people read ---------------------------------------------------

const KRAKEN =
  "Kraken: every entry is a market buy and every exit a market sell, with no limit price. The buy order carries the stop: once the price falls to it, Kraken submits a market sell. That stop hasn't been proven on the real venue yet. If a position has no resting stop, Krellbot places a new one when it can, and sends a market sell for the position if Kraken refuses it.";
const COINBASE =
  "Coinbase: every entry is a market buy and every exit a market sell, with no limit price. After the buy, Krellbot sends a stop-limit sell that waits at the stop with its limit 0.5% under it, so a fast fall can pass the limit unfilled. That stop hasn't been proven on the real venue yet. If a position has no resting stop, Krellbot places a new one when it can, and sends a market sell for the position if Coinbase refuses it.";
const BINANCE =
  "Binance: every entry is a market buy and every exit a market sell, with no limit price. After the buy, Krellbot sends a stop-limit sell that waits at the stop with its limit 0.5% under it, so a fast fall can pass the limit unfilled. That stop hasn't been proven on the real venue yet. If a position has no resting stop, Krellbot sends a market sell for the position, because it can place a stop on Binance only together with an entry.";
const GATE =
  "Gate: every entry is a market buy and every exit a market sell, with no limit price. After the buy, Krellbot sends a trigger order that waits at the stop and then places a limit sell 0.5% under the stop, so a fast fall can pass the limit unfilled. The trigger expires after 30 days. That stop hasn't been proven on the real venue yet. If a position has no resting stop, Krellbot sends a market sell for the position, because it can place a stop on Gate only together with an entry.";
const HTX =
  "HTX: every entry is a market buy and every exit a market sell, with no limit price. After the buy, Krellbot sends a trigger order that waits at the stop and then submits a market sell. That stop hasn't been proven on the real venue yet. If a position has no resting stop, Krellbot sends a market sell for the position, because it can place a stop on HTX only together with an entry.";
const PIONEX =
  "Pionex: every entry is a market buy and every exit a market sell, with no limit price. After the buy, Krellbot's stop on Pionex is a plain limit sell 0.5% under the stop price, not a stop order, and a limit sell under the market price can fill straight away. That stop hasn't been proven on the real venue yet. If a position has no resting stop, Krellbot sends a market sell for the position, because it can place a stop on Pionex only together with an entry.";
const BITGET = "Bitget takes no orders from Krellbot: no entry, exit or stop is sent there.";
const BINGX = "BingX takes no orders from Krellbot: no entry, exit or stop is sent there.";
const PAPER =
  "Paper runs: every entry is a simulated market buy and every exit a simulated market sell, with no limit price. The stop is simulated: it fills when a price bar's low reaches the stop. If a position has no resting stop, Krellbot places a new one when it can, and sends a simulated market sell for the position if the paper wallet refuses it.";
const SLIPPAGE =
  "Paper runs and backtests assume 5 basis points (0.05%) of slippage: a simulated buy fills 0.05% above its price and a simulated sell 0.05% below it, where the price is the latest close in a paper run and the next bar's open in a backtest. A simulated stop fills 0.05% below the stop, or below the bar's open when the bar opens under the stop. A paper run then rounds each fill price down to the pair's price step. A backtest can set its own figure. On a live run the venue sets the fill price.";

// What a live run sends, said only for a venue a live run reaches.
const LIVE_KRAKEN =
  "On a live run on Kraken, every entry is a market buy and every exit a market sell, with no limit price. Each live buy order carries the stop: once the price falls to it, Kraken submits a market sell. That live stop hasn't been proven on Kraken yet. If a live position on Kraken has no resting stop, Krellbot places a new one when it can, and sends a market sell for the position if Kraken refuses it.";
const LIVE_COINBASE =
  "On a live run on Coinbase, every entry is a market buy and every exit a market sell, with no limit price. After each live buy, Krellbot sends Coinbase a stop-limit sell that waits at the stop with its limit 0.5% under it, so a fast fall can pass the limit unfilled. That live stop hasn't been proven on Coinbase yet. If a live position on Coinbase has no resting stop, Krellbot places a new one when it can, and sends a market sell for the position if Coinbase refuses it.";

const BACKTEST_ORDERS =
  "Every entry in this backtest was a simulated market buy, and every exit the strategy signalled a simulated market sell, at the next bar's open, with no limit price.";
const NO_SLIPPAGE =
  "Each of those buys and sells filled at that open, with no slippage. A stop filled on the bar whose low reached it, at the stop, or at that bar's open when the bar opened under the stop.";
const UNREADABLE_SLIPPAGE = "The slippage this backtest assumed can't be read from its receipt.";
const LIVE_FILLS = "On a live run the venue sets the fill price.";

// Release-wide claims a screen may make only through `frontend/src/release/`
// (tests/test_release_copy_follows_the_live_flag.py scans every source file).
const RELEASE_CLAIMS = [
  /(?<![\w-])paper[- ]only(?![\w-])/i,
  /\bthis release\b/i,
  /\blive trading unavailable\b/i,
  /\blive trading (?:is |stays )?(?:disabled|off)\b/i,
];

describe("the order policy copy follows the engine's table", () => {
  it("is the table in capabilities.py, venue by venue", () => {
    const python = pythonOrderPolicies();
    expect(Object.keys(python).length).toBeGreaterThanOrEqual(25);
    expect(ORDER_POLICY_BY_VENUE).toEqual(python);
  });

  it("names every venue a pack may trade, and the paper wallet", () => {
    expect(Object.keys(ORDER_POLICY_BY_VENUE).sort()).toEqual([...schemaVenues(), "paper"].sort());
  });

  it("assumes the slippage the engine declares, which is the Research default", () => {
    const declared = pyConstants(CAPABILITIES).get("SIMULATED_SLIPPAGE_BPS");
    expect(declared).toBe(5);
    expect(SIMULATED_SLIPPAGE_BPS).toBe(declared);
    expect(RESEARCH_DEFAULT_SLIPPAGE_BPS).toBe(declared);
  });
});

describe("order policy sentences", () => {
  it("says what each kind of venue receives for an entry, an exit and a stop", () => {
    expect(venueOrderPolicyText("kraken")).toBe(KRAKEN);
    expect(venueOrderPolicyText("coinbase")).toBe(COINBASE);
    expect(venueOrderPolicyText("binance")).toBe(BINANCE);
    expect(venueOrderPolicyText("gate")).toBe(GATE);
    expect(venueOrderPolicyText("htx")).toBe(HTX);
    expect(venueOrderPolicyText("pionex")).toBe(PIONEX);
    expect(venueOrderPolicyText("bitget")).toBe(BITGET);
    expect(venueOrderPolicyText("bingx")).toBe(BINGX);
    expect(venueOrderPolicyText("paper")).toBe(PAPER);
  });

  it("says nothing for a venue the table does not name", () => {
    expect(venueOrderPolicyText("nonesuch")).toBeNull();
    expect(venueOrderPolicyText("Kraken")).toBeNull();
  });

  it("states the simulated slippage in basis points and as a percentage", () => {
    expect(simulatedSlippageText()).toBe(SLIPPAGE);
    expect(bpsAsPercent(5)).toBe("0.05%");
    expect(bpsAsPercent(50)).toBe("0.5%");
    expect(bpsAsPercent(20)).toBe("0.2%");
    expect(bpsAsPercent(150)).toBe("1.5%");
    expect(bpsAsPercent(100)).toBe("1%");
    expect(bpsAsPercent(0)).toBe("0%");
    expect(bpsAsPercent(-1)).toBeNull();
    expect(bpsAsPercent(2.5)).toBeNull();
  });

  it("never calls a market order a limit order or a sale certain, never hides a market sell, and makes no release claim", () => {
    for (const [venue, policy] of Object.entries(ORDER_POLICY_BY_VENUE)) {
      const text = venueOrderPolicyText(venue) ?? "";
      // The venue is named the way the workstation names it everywhere.
      const name = venue === "paper" ? "Paper runs" : formatVenueName(venue);
      expect(text.startsWith(policy.entry === "none" ? `${name} takes no orders` : `${name}: `)).toBe(true);
      if (policy.entry === "market") {
        expect(text).toContain("every entry is a");
        expect(text).toContain("with no limit price");
      } else {
        expect(text).toContain("takes no orders from Krellbot");
      }
      expect(text.includes("market sell for the position")).toBe(policy.missingStop !== "none");
      // A stop submits a sell; it does not promise the sale. Krellbot's tests
      // show what it sends, not which order types a venue offers.
      expect(text).not.toMatch(/\bsells? (?:the position )?at market\b/);
      expect(text).not.toMatch(/\bhas no stop order\b/);
      for (const claim of RELEASE_CLAIMS) {
        expect(text).not.toMatch(claim);
      }
    }
    for (const claim of RELEASE_CLAIMS) {
      expect(simulatedSlippageText()).not.toMatch(claim);
    }
  });
});

describe("what a live run sends, said only for a venue a live run reaches", () => {
  it("says what a live run on Kraken and on Coinbase sends", () => {
    expect(liveRunOrderPolicyText("kraken")).toBe(LIVE_KRAKEN);
    expect(liveRunOrderPolicyText("coinbase")).toBe(LIVE_COINBASE);
  });

  it("makes every sentence a statement about a live run on that venue, never the person's simulated run", () => {
    expect(QUALIFIED_LIVE_VENUES.length).toBeGreaterThan(0);
    for (const venue of QUALIFIED_LIVE_VENUES) {
      const text = liveRunOrderPolicyText(venue) ?? "";
      const name = formatVenueName(venue);
      expect(text.startsWith(`On a live run on ${name}, `)).toBe(true);
      const sentences = text.split(/(?<=\.)\s+/);
      expect(sentences.length).toBeGreaterThanOrEqual(4);
      for (const sentence of sentences) {
        expect(sentence).toMatch(/\blive\b/);
        expect(sentence).toContain(name);
      }
      expect(text).not.toMatch(/\b(?:simulated|paper)\b/i);
      for (const claim of RELEASE_CLAIMS) {
        expect(text).not.toMatch(claim);
      }
    }
  });

  it("says nothing about a venue no live run reaches, or one the table does not name", () => {
    const qualified: readonly string[] = QUALIFIED_LIVE_VENUES;
    const unreached = Object.keys(ORDER_POLICY_BY_VENUE).filter((venue) => !qualified.includes(venue));
    expect(unreached).toEqual(expect.arrayContaining(["paper", "bybit", "binance", "gate", "pionex", "bitget"]));
    for (const venue of [...unreached, "nonesuch", "Kraken", ""]) {
      expect(liveRunOrderPolicyText(venue), venue).toBeNull();
    }
  });

  it("says how every paper run fills its orders, whatever its venue", () => {
    expect(paperRunOrderPolicyText()).toBe(PAPER);
    expect(paperRunOrderPolicyText()).toBe(venueOrderPolicyText("paper"));
  });
});

const packBase = {
  schema_version: 1,
  id: "order-policy",
  version: "1.0.0",
  label: "Order policy",
  timeframe: "1h",
  indicators: { sma20: { fn: "sma", src: "close", len: 20 } },
  entry: ["close", ">", "sma20"],
  exit: ["close", "<", "sma20"],
  risk: { max_account_pct: 25, stop: { type: "pct", pct: 5 } },
};

function packBytes(markets: unknown): string {
  return JSON.stringify({ ...packBase, markets });
}

describe("explainPack carries the order policy of the pack's runs", () => {
  it("gives the paper runs, what a live run sends on each qualified live venue once in pack order, and the slippage", () => {
    const result = explainPack(
      packBytes([
        { venue: "binance", pair: "BTCUSDT" },
        { venue: "coinbase", pair: "BTC-USD" },
        { venue: "bybit", pair: "BTCUSDT" },
        { venue: "kraken", pair: "SUIUSD" },
        { venue: "coinbase", pair: "ETH-USD" },
        { venue: "bitget", pair: "BTCUSDT" },
        { venue: "kraken", pair: "XBTUSD" },
      ]),
      "rev-1",
    );
    expect(result.orderPolicy).toEqual({
      paper: PAPER,
      liveRuns: [
        { venue: "coinbase", text: LIVE_COINBASE },
        { venue: "kraken", text: LIVE_KRAKEN },
      ],
      slippage: SLIPPAGE,
    });
    const reversed = explainPack(
      packBytes([
        { venue: "kraken", pair: "SUIUSD" },
        { venue: "coinbase", pair: "BTC-USD" },
      ]),
      "rev-1",
    );
    expect(reversed.orderPolicy?.liveRuns.map((line) => line.venue)).toEqual(["kraken", "coinbase"]);
  });

  it("gives Binance, Bybit and Bitget no line, and still says how paper runs fill", () => {
    const result = explainPack(
      packBytes([
        { venue: "binance", pair: "BTCUSDT" },
        { venue: "bybit", pair: "BTCUSDT" },
        { venue: "bitget", pair: "BTCUSDT" },
      ]),
      "rev-1",
    );
    expect(result.orderPolicy).toEqual({ paper: PAPER, liveRuns: [], slippage: SLIPPAGE });
  });

  it("states nothing about a market it cannot read, and still says how paper runs fill", () => {
    const result = explainPack(
      packBytes([
        { venue: "nonesuch", pair: "BTCUSDT" },
        { venue: "kraken", pair: "not a pair" },
        "kraken",
      ]),
      "rev-1",
    );
    expect(result.orderPolicy).toEqual({ paper: PAPER, liveRuns: [], slippage: SLIPPAGE });
    expect(explainPack("{not json", null).orderPolicy).toEqual({ paper: PAPER, liveRuns: [], slippage: SLIPPAGE });
  });

  it("names no venue a live run cannot reach, whichever venues the pack names", () => {
    const venues = schemaVenues();
    const qualified: readonly string[] = QUALIFIED_LIVE_VENUES;
    const result = explainPack(packBytes(venues.map((venue) => ({ venue, pair: "BTCUSDT" }))), "rev-1");
    const policy = result.orderPolicy;
    expect(policy?.paper).toBe(PAPER);
    expect(policy?.liveRuns.map((line) => line.venue)).toEqual(venues.filter((venue) => qualified.includes(venue)));
    expect(policy?.liveRuns.map((line) => line.venue).sort()).toEqual([...qualified].sort());
    for (const line of policy?.liveRuns ?? []) {
      expect(line.text).toBe(liveRunOrderPolicyText(line.venue));
    }
    const said = [policy?.paper, ...(policy?.liveRuns ?? []).map((line) => line.text), policy?.slippage].join(" ");
    for (const venue of venues.filter((venue) => !qualified.includes(venue))) {
      expect(said, venue).not.toContain(formatVenueName(venue));
    }
  });

  it("leaves the rest of the explanation as it was", () => {
    const result = explainPack(packBytes([{ venue: "kraken", pair: "SUIUSD" }]), "rev-1");
    expect(result.markets.map((market) => market.text)).toEqual(["kraken: SUIUSD"]);
    expect(result.stop.semantics).toHaveLength(3);
    expect(result.hasUnknowns).toBe(false);
  });
});

// ---- the Research receipt --------------------------------------------------

function receiptWith(overrides: Record<string, unknown>): Record<string, unknown> {
  return {
    engine_version: "0.9.5",
    pack_sha256: "abc",
    data_manifest_sha256: "feedface",
    venue: "binance",
    pair: "BTCUSDT",
    tf: "1h",
    from: "1970-01-01",
    to: "1970-01-01",
    fee_bps: 10,
    slippage_bps: 5,
    slippage_mult: 1.0,
    metrics: { total_return_pct: 0, trade_count: 0 },
    equity_curve: [0, 0],
    ...overrides,
  };
}

function clientFor(receipt: Record<string, unknown>): ResearchClient {
  const stored: StoredResult = { legacy_receipt: receipt, trace: [] };
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-orders", state: "running" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(stored),
    getJob: vi.fn().mockResolvedValue({ id: "job-orders", state: "succeeded" }),
    getResultDownload: vi.fn().mockResolvedValue(new Response("{}")),
  };
}

async function showResult(receipt: Record<string, unknown>): Promise<HTMLElement> {
  render(createElement(ResearchView, { client: clientFor(receipt) }));
  fireEvent.change(screen.getByLabelText(/dataset path/i), { target: { value: "fixtures/synthetic.csv" } });
  fireEvent.change(screen.getByLabelText(/fee basis points/i), { target: { value: "10" } });
  fireEvent.change(screen.getByLabelText(/^from$/i), { target: { value: "0" } });
  fireEvent.change(screen.getByLabelText(/^to$/i), { target: { value: "1000" } });
  fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
  await screen.findByTestId("research-result");
  return screen.getByTestId("research-orders");
}

function follows(earlier: HTMLElement, later: HTMLElement): boolean {
  return (earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
}

describe("the Research receipt shows the order policy", () => {
  it("says how the backtest filled its orders, with the receipt's slippage, and how every paper run fills them", async () => {
    const panel = await showResult(receiptWith({}));
    expect(panel.getAttribute("aria-labelledby")).toBe("kbot-research-orders-title");
    expect(screen.getByRole("heading", { name: "Orders" })).toBeDefined();
    const backtest = screen.getByTestId("research-orders-backtest");
    expect(backtest.textContent).toBe(
      `${BACKTEST_ORDERS} Each buy filled 0.05% above that open and each of those sells 0.05% below it: 5 basis points of slippage. A stop filled on the bar whose low reached it, 0.05% below the stop, or 0.05% below that bar's open when the bar opened under the stop. ${LIVE_FILLS}`,
    );
    const paper = screen.getByTestId("research-orders-paper");
    expect(paper.textContent).toBe(PAPER);
    expect(follows(backtest, paper)).toBe(true);
    // The panel follows the costs it explains.
    expect(follows(screen.getByTestId("research-costs"), panel)).toBe(true);
  });

  it("uses the slippage the run set, not the default", async () => {
    await showResult(receiptWith({ venue: "kraken", slippage_bps: 20 }));
    expect(screen.getByTestId("research-orders-backtest").textContent).toBe(
      `${BACKTEST_ORDERS} Each buy filled 0.2% above that open and each of those sells 0.2% below it: 20 basis points of slippage. A stop filled on the bar whose low reached it, 0.2% below the stop, or 0.2% below that bar's open when the bar opened under the stop. ${LIVE_FILLS}`,
    );
  });

  it("adds what a live run sends on a venue a live run reaches, after the paper-run line", async () => {
    for (const [venue, line] of [
      ["kraken", LIVE_KRAKEN],
      ["coinbase", LIVE_COINBASE],
    ] as const) {
      cleanup();
      await showResult(receiptWith({ venue }));
      const paper = screen.getByTestId("research-orders-paper");
      expect(paper.textContent).toBe(PAPER);
      const live = screen.getByTestId("research-orders-venue");
      expect(live.textContent).toBe(line);
      expect(live.textContent?.startsWith(`On a live run on ${formatVenueName(venue)}, `)).toBe(true);
      expect(follows(paper, live)).toBe(true);
    }
  });

  it("states nothing about the adapter of a venue no run reaches: a backtest there is paper", async () => {
    for (const venue of ["bybit", "binance", "gate", "bitget"]) {
      cleanup();
      const panel = await showResult(receiptWith({ venue }));
      expect(screen.getByTestId("research-orders-paper").textContent).toBe(PAPER);
      expect(screen.queryByTestId("research-orders-venue")).toBeNull();
      expect(panel.textContent ?? "").not.toContain(formatVenueName(venue));
    }
  });

  it("says a run with no slippage filled at the open", async () => {
    await showResult(receiptWith({ slippage_bps: 0 }));
    expect(screen.getByTestId("research-orders-backtest").textContent).toBe(
      `${BACKTEST_ORDERS} ${NO_SLIPPAGE} ${LIVE_FILLS}`,
    );
  });

  it("says a run whose slippage multiplier is 0 filled at the open", async () => {
    await showResult(receiptWith({ slippage_bps: 5, slippage_mult: 0 }));
    expect(screen.getByTestId("research-orders-backtest").textContent).toBe(
      `${BACKTEST_ORDERS} ${NO_SLIPPAGE} ${LIVE_FILLS}`,
    );
  });

  it("names the slippage multiplier when the run used one, without saying which way it moved a fill", async () => {
    // `api/jobs.py` takes any finite multiplier, a negative one included.
    for (const mult of [2, -1]) {
      cleanup();
      await showResult(receiptWith({ slippage_bps: 5, slippage_mult: mult }));
      expect(screen.getByTestId("research-orders-backtest").textContent).toBe(
        `${BACKTEST_ORDERS} Each fill's slippage was 5 basis points times this run's slippage multiplier of ${mult}. A stop filled on the bar whose low reached it, at the stop, or at that bar's open when the bar opened under the stop, moved by the same slippage. ${LIVE_FILLS}`,
      );
    }
  });

  it("states a negative slippage figure without saying which way it moved a fill", async () => {
    // `api/jobs.py` checks only that slippage_bps is an int.
    await showResult(receiptWith({ slippage_bps: -5, slippage_mult: 1 }));
    expect(screen.getByTestId("research-orders-backtest").textContent).toBe(
      `${BACKTEST_ORDERS} Each fill's slippage was -5 basis points. A stop filled on the bar whose low reached it, at the stop, or at that bar's open when the bar opened under the stop, moved by the same slippage. ${LIVE_FILLS}`,
    );
  });

  it("claims no figure or venue the receipt does not carry", async () => {
    await showResult(receiptWith({ slippage_bps: "five", venue: undefined }));
    expect(screen.getByTestId("research-orders-backtest").textContent).toBe(
      `${BACKTEST_ORDERS} ${UNREADABLE_SLIPPAGE} ${LIVE_FILLS}`,
    );
    expect(screen.getByTestId("research-orders-paper").textContent).toBe(PAPER);
    expect(screen.queryByTestId("research-orders-venue")).toBeNull();
    cleanup();
    await showResult(receiptWith({ slippage_mult: "2" }));
    expect(screen.getByTestId("research-orders-backtest").textContent).toBe(
      `${BACKTEST_ORDERS} ${UNREADABLE_SLIPPAGE} ${LIVE_FILLS}`,
    );
    for (const venue of ["nonesuch", "Kraken", 7]) {
      cleanup();
      await showResult(receiptWith({ venue }));
      expect(screen.getByTestId("research-orders-paper").textContent).toBe(PAPER);
      expect(screen.queryByTestId("research-orders-venue")).toBeNull();
    }
  });

  it("makes no release claim, whatever the receipt's venue", async () => {
    for (const venue of ["kraken", "coinbase", "bybit", "nonesuch"]) {
      cleanup();
      const panel = await showResult(receiptWith({ venue }));
      for (const claim of RELEASE_CLAIMS) {
        expect(panel.textContent ?? "").not.toMatch(claim);
      }
    }
  });
});

/**
 * Every screen names venues, and markets, from the engine's venue capability
 * matrix, and no screen keeps a map of names of its own (M46.H1).
 *
 * The reader, `venueDisplayName` in `api/venueNames.ts`:
 * - once the matrix is read, gives the name the engine serves for the venue
 *   (`display_name`), and claims none for a venue the matrix does not list;
 * - for a venue the matrix lists with no name (an engine older than the
 *   field, or one with no name for it), gives this build's name;
 * - before the read and when the read fails, gives this build's name, and
 *   this build's names are the engine's (read here from its registry);
 * - never throws. `marketDisplayName` names a market the same way, and is
 *   exactly `formatMarket` until the matrix is read.
 *
 * A screen renders again when the read arrives, fails or is forgotten:
 * rendered here for the screens that are cheap to render, and, for every
 * component in the workstation, checked from its syntax tree: a component
 * whose render names a venue through the reader (directly, through a helper,
 * or through another module's helper) calls `useVenueMatrixRead()` in its
 * own body. No screen calls `formatVenueName` or `formatMarket`, and a source
 * scan finds no copy of a venue's name outside the build's one copy
 * (`components/format/marketName.ts`).
 *
 * Fake fetch only: no network, no keys, no orders.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement, type JSX } from "react";
import { parseSync } from "vite";
import { afterEach, describe, expect, it, vi } from "vitest";
import { formatMarket } from "../components/format/marketName";
import { ConfirmCard } from "../features/krell/ConfirmCard";
import { ToolResultCard, ToolSteps } from "../features/krell/ToolResultCard";
import { confirmTitle, doneLine } from "../features/krell/toolPhrases";
import { LivePreflight } from "../features/deployments/LivePreflight";
import type { OperationsClient, OperationsViewModel } from "../features/operations/client";
import { OperationsView } from "../features/operations/OperationsView";
import { paperCommandLine } from "../features/operations/paperCommandLine";
import type { FleetArmedDeployment, PaperArmDraftSummary, PaperClient } from "../features/paper/client";
import { StatusPanel } from "../features/paper/StatusPanel";
import { RunsList, WatchRunFacts, type WatchRunFactsProps } from "../features/run-guided/GuidedWatch";
import { marketText, strategyDescription } from "../features/run-guided/guidedSteps";
import { ArmedRevisionView } from "../features/strategies/ArmedRevisionView";
import { OwnedStrategyForm } from "../features/strategies/OwnedStrategyForm";
import { VENUES, seedOwnedStrategyForm } from "../features/strategies/ownedStrategy";
import {
  adaptVenueCapabilityMatrix,
  forgetVenueCapabilityMatrix,
  loadVenueCapabilityMatrix,
  qualifiedLiveVenues,
  venueCapabilityMatrixRead,
} from "../markets/qualifiedLiveVenues";
import * as reader from "./venueNames";
import { marketDisplayName, useVenueMatrixRead, venueDisplayName, venueNameOrId } from "./venueNames";

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const REPO = resolve(SRC, "../..");

/** Reading every source file of the workstation takes a second or two on a busy machine. */
const SOURCE_READ_MS = 30_000;

/** The reader's functions that give a venue's name (`useVenueMatrixRead` subscribes; it names nothing). */
const READER_NAMING = ["venueDisplayName", "venueNameOrId", "marketDisplayName"] as const;

afterEach(() => {
  cleanup();
  forgetVenueCapabilityMatrix();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// ---- fixtures ------------------------------------------------------------------

type Fields = Record<string, unknown>;

/** One record as the engine serves it; `name` undefined leaves `display_name` out, as an older engine does. */
function record(venue: string, name?: string | null, qualified = venue === "kraken" || venue === "coinbase"): Fields {
  return {
    venue,
    ...(name === undefined ? {} : { display_name: name }),
    region: "global endpoint only",
    paper: true,
    live: { qualified, paper_only: !qualified },
    public_data: { scheduled: true, host: `api.${venue}.example` },
    research: { batch: qualified, load_candles: true },
    keys: { web_onboarding: qualified },
    preflight: { supported: qualified, web_live_arm: qualified },
    stop: {
      capability: "unsupported",
      mechanism: "orders_disabled",
      qualification: "unqualified",
      limit_buffer_bps: null,
      expiry_seconds: null,
    },
  };
}

function body(...records: unknown[]) {
  return { schema_version: "1", venues: records };
}

function answering(payload: unknown, status = 200): typeof fetch {
  return vi.fn(async () => new Response(JSON.stringify(payload), { status })) as unknown as typeof fetch;
}

async function engineServes(payload: unknown, status = 200): Promise<void> {
  await act(async () => {
    await loadVenueCapabilityMatrix(answering(payload, status));
  });
}

/** The engine's one registry of names, read from its source. */
function engineNames(): Map<string, string> {
  const source = readFileSync(resolve(REPO, "src/krellbot/application/venue_display_names.py"), "utf8");
  const names = new Map<string, string>();
  for (const match of source.matchAll(/^\s+"([a-z0-9]+)": "([^"]+)",$/gm)) {
    names.set(match[1], match[2]);
  }
  return names;
}

/** Every venue the engine names, each with its own name, as the engine would serve them. */
function engineMatrix(rename: Record<string, string> = {}) {
  return body(...[...engineNames()].map(([venue, name]) => record(venue, rename[venue] ?? name)));
}

// ---- the reader ----------------------------------------------------------------

describe("a venue's name comes from the engine's matrix", () => {
  it("reads the engine's registry of names, which names every venue the workstation trades", () => {
    const names = engineNames();
    expect(names.size).toBeGreaterThanOrEqual(VENUES.length);
    for (const venue of VENUES) {
      expect(names.get(venue), venue).toMatch(/\S/);
    }
  });

  it("before the matrix is read, names each venue as this build does, which is as the engine does", () => {
    expect(venueCapabilityMatrixRead()).toEqual({ state: "unread" });
    for (const [venue, name] of engineNames()) {
      expect(venueDisplayName(venue)).toBe(name);
      expect(venueNameOrId(venue)).toBe(name);
    }
    expect(venueDisplayName("examplex")).toBeNull();
    expect(venueNameOrId("examplex")).toBe("examplex");
  });

  it("once the matrix is read, names each venue as the engine's matrix does", async () => {
    await engineServes(engineMatrix({ kraken: "Kraken (engine)", gate: "Gate (engine)" }));

    expect(venueDisplayName("kraken")).toBe("Kraken (engine)");
    expect(venueNameOrId("gate")).toBe("Gate (engine)");
    expect(venueDisplayName("cryptocom")).toBe("Crypto.com");
  });

  it("claims no name for a venue the matrix does not list", async () => {
    await engineServes(body(record("kraken", "Kraken")));

    expect(venueDisplayName("kraken")).toBe("Kraken");
    expect(venueDisplayName("coinbase")).toBeNull();
    expect(venueNameOrId("coinbase")).toBe("coinbase");
    expect(venueDisplayName("examplex")).toBeNull();
  });

  it("names a venue this build's way when an older engine serves no name, or the engine has none", async () => {
    await engineServes(body(record("kraken"), record("coinbase", null), record("examplex", null)));

    expect(venueCapabilityMatrixRead().state).toBe("read");
    expect(venueDisplayName("kraken")).toBe("Kraken");
    expect(venueDisplayName("coinbase")).toBe("Coinbase");
    // Neither the engine nor this build names it: no name is made up.
    expect(venueDisplayName("examplex")).toBeNull();
    expect(venueNameOrId("examplex")).toBe("examplex");
  });

  it("names each venue as this build does when the read is refused or fails", async () => {
    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }), 403);

    expect(venueCapabilityMatrixRead()).toEqual({ state: "failed" });
    expect(venueDisplayName("kraken")).toBe("Kraken");
    expect(venueDisplayName("binanceus")).toBe("Binance.US");
    expect(venueDisplayName("examplex")).toBeNull();
  });

  it("names each venue as this build does again once the read is forgotten for a new session", async () => {
    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }));
    expect(venueDisplayName("kraken")).toBe("Kraken (engine)");

    act(() => {
      forgetVenueCapabilityMatrix();
    });
    expect(venueDisplayName("kraken")).toBe("Kraken");
  });

  it.each([
    ["a number", 7],
    ["an empty name", ""],
    ["a blank name", "   "],
    ["an object", { text: "Kraken" }],
    ["a list", ["Kraken"]],
    ["true", true],
  ])("refuses a name that is %s, so the whole read fails closed", async (_label, name) => {
    const payload = body(record("coinbase", "Coinbase"), { ...record("kraken", "Kraken"), display_name: name });

    expect(adaptVenueCapabilityMatrix(payload)).toBeNull();
    await engineServes(payload);
    expect(venueCapabilityMatrixRead()).toEqual({ state: "failed" });
    expect(qualifiedLiveVenues()).toEqual([]);
    expect(venueDisplayName("kraken")).toBe("Kraken");
  });

  it("keeps the engine's name in the adapted record, and no name where the engine serves none", () => {
    const matrix = adaptVenueCapabilityMatrix(body(record("kraken", "Kraken"), record("coinbase", null), record("mexc")));

    expect(matrix).not.toBeNull();
    const [kraken, coinbase, mexc] = matrix!.venues;
    expect(kraken.display_name).toBe("Kraken");
    expect("display_name" in coinbase).toBe(false);
    expect("display_name" in mexc).toBe(false);
  });

  it.each(["", "constructor", "__proto__", "toString", "hasOwnProperty", "<b>evil</b>", "KRAKEN", " kraken"])(
    "never throws, and claims no name, for the venue id %j",
    async (venue) => {
      expect(venueDisplayName(venue)).toBeNull();
      expect(venueNameOrId(venue)).toBe(venue);
      await engineServes(engineMatrix());
      expect(venueDisplayName(venue)).toBeNull();
      expect(venueNameOrId(venue)).toBe(venue);
    },
  );

  it("the reader's functions that name a venue are the ones the checks below follow", () => {
    const functions = Object.entries(reader)
      .filter(([, value]) => typeof value === "function")
      .map(([name]) => name)
      .sort();
    expect(functions).toEqual([...READER_NAMING, "useVenueMatrixRead"].sort());
  });
});

// ---- a market's name -------------------------------------------------------------

describe("a market's name names its venue from the matrix", () => {
  const MARKETS = [
    { venue: "kraken", pair: "XXBTZUSD" },
    { venue: "coinbase", pair: "BTC-USD" },
    { venue: "gate", pair: "BTC_USDT" },
    { venue: "okx", pair: "SOLUSDT" },
    { venue: "examplex", pair: "ABCXYZ" },
    { venue: "examplex", pair: "ABCD" },
    { venue: "kraken", pair: "" },
    { venue: "", pair: "BTC-USD" },
    { venue: "", pair: "" },
    { venue: "__proto__", pair: "BTC-PERP-X" },
  ];

  it("before the matrix is read, and when the read fails, is exactly formatMarket's", async () => {
    const every = [...MARKETS, ...[...engineNames().keys()].map((venue) => ({ venue, pair: "ETHUSD" }))];
    for (const market of every) {
      expect(marketDisplayName(market)).toBe(formatMarket(market));
    }

    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }), 403);
    expect(venueCapabilityMatrixRead()).toEqual({ state: "failed" });
    for (const market of every) {
      expect(marketDisplayName(market)).toBe(formatMarket(market));
    }
  });

  it("once the matrix is read, names the market's venue as the matrix does", async () => {
    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }));

    expect(marketDisplayName({ venue: "kraken", pair: "XXBTZUSD" })).toBe("Kraken (engine) · BTC/USD");
    expect(marketDisplayName({ venue: "okx", pair: "SOLUSDT" })).toBe("OKX · SOL/USDT");
    expect(marketDisplayName({ venue: "kraken", pair: "" })).toBe("Kraken (engine)");
    expect(marketDisplayName({ venue: "", pair: "BTC-USD" })).toBe("BTC/USD");
    expect(marketDisplayName({ venue: "examplex", pair: "ABCD" })).toBe("examplex · ABCD");
  });

  it("shows the venue id as sent for a venue the read matrix does not list", async () => {
    await engineServes(body(record("kraken", "Kraken")));

    expect(marketDisplayName({ venue: "gate", pair: "BTC_USDT" })).toBe("gate · BTC/USDT");
  });

  it("Guided's market and strategy lines name the venue from the matrix", async () => {
    const draft: PaperArmDraftSummary = {
      revision_id: "rev-1",
      strategy_id: "s-1",
      state: "validated",
      runnable: true,
      label: "Mine",
      pair: "XXBTZUSD",
      markets: [
        { venue: "kraken", pair: "XXBTZUSD" },
        { venue: "coinbase", pair: "BTC-USD" },
      ],
      timeframe: "1h",
    };
    expect(marketText({ venue: "kraken", pair: "XXBTZUSD" })).toBe("Kraken · BTC/USD");
    expect(strategyDescription(draft)).toBe("Kraken · BTC/USD, Coinbase · BTC/USD · 1h");

    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }));
    expect(marketText({ venue: "kraken", pair: "XXBTZUSD" })).toBe("Kraken (engine) · BTC/USD");
    expect(strategyDescription(draft)).toBe("Kraken (engine) · BTC/USD, Coinbase · BTC/USD · 1h");
  });
});

// ---- screens render again when the read changes ---------------------------------

function Probe({ venue }: { venue: string }): JSX.Element {
  const read = useVenueMatrixRead();
  return createElement("p", { "data-testid": "probe" }, venueNameOrId(venue, read));
}

describe("a screen that names a venue renders again when the read changes", () => {
  it("shows the engine's name once the matrix arrives, and this build's again once it is forgotten", async () => {
    render(createElement(Probe, { venue: "kraken" }));
    expect(screen.getByTestId("probe").textContent).toBe("Kraken");

    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }));
    expect(screen.getByTestId("probe").textContent).toBe("Kraken (engine)");

    act(() => {
      forgetVenueCapabilityMatrix();
    });
    expect(screen.getByTestId("probe").textContent).toBe("Kraken");
  });

  it("shows the venue id as sent once the matrix arrives without it", async () => {
    render(createElement(Probe, { venue: "gate" }));
    expect(screen.getByTestId("probe").textContent).toBe("Gate");

    await engineServes(body(record("kraken", "Kraken")));
    expect(screen.getByTestId("probe").textContent).toBe("gate");
  });

  it("Deploy's live preflight table names each venue from the matrix", async () => {
    render(createElement(LivePreflight));
    const nameOf = (venue: string) =>
      screen.getByTestId(`live-preflight-venue-${venue}`).querySelector("th")?.textContent;
    expect(nameOf("cryptocom")).toBe("Crypto.com");

    await engineServes(engineMatrix({ cryptocom: "Crypto.com (engine)", kraken: "Kraken (engine)" }));
    expect(nameOf("cryptocom")).toBe("Crypto.com (engine)");
    expect(nameOf("kraken")).toBe("Kraken (engine)");
    expect(nameOf("okx")).toBe("OKX");
  });

  it("Deploy's venue filter matches the name each row shows", async () => {
    render(createElement(LivePreflight));
    const filter = (value: string) =>
      fireEvent.change(screen.getByRole("searchbox", { name: /filter crypto venues/i }), { target: { value } });
    const row = () => screen.queryByTestId("live-preflight-venue-cryptocom");

    filter("crypto.com");
    expect(row()?.querySelector("th")?.textContent).toBe("Crypto.com");

    await engineServes(engineMatrix({ cryptocom: "Venue C (engine)" }));
    expect(row()).toBeNull();
    filter("venue c");
    expect(row()?.querySelector("th")?.textContent).toBe("Venue C (engine)");
  });

  it("the owned strategy form names each venue from the matrix, paper-only venues marked paper", async () => {
    render(
      createElement(OwnedStrategyForm, {
        state: seedOwnedStrategyForm(),
        basePack: null,
        onStateChange: () => undefined,
        onApply: () => undefined,
      }),
    );
    const options = () =>
      Array.from((screen.getByLabelText("Market venue") as HTMLSelectElement).options).map((option) => option.textContent);
    expect(options()).toContain("Kraken");
    expect(options()).toContain("Gate (paper)");
    expect(options()).toContain("Binance.US (paper)");

    await engineServes(engineMatrix({ kraken: "Kraken (engine)", gate: "Gate (engine)" }));
    expect(options()).toContain("Kraken (engine)");
    expect(options()).toContain("Gate (engine) (paper)");
    expect(options()).toHaveLength(VENUES.length);
  });

  it("the paper arm picker names each venue and market from the matrix, each option's value still the venue id", async () => {
    const draft: PaperArmDraftSummary = {
      revision_id: "rev-1",
      strategy_id: "s-1",
      state: "validated",
      runnable: true,
      label: "Mine",
      pair: "XXBTZUSD",
      markets: [{ venue: "kraken", pair: "XXBTZUSD" }],
      timeframe: "1h",
    };
    const unanswered = () => new Promise<never>(() => undefined);
    const client: PaperClient = {
      getStatus: vi.fn(async () => ({ schema_version: "1", armed: false })),
      pauseEntries: unanswered,
      resumeEntries: unanswered,
      disarm: unanswered,
      listOwnedDrafts: vi.fn(async () => [draft]),
      arm: unanswered,
    };
    render(createElement(StatusPanel, { client }));
    fireEvent.change(await screen.findByTestId("paper-arm-revision"), { target: { value: "rev-1" } });
    const option = (venue: string) =>
      (screen.getByTestId("paper-arm-venue") as HTMLSelectElement).querySelector(`option[value="${venue}"]`)?.textContent;
    expect(option("kraken")).toBe("Kraken · BTC/USD");
    expect(option("gate")).toBe("Gate");

    await engineServes(engineMatrix({ kraken: "Kraken (engine)", gate: "Gate (engine)" }));
    expect(option("kraken")).toBe("Kraken (engine) · BTC/USD");
    expect(option("gate")).toBe("Gate (engine)");
  });

  const LOAD = { venue: "gate", pair: "BTC_USDT", timeframe: "1h", bars: 500 };
  const LOADED = { tool: "load_candles", ok: true, ...LOAD, bars_loaded: 500 };

  it("Krell's confirm card asks with the venue's name from the matrix", async () => {
    render(
      createElement(ConfirmCard, {
        request: { tool: "load_candles", params: LOAD },
        onConfirm: () => undefined,
        onDecline: () => undefined,
      }),
    );
    expect(screen.getByText("Load prices for BTC_USDT from Gate?")).toBeTruthy();

    await engineServes(engineMatrix({ gate: "Gate (engine)" }));
    expect(screen.getByText("Load prices for BTC_USDT from Gate (engine)?")).toBeTruthy();
  });

  it("Krell's tool card and folded steps say where prices came from with the matrix's name", async () => {
    const { container } = render(createElement(ToolResultCard, { name: "load_candles", result: LOADED }));
    const steps = render(
      createElement(ToolSteps, {
        steps: [
          { key: "a", name: "load_candles", result: LOADED },
          { key: "b", name: "load_candles", result: { ...LOADED, venue: "kraken", pair: "XXBTZUSD" } },
        ],
      }),
    );
    expect(container.textContent).toContain("Loaded 500 BTC_USDT 1h candles from Gate");
    expect(steps.container.textContent).toContain("candles from Gate");
    expect(steps.container.textContent).toContain("candles from Kraken");

    await engineServes(engineMatrix({ gate: "Gate (engine)", kraken: "Kraken (engine)" }));
    expect(container.textContent).toContain("Loaded 500 BTC_USDT 1h candles from Gate (engine)");
    expect(steps.container.textContent).toContain("candles from Gate (engine)");
    expect(steps.container.textContent).toContain("candles from Kraken (engine)");
  });

  it.each([
    ["a known revision", { revision_id: "rev-1", state: "deployed", bytes: '{"id":"mine","label":"Mine"}' }],
    ["an unverified revision", null],
  ] as const)("Strategies names the armed run's market from the matrix, for %s", async (_label, revision) => {
    render(
      createElement(ArmedRevisionView, {
        armed: {
          mode: "paper",
          venue: "kraken",
          pair: "XXBTZUSD",
          packId: "mine",
          label: "Mine",
          revision,
          previouslyArmed: [],
        },
        onMakeCopy: () => undefined,
        onStartNew: () => undefined,
      }),
    );
    const facts = () => screen.getByTestId("strategies-armed-facts").textContent;
    expect(facts()).toContain("Kraken · BTC/USD");

    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }));
    expect(facts()).toContain("Kraken (engine) · BTC/USD");
  });

  it("Operations names each deployment's market from the matrix", async () => {
    // Its panels' own clients read nothing here.
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("{}", { status: 404 })),
    );
    const view: OperationsViewModel = {
      schema_version: "1",
      live: {
        schema_version: "1",
        live_enabled: false,
        authorized: [],
        kill_switch: { engaged: false, reason: null, engaged_at: null },
        promotion_available: false,
        promotion_code: "live_promotion_owner_deferred",
      },
      deployments: [
        {
          venue: "gate",
          pair: "BTC_USDT",
          pack_id: "mine",
          pack_version: "1",
          mode: "paper",
          entries_paused: false,
          promotion: { available: false, code: "live_promotion_owner_deferred" },
        },
      ],
      alerts: [],
    };
    const client = {
      getOperations: vi.fn(async () => view),
      getScheduler: vi.fn(async () => ({ schema_version: "1", installed: false, enabled: false, last_error: null })),
    } as unknown as OperationsClient;
    render(createElement(OperationsView, { client }));
    const row = await screen.findByTestId("ops-deployment-gate-BTC_USDT");
    const market = () => row.querySelector(".kbot-ops__deployment-market")?.textContent;
    expect(market()).toBe("Gate · BTC/USDT");

    await engineServes(engineMatrix({ gate: "Gate (engine)" }));
    expect(market()).toBe("Gate (engine) · BTC/USDT");
  });

  const RUN: FleetArmedDeployment = {
    venue: "kraken",
    pair: "XXBTZUSD",
    mode: "paper",
    pack_id: "mine",
    entries_paused: false,
    last_tick_ts_ms: null,
    last_tick_result: "",
    last_refusal_code: null,
    detail_href: "/?view=workstation&venue=kraken&pair=XXBTZUSD",
  };

  it("Guided's runs list names each run's market from the matrix", async () => {
    render(createElement(RunsList, { runs: [RUN] }));
    const run = () => screen.getByTestId("run-guided-run-kraken-XXBTZUSD").textContent;
    expect(run()).toContain("Kraken · BTC/USD");

    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }));
    expect(run()).toContain("Kraken (engine) · BTC/USD");
  });

  it("Guided's watch facts name the run's market from the matrix", async () => {
    const props: WatchRunFactsProps = {
      client: {} as WatchRunFactsProps["client"],
      market: { venue: "kraken", pair: "XXBTZUSD" },
      row: RUN,
      label: null,
      lossLimit: null,
      loadTimeframe: async () => "1h",
      onGone: () => undefined,
    };
    await act(async () => {
      render(createElement(WatchRunFacts, props));
    });
    const market = () => screen.getByTestId("run-guided-watch-market").textContent;
    expect(market()).toContain("Kraken · BTC/USD");

    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }));
    expect(market()).toContain("Kraken (engine) · BTC/USD");
  });
});

// ---- helpers that build lines with venue names read through the reader ----------

describe("lines built with a venue name read it through the reader", () => {
  const load = { venue: "gate", pair: "BTC_USDT", timeframe: "1h", bars: 500 };

  it("Krell's confirm question and result line name the venue from the matrix", async () => {
    expect(confirmTitle("load_candles", load)).toBe("Load prices for BTC_USDT from Gate?");
    expect(doneLine("load_candles", { tool: "load_candles", ok: true, ...load, bars_loaded: 500 })).toBe(
      "Loaded 500 BTC_USDT 1h candles from Gate",
    );

    await engineServes(engineMatrix({ gate: "Gate (engine)" }));
    expect(confirmTitle("load_candles", load)).toBe("Load prices for BTC_USDT from Gate (engine)?");
  });

  it("Krell's confirm question leaves out a venue no one names, and never echoes it", async () => {
    expect(confirmTitle("load_candles", { ...load, venue: "<b>evil</b>" })).toBe("Load prices for BTC_USDT?");
    await engineServes(body(record("kraken", "Kraken")));
    expect(confirmTitle("load_candles", load)).toBe("Load prices for BTC_USDT?");
  });

  it("the Operations journal line names the venue from the matrix", async () => {
    const row = {
      ts: 1_800_000_000,
      kind: "paper_command",
      venue: "kraken",
      pack: "btc-sma",
      bar_ts: 0,
      mode: "paper" as const,
      detail: { command: "disarm", outcome: "applied", code: "disarmed", venue: "kraken", pair: "XBTUSD", mode: "paper" },
    };
    expect(paperCommandLine(row)).toBe("Stopped BTC/USD on Kraken (paper)");

    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }));
    expect(paperCommandLine(row)).toBe("Stopped BTC/USD on Kraken (engine) (paper)");
  });
});

// ---- the workstation's source, read once -------------------------------------------

/** The build's one copy of the names, used only until the matrix is read; pinned to the engine's registry. */
const BUILD_COPY = "components/format/marketName.ts";
const READER_FILE = "api/venueNames.ts";

type AstNode = { type: string; [key: string]: unknown };

function isNode(value: unknown): value is AstNode {
  return typeof value === "object" && value !== null && typeof (value as { type?: unknown }).type === "string";
}

const FUNCTION_NODES = new Set(["FunctionDeclaration", "FunctionExpression", "ArrowFunctionExpression"]);

/** Visit every node under `node`, depth first; `enter` returning false skips a node's children. */
function visit(
  node: unknown,
  enter: (node: AstNode, parent: AstNode | null, key: string) => boolean | void,
  parent: AstNode | null = null,
  key = "",
): void {
  if (Array.isArray(node)) {
    for (const item of node) {
      visit(item, enter, parent, key);
    }
    return;
  }
  if (!isNode(node) || enter(node, parent, key) === false) {
    return;
  }
  for (const [childKey, child] of Object.entries(node)) {
    if (typeof child === "object" && child !== null) {
      visit(child, enter, node, childKey);
    }
  }
}

function nameOf(node: unknown): string | null {
  if (!isNode(node)) {
    return null;
  }
  if (typeof node.name === "string") {
    return node.name;
  }
  return typeof node.value === "string" ? node.value : null;
}

/** The names an expression or declaration refers to: identifiers, not property names. */
function referencesIn(node: unknown): Set<string> {
  const names = new Set<string>();
  visit(node, (child, parent, key) => {
    if (child.type !== "Identifier") {
      return;
    }
    const propertyName =
      parent !== null &&
      parent.computed !== true &&
      ((parent.type === "MemberExpression" && key === "property") ||
        (["Property", "MethodDefinition", "PropertyDefinition", "TSPropertySignature"].includes(parent.type) &&
          key === "key"));
    if (!propertyName) {
      names.add(child.name as string);
    }
  });
  return names;
}

/** True when `fn` calls `useVenueMatrixRead()` in its own body, not in a function nested in it. */
function subscribesItself(fn: AstNode): boolean {
  let found = false;
  visit(fn.body, (node) => {
    if (FUNCTION_NODES.has(node.type)) {
      return false;
    }
    if (node.type === "CallExpression" && nameOf(node.callee) === "useVenueMatrixRead") {
      found = true;
    }
  });
  return found;
}

/** The function a top-level binding holds: `function X`, `const X = () =>`, `memo(...)` or `forwardRef(...)`. */
function functionOf(init: unknown): AstNode | null {
  if (!isNode(init)) {
    return null;
  }
  if (FUNCTION_NODES.has(init.type)) {
    return init;
  }
  if (init.type === "CallExpression") {
    const callee = init.callee as AstNode;
    const wrapper = callee.type === "MemberExpression" ? nameOf(callee.property) : nameOf(callee);
    if (wrapper === "memo" || wrapper === "forwardRef") {
      return functionOf((init.arguments as unknown[])[0]);
    }
  }
  return null;
}

/** A component (`Wallet`) or a hook (`useThing`): what React renders, and what can subscribe. */
const RENDERS = /^(?:[A-Z]|use[A-Z0-9])/;

type Binding = { name: string; renders: boolean; references: Set<string>; subscribes: boolean };
type SourceModule = {
  file: string;
  /** The source with every comment blanked, line breaks kept. */
  uncommented: string;
  parseErrors: number;
  /** Every identifier in the module, imports and property names included. */
  identifiers: Set<string>;
  bindings: Map<string, Binding>;
  /** Local name → the module (relative to src) and the name it imports; null for a package. */
  imports: Map<string, { from: string | null; name: string }>;
  /** Exported name → local name. */
  exports: Map<string, string>;
};

/** Parse one module; `has` says whether a path (relative to src) is a module of the tree. */
function sourceModule(file: string, source: string, has: (file: string) => boolean): SourceModule {
  const parsed = parseSync(file, source) as unknown as {
    program: { body: AstNode[] };
    comments: Array<{ start: number; end: number }>;
    errors: unknown[];
  };
  let uncommented = "";
  let at = 0;
  for (const comment of parsed.comments) {
    uncommented += source.slice(at, comment.start) + source.slice(comment.start, comment.end).replace(/[^\n]/g, " ");
    at = comment.end;
  }
  uncommented += source.slice(at);

  const identifiers = new Set<string>();
  visit(parsed.program, (node) => {
    if (node.type === "Identifier") {
      identifiers.add(node.name as string);
    }
  });

  const module: SourceModule = {
    file,
    uncommented,
    parseErrors: parsed.errors.length,
    identifiers,
    bindings: new Map(),
    imports: new Map(),
    exports: new Map(),
  };
  const bind = (name: string, fn: AstNode | null, declaration: unknown): void => {
    module.bindings.set(name, {
      name,
      renders: fn !== null && RENDERS.test(name),
      references: referencesIn(declaration),
      subscribes: fn !== null && subscribesItself(fn),
    });
  };
  const declare = (declaration: unknown, exported: boolean): void => {
    if (!isNode(declaration)) {
      return;
    }
    if (declaration.type === "FunctionDeclaration" && isNode(declaration.id)) {
      const name = nameOf(declaration.id) as string;
      bind(name, declaration, declaration);
      if (exported) module.exports.set(name, name);
    } else if (declaration.type === "VariableDeclaration") {
      for (const declarator of declaration.declarations as AstNode[]) {
        const name = isNode(declarator.id) && declarator.id.type === "Identifier" ? nameOf(declarator.id) : null;
        if (name !== null) {
          bind(name, functionOf(declarator.init), declarator.init);
          if (exported) module.exports.set(name, name);
        }
      }
    }
  };
  const resolveImport = (specifier: string): string | null => {
    if (!specifier.startsWith(".")) {
      return null;
    }
    const base = relative(SRC, resolve(SRC, dirname(file), specifier)).split("\\").join("/");
    return [base, `${base}.ts`, `${base}.tsx`, `${base}/index.ts`, `${base}/index.tsx`].find(has) ?? null;
  };
  for (const statement of parsed.program.body) {
    if (statement.type === "ImportDeclaration") {
      if (statement.importKind === "type") continue;
      const from = resolveImport(nameOf(statement.source) ?? "");
      for (const specifier of statement.specifiers as AstNode[]) {
        if (specifier.type === "ImportSpecifier" && specifier.importKind !== "type") {
          module.imports.set(nameOf(specifier.local) as string, { from, name: nameOf(specifier.imported) as string });
        }
      }
    } else if (statement.type === "ExportNamedDeclaration") {
      declare(statement.declaration, true);
      if (statement.source === null || statement.source === undefined) {
        for (const specifier of (statement.specifiers as AstNode[] | undefined) ?? []) {
          module.exports.set(nameOf(specifier.exported) as string, nameOf(specifier.local) as string);
        }
      }
    } else if (statement.type === "ExportDefaultDeclaration") {
      const declaration = statement.declaration as AstNode;
      if (declaration.type === "FunctionDeclaration" && isNode(declaration.id)) {
        declare(declaration, false);
        module.exports.set("default", nameOf(declaration.id) as string);
      }
    } else {
      declare(statement, false);
    }
  }
  return module;
}

/** The workstation's source files, by path relative to src (tests left out). */
function sourceFiles(dir: string): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(dir)) {
    const path = resolve(dir, entry);
    if (statSync(path).isDirectory()) {
      files.push(...sourceFiles(path));
    } else if (/\.tsx?$/.test(entry) && !/\.test\.tsx?$/.test(entry)) {
      files.push(relative(SRC, path).split("\\").join("/"));
    }
  }
  return files;
}

let workstation: Map<string, SourceModule> | null = null;

/** Every module of the workstation, parsed once for the checks below. */
function workstationModules(): Map<string, SourceModule> {
  if (workstation === null) {
    const files = sourceFiles(SRC);
    const known = new Set(files);
    workstation = new Map(
      files.map((file) => [file, sourceModule(file, readFileSync(resolve(SRC, file), "utf8"), (path) => known.has(path))]),
    );
  }
  return workstation;
}

/** Modules from inline sources, for the checks' own controls. */
function inlineModules(sources: Record<string, string>): Map<string, SourceModule> {
  const known = new Set(Object.keys(sources));
  return new Map(
    Object.entries(sources).map(([file, source]) => [file, sourceModule(file, source, (path) => known.has(path))]),
  );
}

// ---- every component that names a venue renders again when the read changes --------

/** A component or hook whose render names a venue, and the naming helpers it reaches. */
type Renderer = { at: string; subscribes: boolean; via: string[] };

/**
 * The components and hooks whose render names a venue through the reader:
 * directly, through a helper of their own module, or through another
 * module's helper that does (followed through imports). A component that
 * renders another component, rather than calling it, does not count: the
 * other component subscribes for itself.
 */
function venueNamingRenderers(modules: Map<string, SourceModule>): Renderer[] {
  const namingExports = new Map<string, Set<string>>([[READER_FILE, new Set(READER_NAMING)]]);
  const namingLocals = new Map<string, Set<string>>();
  for (let changed = true; changed; ) {
    changed = false;
    for (const [file, module] of modules) {
      if (file === READER_FILE) continue;
      const naming = new Set<string>();
      for (const [local, { from, name }] of module.imports) {
        if (from !== null && namingExports.get(from)?.has(name)) naming.add(local);
      }
      for (let grew = true; grew; ) {
        grew = false;
        for (const binding of module.bindings.values()) {
          if (binding.renders || naming.has(binding.name)) continue;
          if ([...binding.references].some((name) => naming.has(name))) {
            naming.add(binding.name);
            grew = true;
          }
        }
      }
      namingLocals.set(file, naming);
      const exported = new Set([...module.exports].filter(([, local]) => naming.has(local)).map(([name]) => name));
      const before = namingExports.get(file) ?? new Set<string>();
      if (exported.size !== before.size || [...exported].some((name) => !before.has(name))) {
        namingExports.set(file, exported);
        changed = true;
      }
    }
  }
  const renderers: Renderer[] = [];
  for (const [file, module] of modules) {
    const naming = namingLocals.get(file) ?? new Set<string>();
    for (const binding of module.bindings.values()) {
      const via = [...binding.references].filter((name) => naming.has(name)).sort();
      if (binding.renders && via.length > 0) {
        renderers.push({ at: `${file}: ${binding.name}`, subscribes: binding.subscribes, via });
      }
    }
  }
  return renderers.sort((a, b) => a.at.localeCompare(b.at));
}

type Excused = Record<string, { via: string[]; reason: string }>;

/**
 * Components the analysis reaches only through helpers that name no venue,
 * each with its reason. The analysis follows a module-level value as a
 * whole, so a helper that reads only the fixed parts of a table that also
 * holds naming functions is counted as naming. An entry excuses only the
 * helpers it lists: a component that reaches any other is checked again.
 */
const NAMES_NO_VENUE: Excused = {
  "features/krell/KrellConversation.tsx: KrellRow": {
    via: ["decisionLine"],
    reason:
      "decisionLine (toolPhrases.ts) reads only a phrase's `doing` words, a fixed string in `Phrase`; " +
      "the venue is named only by `ask` and `done`, which it never calls",
  },
};

/** The components that name a venue and do not subscribe, less those excused for exactly the helpers listed. */
function missingTheHook(renderers: Renderer[], excused: Excused = NAMES_NO_VENUE): string[] {
  return renderers
    .filter((renderer) => !renderer.subscribes)
    .filter((renderer) => {
      const excuse = excused[renderer.at];
      return excuse === undefined || renderer.via.some((name) => !excuse.via.includes(name));
    })
    .map((renderer) => renderer.at);
}

const PHRASES_CONTROL = `
  import { venueNameOrId } from "../api/venueNames";
  const LINES = new Map([["load", (venue) => \`Load from \${venueNameOrId(venue)}\`]]);
  export function lineFor(tool, venue) { return LINES.get(tool)(venue); }
`;

describe("every component that names a venue renders again when the read changes", () => {
  it("finds a component that names a venue without calling the hook in its own body", () => {
    const renderers = venueNamingRenderers(
      inlineModules({
        [READER_FILE]: "export function venueNameOrId(venue) { return venue; }",
        "x/phrases.ts": PHRASES_CONTROL,
        "x/screens.tsx": `
          import { useVenueMatrixRead, venueNameOrId } from "../api/venueNames";
          import { venueCapabilityMatrixRead } from "../markets/qualifiedLiveVenues";
          import { lineFor } from "./phrases";
          function label(venue, read) { return venueNameOrId(venue, read); }
          export function Subscribes() { const read = useVenueMatrixRead(); return <p>{label("kraken", read)}</p>; }
          export function InArgument({ venue }) { return <p>{venueNameOrId(venue, useVenueMatrixRead())}</p>; }
          // useVenueMatrixRead()
          export function OnlyInComment() {
            const read = venueCapabilityMatrixRead(); // useVenueMatrixRead()
            return <p>{label("kraken", read)}</p>;
          }
          function Details() { useVenueMatrixRead(); return <p />; }
          export function InAnotherComponent() { return <div><Details />{lineFor("load", "gate")}</div>; }
          export function InNestedFunction() { const later = () => useVenueMatrixRead(); return <p>{venueNameOrId("gate")}</p>; }
          export function NamesNothing() { return <Subscribes />; }
          export const Arrow = () => { useVenueMatrixRead(); return <p>{lineFor("load", "okx")}</p>; };
          export function useVenueLabel(venue) { return venueNameOrId(venue); }
        `,
      }),
    );
    expect(renderers.map(({ at, subscribes }) => ({ at, subscribes }))).toEqual([
      { at: "x/screens.tsx: Arrow", subscribes: true },
      { at: "x/screens.tsx: InAnotherComponent", subscribes: false },
      { at: "x/screens.tsx: InArgument", subscribes: true },
      { at: "x/screens.tsx: InNestedFunction", subscribes: false },
      { at: "x/screens.tsx: OnlyInComment", subscribes: false },
      { at: "x/screens.tsx: Subscribes", subscribes: true },
      { at: "x/screens.tsx: useVenueLabel", subscribes: false },
    ]);
  });

  it("excuses a component only for the helpers its excuse lists", () => {
    const renderers = venueNamingRenderers(
      inlineModules({
        [READER_FILE]: "export function venueNameOrId(venue) { return venue; }",
        "x/phrases.ts": PHRASES_CONTROL,
        "x/screens.tsx": `
          import { venueNameOrId } from "../api/venueNames";
          import { lineFor } from "./phrases";
          export function Listed() { return <p>{lineFor("load", "gate")}</p>; }
          export function Grown() { return <p>{lineFor("load", "gate")}{venueNameOrId("okx")}</p>; }
        `,
      }),
    );
    expect(renderers.find((renderer) => renderer.at === "x/screens.tsx: Grown")?.via).toEqual(["lineFor", "venueNameOrId"]);
    const excused = {
      "x/screens.tsx: Listed": { via: ["lineFor"], reason: "control" },
      "x/screens.tsx: Grown": { via: ["lineFor"], reason: "control" },
    };
    expect(missingTheHook(renderers, excused)).toEqual(["x/screens.tsx: Grown"]);
    expect(missingTheHook(renderers, {})).toEqual(["x/screens.tsx: Grown", "x/screens.tsx: Listed"]);
  });

  it(
    "finds every screen that names a venue, and each calls the hook in its own body",
    () => {
      const modules = workstationModules();
      expect([...modules.values()].filter((module) => module.parseErrors > 0).map((module) => module.file)).toEqual([]);
      const renderers = venueNamingRenderers(modules);

      // The screens this task routed through the reader are all found...
      expect(renderers.map((renderer) => renderer.at)).toEqual(
        expect.arrayContaining([
          "features/deployments/LivePreflight.tsx: VenueDirectory",
          "features/krell/ConfirmCard.tsx: ConfirmCard",
          "features/krell/ToolResultCard.tsx: StepGroup",
          "features/krell/ToolResultCard.tsx: ToolResultCard",
          "features/onboarding/FirstRunWizard.tsx: FirstRunWizard",
          "features/operations/JournalBrowsePanel.tsx: JournalBrowsePanel",
          "features/operations/OperationsView.tsx: OperationsView",
          "features/paper/CapitalCommitmentsPanel.tsx: Wallet",
          "features/paper/LastRunsPanel.tsx: LastRunsPanel",
          "features/paper/StatusPanel.tsx: ArmForm",
          "features/paper/StatusPanel.tsx: StatusPanel",
          "features/portfolio/AssetExposurePanel.tsx: Venue",
          "features/portfolio/PortfolioHistoryPanel.tsx: DeploymentCard",
          "features/referral/ReferralDisclosurePanel.tsx: ReferralDisclosurePanel",
          "features/research/ResearchView.tsx: HistoryFetchPanel",
          "features/run-guided/GuidedRun.tsx: GuidedRun",
          "features/run-guided/GuidedWatch.tsx: RunsList",
          "features/run-guided/GuidedWatch.tsx: WatchRunFacts",
          "features/settings/SettingsView.tsx: LocalControlCard",
          "features/strategies/ArmedRevisionView.tsx: ArmedRevisionView",
          "features/strategies/ArmedRevisionView.tsx: UnknownRevisionView",
          "features/strategies/OwnedStrategyForm.tsx: OwnedStrategyForm",
          "features/strategies/RevisionCompare.tsx: RunningChanges",
          "features/strategies/RevisionCompare.tsx: RunningCompare",
        ]),
      );
      // ...and none, these or any other, misses the hook.
      expect(missingTheHook(renderers)).toEqual([]);
      // Each excuse still matches a component the analysis finds.
      for (const at of Object.keys(NAMES_NO_VENUE)) {
        expect(renderers.map((renderer) => renderer.at)).toContain(at);
      }
    },
    SOURCE_READ_MS,
  );
});

// ---- no screen names a venue or a market from the build's copy ----------------------

/**
 * The only modules that may use `formatVenueName` or `formatMarket`, each
 * with its reason. Every other module names a venue through the reader.
 */
const BUILD_COPY_USERS: Record<string, string> = {
  [BUILD_COPY]: "defines them: the build's one copy of the names",
  [READER_FILE]: "the reader answers from the build's copy until the matrix is read, and when the read fails",
};

function buildCopyUsers(modules: Map<string, SourceModule>): string[] {
  return [...modules.values()]
    .filter((module) => !(module.file in BUILD_COPY_USERS))
    .filter((module) => module.identifiers.has("formatVenueName") || module.identifiers.has("formatMarket"))
    .map((module) => module.file)
    .sort();
}

describe("no screen names a venue from the build's copy", () => {
  it("finds a module that imports or calls formatVenueName or formatMarket, and not one that only mentions them", () => {
    const users = buildCopyUsers(
      inlineModules({
        "features/a.tsx": 'import { formatVenueName } from "../components/format/marketName";',
        "features/b.ts": 'import { formatMarket as named } from "../components/format/marketName";',
        "features/c.ts": 'import * as names from "../components/format/marketName"; names.formatMarket(m);',
        "features/d.ts": "/** Names a market as `formatMarket` would. */\nconst text = \"formatVenueName\";",
      }),
    );
    expect(users).toEqual(["features/a.tsx", "features/b.ts", "features/c.ts"]);
  });

  it(
    "finds none in the workstation's source outside the build's copy and the reader",
    () => {
      expect(buildCopyUsers(workstationModules())).toEqual([]);
    },
    SOURCE_READ_MS,
  );

  it.each([
    "features/krell/toolPhrases.ts",
    "features/operations/paperCommandLine.ts",
    "features/settings/SettingsView.tsx",
    "features/strategies/OwnedStrategyForm.tsx",
    "features/onboarding/FirstRunWizard.tsx",
    "features/paper/CapitalCommitmentsPanel.tsx",
    "features/portfolio/AssetExposurePanel.tsx",
    "features/deployments/LivePreflight.tsx",
    "features/research/ResearchView.tsx",
    "features/referral/ReferralDisclosurePanel.tsx",
    "features/operations/OperationsView.tsx",
    "features/strategies/ArmedRevisionView.tsx",
    "features/run-guided/guidedSteps.ts",
    "features/strategies/RevisionCompare.tsx",
    "features/paper/StatusPanel.tsx",
    "features/paper/LastRunsPanel.tsx",
    "features/portfolio/PortfolioHistoryPanel.tsx",
  ])("%s names venues through the reader", (file) => {
    const module = workstationModules().get(file);
    expect(module).toBeDefined();
    const fromReader = [...module!.imports.values()].filter((imported) => imported.from === READER_FILE);
    expect(fromReader.some((imported) => (READER_NAMING as readonly string[]).includes(imported.name))).toBe(true);
  });
});

// ---- no screen keeps its own names --------------------------------------------------

/** Spellings the screens' old maps used that the engine does not. */
const OLD_SPELLINGS: ReadonlyArray<readonly [string, string]> = [["gate", "Gate.io"]];

function escaped(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

type CopyPatterns = {
  wholeLiteral: RegExp;
  jsxText: RegExp;
  marketLiteral: RegExp;
  idOnLine: RegExp;
  nameStarts: RegExp;
};

/**
 * For each venue: its name as a whole string ("Kraken", "Kraken (paper)"), as
 * the start of JSX text (">Kraken<", ">Kraken · BTC/USD"), as the start of a
 * market's name in a string ("Kraken · BTC/USD", `Kraken · ${pair}`), or
 * anywhere a string or JSX text starts with it on a line that also holds the
 * venue id as a string or a key (`kraken: "Kraken"`, `["kraken", "Kraken"]`).
 */
function copyPatterns(names: ReadonlyArray<readonly [string, string]>): {
  anyName: RegExp;
  perName: CopyPatterns[];
} {
  return {
    anyName: new RegExp(names.map(([, name]) => escaped(name)).join("|")),
    perName: names.map(([venue, name]) => {
      const n = escaped(name);
      const id = escaped(venue);
      return {
        wholeLiteral: new RegExp(`(["'\`])${n}(?: \\(paper\\))?\\1`),
        jsxText: new RegExp(`>\\s*${n}\\s*(?:<|·|\\{)`),
        marketLiteral: new RegExp(`["'\`]\\s*${n}\\s+·`),
        idOnLine: new RegExp(`(["'\`])${id}\\1|\\b${id}\\s*:`),
        nameStarts: new RegExp(`["'\`>]${n}(?![A-Za-z0-9])`),
      };
    }),
  };
}

/** The lines of `source` (comments already blanked) that hold a venue name as a map entry, a row, a label or an option of their own. */
function venueNameCopies(source: string, names: ReadonlyArray<readonly [string, string]>): string[] {
  const { anyName, perName } = copyPatterns(names);
  const found: string[] = [];
  for (const line of source.split("\n")) {
    if (!anyName.test(line)) {
      continue;
    }
    const copy = perName.some(
      ({ wholeLiteral, jsxText, marketLiteral, idOnLine, nameStarts }) =>
        wholeLiteral.test(line) ||
        jsxText.test(line) ||
        marketLiteral.test(line) ||
        (idOnLine.test(line) && nameStarts.test(line)),
    );
    if (copy) {
      found.push(line.trim());
    }
  }
  return found;
}

describe("no screen keeps its own map of venue names", () => {
  const names = [...engineNames(), ...OLD_SPELLINGS];

  it("finds a map, a row, a label, an option or a market's name that spells a venue's name", () => {
    expect(venueNameCopies('  kraken: "Kraken",', names)).toHaveLength(1);
    expect(venueNameCopies('  binance: "Binance (paper)",', names)).toHaveLength(1);
    expect(venueNameCopies('  ["gate", "Gate.io"], ["kucoin", "KuCoin"],', names)).toHaveLength(1);
    expect(venueNameCopies('  { id: "okx", name: "OKX", market: "BTC/USDT" },', names)).toHaveLength(1);
    expect(venueNameCopies('    label: "Coinbase",', names)).toHaveLength(1);
    expect(venueNameCopies('<option value="kraken">Kraken · BTC/USD</option>', names)).toHaveLength(1);
    expect(venueNameCopies('<option value="coinbase">Coinbase</option>', names)).toHaveLength(1);
    expect(venueNameCopies('{venue === "kraken" ? "Kraken" : "Coinbase"} · BTC/USD', names)).toHaveLength(1);
    // A market's name split over two lines, and one built in a template.
    expect(venueNameCopies('  kraken:\n    "Kraken · BTC/USD",', names)).toHaveLength(1);
    expect(venueNameCopies("  : `Coinbase · ${WIZARD_PAIR_LABEL}`;", names)).toHaveLength(1);
  });

  it("leaves copy that only mentions a venue alone", () => {
    for (const line of [
      '"Enter the API key and private key from Kraken. Allow trading and disable withdrawals."',
      'reach: "Kraken serves only its latest 720 bars.",',
      "and one or two Kraken or Coinbase paper markets. Advanced JSON stays",
      'title: "Coinbase exchange key",',
      "For Kraken BTC/USD grant XXBTZUSD (not BTC/USD, BTCUSD, or XBTUSD).",
      '<option value="kraken">{venueNameOrId("kraken", read)}</option>',
      'const venue = "kraken";',
      'expect(nameOf("okx")).toBe(venue);',
      "`${venueNameOrId(venue)} · ${WIZARD_PAIR_LABEL}`",
    ]) {
      expect(venueNameCopies(line, names), line).toEqual([]);
    }
  });

  it("does not read a comment as a copy", () => {
    const [module] = inlineModules({
      "features/x.ts": '/** "Kraken · BTC/USD": a market\'s one name. */\n// kraken: "Kraken",\nconst a = 1;',
    }).values();
    expect(venueNameCopies(module.uncommented, names)).toEqual([]);
  });

  it(
    "finds none in the workstation's source outside the build's one copy",
    () => {
      const copies: string[] = [];
      for (const module of workstationModules().values()) {
        if (module.file === BUILD_COPY) {
          continue;
        }
        for (const line of venueNameCopies(module.uncommented, names)) {
          copies.push(`${module.file}: ${line}`);
        }
      }
      expect(copies).toEqual([]);
    },
    SOURCE_READ_MS,
  );

  it("the build's one copy holds exactly the engine's names", () => {
    const source = readFileSync(resolve(SRC, BUILD_COPY), "utf8");
    const entries = [...source.matchAll(/\["([a-z0-9]+)", "([^"]+)"\]/g)].map((match) => [match[1], match[2]]);
    expect(new Map(entries as Array<[string, string]>)).toEqual(engineNames());
    expect(entries).toHaveLength(engineNames().size);
  });
});

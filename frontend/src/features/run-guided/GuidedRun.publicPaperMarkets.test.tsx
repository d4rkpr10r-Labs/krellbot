/**
 * Guided Run on a strategy saved for a registry v2 public paper market
 * (Hyperliquid UBTC-USDC or HollaEx BTC-USDT): each step names the market,
 * its timeframe and its paper fee, and review arms that venue with the same
 * `paper.arm` request the Advanced form sends. As in the Advanced form, a
 * public venue is offered only beside a revision whose own market is on it.
 * A run already going there shows on the watch step after a reload. Fake
 * clients only.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type {
  FleetArmedDeployment,
  PaperArmDraftSummary,
  PaperClient,
  PaperCommandResult,
} from "../paper/client";
import expanded from "../paper/expandedCoverage.json";
import { StatusPanel } from "../paper/StatusPanel";
import type { PolicyRead } from "../settings/userPolicyClient";
import { GuidedRun, type GuidedPaperClient, type GuidedRunProps } from "./GuidedRun";
import { armableMarkets, GUIDED_VENUES } from "./guidedSteps";

const PUBLIC = [
  ["hyperliquid", "UBTC-USDC", "Hyperliquid · UBTC/USDC"],
  ["hollaex", "BTC-USDT", "HollaEx · BTC/USDT"],
] as const;

const POLICY: PolicyRead = {
  ok: true,
  invalid: null,
  digest: "d1",
  policy: {
    schema_version: "2",
    allow_paper_arm: true,
    allow_live: false,
    allow_key_export: false,
    agents: {
      allowed_venues: null,
      allowed_pairs: null,
      max_paper_balance: "5000",
      max_risk_cap_pct: "100",
      require_daily_loss_limit: false,
      max_agent_arms: 3,
      krell_allow_pause_resume: true,
      krell_allow_disarm: true,
      mcp_allow_pause_resume: false,
      mcp_allow_disarm: false,
      token_budget_per_conversation: 250000,
      token_budget_per_month: 2500000,
    },
  },
};

function draft(venue: string, pair: string): PaperArmDraftSummary {
  return {
    revision_id: "rev-public",
    strategy_id: "public-trend",
    state: "validated",
    runnable: true,
    label: "Public trend",
    pair,
    markets: [{ venue, pair }],
    timeframe: "4h",
  };
}

/** The saved registry v2 pack, as the strategy builder writes it. */
function packBytes(venue: string, pair: string): string {
  return JSON.stringify({
    schema_version: 1,
    venue_registry_version: 2,
    id: "public-trend",
    version: "1.0.0",
    label: "Public trend",
    author: "local",
    timeframe: "4h",
    markets: [{ venue, pair }],
    indicators: { ma: { fn: "sma", src: "close", len: 20 } },
    entry: ["close", ">", "ma"],
    exit: ["close", "<", "ma"],
    risk: { max_account_pct: 25, stop: { type: "pct", pct: 5 } },
  });
}

function fleetRow(venue: string, pair: string): FleetArmedDeployment {
  return {
    venue,
    pair,
    mode: "paper",
    pack_id: "public-trend",
    entries_paused: false,
    last_tick_ts_ms: null,
    last_tick_result: "no tick yet",
    last_refusal_code: null,
    detail_href: `/?view=workstation&venue=${venue}&pair=${pair}`,
  };
}

/** A paper engine with nothing armed until `arm` is confirmed, or with a run going from the start. */
function engine(venue: string, pair: string, goingAtStart = false) {
  const armed = { value: goingAtStart };
  const row = draft(venue, pair);
  const fakes = {
    listOwnedDrafts: vi.fn().mockResolvedValue([row]),
    listFleet: vi.fn(async () => {
      const rows = armed.value ? [fleetRow(venue, pair)] : [];
      return { schema_version: "1", armed: rows.length > 0, armed_count: rows.length, deployments: rows };
    }),
    arm: vi.fn(async (): Promise<PaperCommandResult> => {
      armed.value = true;
      return { schema_version: "1", code: "armed", ok: true, message: "armed" };
    }),
    getStatus: vi.fn(async () =>
      armed.value
        ? { schema_version: "1", armed: true, venue, pair, entries_paused: false, mode: "paper", pack_id: "public-trend", armed_count: 1 }
        : { schema_version: "1", armed: false },
    ),
  };
  return { client: fakes as unknown as GuidedPaperClient, fakes };
}

function props(client: GuidedPaperClient, venue: string, pair: string): GuidedRunProps {
  return {
    paperClient: client,
    packsClient: { listInstalled: vi.fn().mockResolvedValue([]) },
    libraryClient: {
      getJson: vi.fn(async (revisionId: string) => ({
        revision_id: revisionId,
        state: "validated" as const,
        bytes: packBytes(venue, pair),
      })),
    },
    loadPolicy: vi.fn().mockResolvedValue(POLICY),
    loadTimeframe: vi.fn().mockResolvedValue("4h"),
    loadPriceData: vi.fn(),
    setDailyLossLimit: vi.fn(),
    onOpenStrategies: vi.fn(),
    onAskKrell: vi.fn(),
    onOpenAgentLimits: vi.fn(),
    onWatchInAdvanced: vi.fn(),
    onOpenRehearsal: vi.fn(),
  };
}

function step(): string | null {
  return screen.getByTestId("run-guided").getAttribute("data-guided-step");
}

function next(): HTMLButtonElement {
  return screen.getByTestId("run-guided-next") as HTMLButtonElement;
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

it.each(PUBLIC)("walks a %s strategy from its market to a paper arm on that venue", async (venue, pair, name) => {
  const { client, fakes } = engine(venue, pair);
  render(<GuidedRun {...props(client, venue, pair)} />);

  // Strategy: the one market and the timeframe, by their names.
  const option = await screen.findByTestId("run-guided-strategy-rev-public");
  expect(option.textContent).toContain(`${name} · 4h`);
  fireEvent.click(within(option).getByRole("radio"));
  fireEvent.click(next());

  // Market: the revision's own market, already chosen, with its price source.
  expect(step()).toBe("market");
  expect(screen.queryByTestId("run-guided-no-market")).toBeNull();
  const choice = screen.getByTestId(`run-guided-market-${venue}-${pair}`);
  expect(choice.textContent).toBe(name);
  expect((within(choice).getByRole("radio") as HTMLInputElement).checked).toBe(true);
  expect(screen.getByTestId("run-guided-market-availability").textContent).toBe(
    "Scheduled public prices are available for this market.",
  );
  expect(screen.queryByTestId("run-guided-load-price-data")).toBeNull();
  expect(screen.getByTestId("run-guided-timeframe").textContent).toContain("4h, one price bar every 4 hours");
  expect(next().disabled).toBe(false);
  fireEvent.click(next());

  // Limits, then review: the market, its timeframe and its paper fee.
  expect(step()).toBe("limits");
  fireEvent.click(next());
  expect(step()).toBe("review");
  const review = screen.getByTestId("run-guided-review");
  expect(review.textContent).toContain(name);
  expect(review.textContent).toContain("4h, one price bar every 4 hours");
  const contract = screen.getByTestId("spot-contract").textContent ?? "";
  const row = expanded[venue];
  expect(contract).toContain(row.source);
  expect(contract).toContain(`${row.slippage_bps} bps slippage per fill`);
  if (row.fee_bps === null) {
    expect(contract).toContain(row.fee_basis);
    expect(contract).toContain("no figure known in advance");
    expect(contract).not.toMatch(/taker fee \d|\d+ bps per side|\b0% fee|null|NaN/);
  } else {
    expect(contract).toContain(`Simulated taker fee ${row.fee_bps} bps per side`);
  }
  await waitFor(() => {
    expect(screen.getByTestId("paper-run-summary").textContent).toContain(`${name} · 4h`);
  });

  // Arm: the same request as the Advanced form, for this venue.
  await waitFor(() => {
    expect((screen.getByTestId("run-guided-arm") as HTMLButtonElement).disabled).toBe(false);
  });
  await act(async () => {
    fireEvent.click(screen.getByTestId("run-guided-arm"));
  });
  expect(fakes.arm).toHaveBeenCalledTimes(1);
  expect(fakes.arm).toHaveBeenCalledWith({ revision_id: "rev-public", venue, mode: "paper", paper_balance: "1000" });
  await waitFor(() => {
    expect(step()).toBe("watch");
  });
  expect(screen.getByTestId("run-guided-watch-market").textContent).toContain(name);
});

it.each(PUBLIC)("shows a run already going on %s on the watch step after a reload", async (venue, pair, name) => {
  const { client } = engine(venue, pair, true);
  render(<GuidedRun {...props(client, venue, pair)} />);
  await waitFor(() => {
    expect(step()).toBe("watch");
  });
  expect(screen.getByTestId("run-guided-watch-market").textContent).toContain(name);
});

it.each(PUBLIC)("offers %s exactly where the Advanced arm form does: beside a revision whose market is on it", async (venue, pair) => {
  const row = draft(venue, pair);
  expect(armableMarkets(row)).toEqual([{ venue, pair }]);
  const advanced: PaperClient = {
    getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listOwnedDrafts: vi.fn().mockResolvedValue([row]),
    arm: vi.fn(),
  };
  render(<StatusPanel client={advanced} />);
  const select = (await screen.findByTestId("paper-arm-venue")) as HTMLSelectElement;
  await waitFor(() => {
    expect(Array.from(select.options, (option) => option.value)).toEqual([...GUIDED_VENUES, venue]);
  });

  // Another pair on the same venue is no registry v2 market, so the paper arm
  // would refuse it: Guided offers no market for it.
  expect(armableMarkets(draft(venue, "ETH-USDC"))).toEqual([]);
});

it("says what to do instead when a revision's market is on a public venue with a pair it doesn't list", async () => {
  const { client } = engine("hollaex", "ETH-USDT");
  const p = props(client, "hollaex", "ETH-USDT");
  render(<GuidedRun {...p} />);
  const option = await screen.findByTestId("run-guided-strategy-rev-public");
  fireEvent.click(within(option).getByRole("radio"));
  fireEvent.click(next());
  expect(screen.getByTestId("run-guided-no-market").textContent).toMatch(/pick another strategy or edit its market/i);
  fireEvent.click(screen.getByRole("button", { name: "Open Strategies" }));
  expect(p.onOpenStrategies).toHaveBeenCalledTimes(1);
});

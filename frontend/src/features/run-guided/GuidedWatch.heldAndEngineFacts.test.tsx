/**
 * Guided reads held buys as held, and names the run from the engine
 * (M39.36):
 *
 * - "New buys" reads the engine's daily-loss-limit read beside
 *   `entries_paused`: a limit hold is never "On";
 * - the runs list says "New buys held until 00:00 UTC (daily loss limit)";
 * - the strategy's label and the daily loss limit come from engine reads
 *   (the drafts read and the daily-loss-limit read), so both survive
 *   leaving Run and coming back.
 */
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  FleetArmedDeployment,
  FleetArmedView,
  PaperArmDraftSummary,
  PaperDailyLossLimit,
  PaperStatus,
} from "../paper/client";
import type { PaperHealth } from "../paper/paperHealth";
import type { PolicyRead } from "../settings/userPolicyClient";
import { GuidedRun, type GuidedRunProps } from "./GuidedRun";
import { RunsList, WatchRunFacts } from "./GuidedWatch";
import { entriesText, runEntriesText } from "./watchFacts";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const MARKET = { venue: "kraken", pair: "SOLUSD" };
const HELD = "New buys held until 00:00 UTC (daily loss limit)";

const DRAFT: PaperArmDraftSummary = {
  revision_id: "rev-sol",
  strategy_id: "my-sol-breakout",
  state: "validated",
  runnable: true,
  label: "SOL range breakout",
  pair: "SOLUSD",
  markets: [{ venue: "kraken", pair: "SOLUSD" }],
  timeframe: "1h",
};

function fleetRow(over: Partial<FleetArmedDeployment> = {}): FleetArmedDeployment {
  return {
    venue: "kraken",
    pair: "SOLUSD",
    mode: "paper",
    pack_id: "my-sol-breakout",
    entries_paused: false,
    last_tick_ts_ms: 1_772_492_400_000,
    last_tick_result: "24 ticks, last refusal daily_loss_limit",
    last_refusal_code: "daily_loss_limit",
    detail_href: "/?view=workstation&venue=kraken&pair=SOLUSD",
    ...over,
  };
}

function fleet(rows: FleetArmedDeployment[]): FleetArmedView {
  return { schema_version: "1", armed: rows.length > 0, armed_count: rows.length, deployments: rows };
}

function status(over: Partial<PaperStatus> = {}): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    entries_paused: false,
    mode: "paper",
    pack_id: "my-sol-breakout",
    armed_count: 1,
    ...over,
  };
}

function health(over: Partial<PaperHealth> = {}): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    pack_id: "my-sol-breakout",
    state: "held",
    held_reason: "daily_loss_limit",
    failure_code: null,
    last_check: 1772492400,
    last_success: 1772492400,
    scheduler_installed: true,
    scheduler_enabled: true,
    scheduler_error: false,
    ...over,
  };
}

function limitRead(over: Partial<PaperDailyLossLimit> = {}): PaperDailyLossLimit {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    mode: "paper",
    daily_loss_limit_pct: "5",
    limit_amount: "50",
    code: "daily_loss_limit",
    reason: null,
    ...over,
  };
}

const ALLOWED: PolicyRead = {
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

function watchClient(over: Record<string, unknown> = {}) {
  return {
    getStatus: vi.fn(async () => status()),
    getHealth: vi.fn(async () => health()),
    getPosition: vi.fn(async () => ({
      schema_version: "1",
      armed: true,
      venue: "kraken",
      pair: "SOLUSD",
      mode: "paper",
      free_cash: "882.6429752",
      holdings: [],
      as_of_run: null,
    })),
    getChart: vi.fn(async () => ({
      schema_version: "1",
      armed: true,
      venue: "kraken",
      pair: "SOLUSD",
      mode: "paper",
      pnl: [],
      position: [],
      marks: [],
    })),
    getDailyLossLimit: vi.fn(async () => limitRead()),
    ...over,
  };
}

function guidedProps(paperClient: GuidedRunProps["paperClient"]): GuidedRunProps {
  return {
    paperClient,
    packsClient: { listInstalled: vi.fn().mockResolvedValue([]) },
    libraryClient: { getJson: vi.fn() },
    loadPolicy: vi.fn().mockResolvedValue(ALLOWED),
    loadTimeframe: vi.fn().mockResolvedValue("1h"),
    setDailyLossLimit: vi.fn(),
    onOpenStrategies: vi.fn(),
    onAskKrell: vi.fn(),
    onOpenAgentLimits: vi.fn(),
    onWatchInAdvanced: vi.fn(),
    onOpenRehearsal: vi.fn(),
  };
}

describe("the watch step's words for held buys", () => {
  it("reads on, paused, held, and paused and held", () => {
    expect(entriesText(false, null)).toBe("On");
    expect(entriesText(true, null)).toBe("Paused. Selling and the stop keep working.");
    expect(entriesText(false, "daily_loss_limit")).toBe(
      "Held until 00:00 UTC (daily loss limit). Selling and the stop keep working.",
    );
    expect(entriesText(true, "daily_loss_limit")).toBe(
      "Paused, and held until 00:00 UTC (daily loss limit). Selling and the stop keep working.",
    );
    expect(runEntriesText(false, null)).toBe("New buys on");
    expect(runEntriesText(true, null)).toBe("New buys paused");
    expect(runEntriesText(false, "daily_loss_limit")).toBe(HELD);
    expect(runEntriesText(true, "daily_loss_limit")).toBe(
      "New buys paused and held until 00:00 UTC (daily loss limit)",
    );
  });
});

describe("WatchRunFacts", () => {
  it("says new buys are held while the daily loss limit holds them, never On", async () => {
    const client = watchClient();
    render(
      <WatchRunFacts
        client={client}
        market={MARKET}
        row={fleetRow()}
        label={null}
        lossLimit={null}
        loadTimeframe={vi.fn().mockResolvedValue("1h")}
        onGone={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain(
        "Held until 00:00 UTC (daily loss limit)",
      );
    });
    expect(screen.getByTestId("run-guided-watch-entries").textContent).not.toMatch(/On$/);
    expect(client.getDailyLossLimit).toHaveBeenCalledWith(MARKET);
    const check = screen.getByTestId("run-guided-watch-last-check").textContent ?? "";
    expect(check).toContain("The daily loss limit held a new buy.");
    expect(check).not.toMatch(/needs attention/i);
  });

  it("shows a pause and a limit hold together", async () => {
    const client = watchClient({ getStatus: vi.fn(async () => status({ entries_paused: true })) });
    render(
      <WatchRunFacts
        client={client}
        market={MARKET}
        row={fleetRow({ entries_paused: true })}
        label={null}
        lossLimit={null}
        loadTimeframe={vi.fn().mockResolvedValue("1h")}
        onGone={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain(
        "Paused, and held until 00:00 UTC (daily loss limit)",
      );
    });
  });

  it("names the strategy and its daily loss limit from the engine, not from what this screen armed", async () => {
    const client = watchClient({ getDailyLossLimit: vi.fn(async () => limitRead({ code: null })) });
    render(
      <WatchRunFacts
        client={client}
        market={MARKET}
        row={fleetRow()}
        label={null}
        lossLimit={null}
        strategies={[DRAFT]}
        loadTimeframe={vi.fn().mockResolvedValue("1h")}
        onGone={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-loss-limit").textContent).toContain("5%, set on this run");
    });
    const strategy = screen.getByTestId("run-guided-watch-strategy").textContent ?? "";
    expect(strategy).toContain("SOL range breakout");
    expect(strategy).toContain("my-sol-breakout");
    expect(screen.getByTestId("run-guided-watch-entries").textContent).toMatch(/On$/);
  });

  it("lets the engine's label and limit win over what this screen armed", async () => {
    const client = watchClient({ getDailyLossLimit: vi.fn(async () => limitRead({ code: null })) });
    render(
      <WatchRunFacts
        client={client}
        market={MARKET}
        row={fleetRow()}
        label="What this screen armed"
        lossLimit={{ kind: "set", pct: "10" }}
        strategies={[DRAFT]}
        loadTimeframe={vi.fn().mockResolvedValue("1h")}
        onGone={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-loss-limit").textContent).toContain("5%, set on this run");
    });
    expect(screen.getByTestId("run-guided-watch-loss-limit").textContent).not.toContain("10%");
    const strategy = screen.getByTestId("run-guided-watch-strategy").textContent ?? "";
    expect(strategy).toContain("SOL range breakout");
    expect(strategy).not.toContain("What this screen armed");
  });

  it("says Reading while the hold is read, never On", async () => {
    const client = watchClient({ getDailyLossLimit: vi.fn(() => new Promise<PaperDailyLossLimit>(() => undefined)) });
    render(
      <WatchRunFacts
        client={client}
        market={MARKET}
        row={fleetRow()}
        label={null}
        lossLimit={null}
        loadTimeframe={vi.fn().mockResolvedValue("1h")}
        onGone={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(client.getStatus).toHaveBeenCalled();
    });
    expect(screen.getByTestId("run-guided-watch-entries").textContent).toBe("New buysReading…");
  });

  it("says a hold isn't known when the limit can't be read, never a bare On", async () => {
    const client = watchClient({
      getDailyLossLimit: vi.fn().mockRejectedValue(new Error("daily loss limit read failed: 503")),
    });
    render(
      <WatchRunFacts
        client={client}
        market={MARKET}
        row={fleetRow()}
        label={null}
        lossLimit={null}
        loadTimeframe={vi.fn().mockResolvedValue("1h")}
        onGone={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-entries").textContent).toBe(
        "New buysOn. Whether the daily loss limit holds them couldn't be read.",
      );
    });
  });

  it("says the limit is off when the engine has none", async () => {
    const client = watchClient({
      getDailyLossLimit: vi.fn(async () => limitRead({ daily_loss_limit_pct: null, limit_amount: null, code: null })),
    });
    render(
      <WatchRunFacts
        client={client}
        market={MARKET}
        row={fleetRow()}
        label={null}
        lossLimit={null}
        loadTimeframe={vi.fn().mockResolvedValue("1h")}
        onGone={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-loss-limit").textContent).toBe(
        "Daily loss limitOff. New buys are never held for a daily loss.",
      );
    });
  });
});

describe("RunsList", () => {
  it("reads each run's hold from the engine", async () => {
    const getDailyLossLimit = vi.fn(async ({ venue, pair }: { venue: string; pair: string }) =>
      limitRead({ venue, pair, code: venue === "kraken" ? "daily_loss_limit" : null }),
    );
    render(
      <RunsList
        client={{ getDailyLossLimit }}
        runs={[
          fleetRow(),
          fleetRow({ venue: "binance", pair: "BTCUSDT", pack_id: "btc-sma", detail_href: "/?view=workstation" }),
        ]}
      />,
    );

    const items = within(screen.getByTestId("run-guided-runs")).getAllByRole("listitem");
    await waitFor(() => {
      expect(items[0].textContent).toContain(HELD);
    });
    expect(items[0].textContent).not.toContain("New buys on");
    expect(items[1].textContent).toContain("New buys on");
  });
});

describe("GuidedRun with several runs going", () => {
  it("reads each listed run's hold from the engine", async () => {
    const getDailyLossLimit = vi.fn(async ({ venue, pair }: { venue: string; pair: string }) =>
      limitRead({ venue, pair, code: venue === "kraken" ? "daily_loss_limit" : null }),
    );
    const client = {
      ...watchClient({ getDailyLossLimit }),
      listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
      listFleet: vi.fn().mockResolvedValue(
        fleet([
          fleetRow(),
          fleetRow({ venue: "binance", pair: "BTCUSDT", pack_id: "btc-sma", detail_href: "/?view=workstation" }),
        ]),
      ),
    };
    render(<GuidedRun {...guidedProps(client)} />);

    const list = await screen.findByTestId("run-guided-runs");
    const items = within(list).getAllByRole("listitem");
    await waitFor(() => {
      expect(items[0].textContent).toContain(HELD);
    });
    expect(items[1].textContent).toContain("New buys on");
    expect(getDailyLossLimit).toHaveBeenCalledWith({ venue: "kraken", pair: "SOLUSD" });
  });
});

describe("GuidedRun after leaving Run and coming back", () => {
  it("still names the strategy and its daily loss limit from the engine reads", async () => {
    const client = {
      ...watchClient(),
      listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
      listFleet: vi.fn().mockResolvedValue(fleet([fleetRow()])),
    };
    const first = render(<GuidedRun {...guidedProps(client)} />);
    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-strategy").textContent).toContain("SOL range breakout");
    });
    first.unmount();

    render(<GuidedRun {...guidedProps(client)} />);

    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-strategy").textContent).toContain("SOL range breakout");
    });
    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-loss-limit").textContent).toContain("5%, set on this run");
    });
    expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain(
      "Held until 00:00 UTC (daily loss limit)",
    );
  });
});

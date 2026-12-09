/**
 * One name for each thing (M41.15). The shipped Dual moving average starter,
 * armed on Kraken's BTC/USD (`kraken XXBTZUSD`), has the same strategy name
 * and the same market name on every screen that names it: Run (setup and
 * watch), Strategies and Operations, as the wizard and Home already call it.
 * Its slug and its venue symbol show only inside a closed Details. Money on
 * these screens is grouped: "1,000.00 USD", not "1000.00 USD".
 */
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DeploymentRow, OperationsClient, OperationsViewModel } from "../../features/operations/client";
import { OperationsView } from "../../features/operations/OperationsView";
import type { FleetArmedDeployment, PaperArmDraftSummary } from "../../features/paper/client";
import { GuidedRun, type GuidedRunProps } from "../../features/run-guided/GuidedRun";
import { RunsList, WatchRunFacts } from "../../features/run-guided/GuidedWatch";
import { ArmedRevisionView } from "../../features/strategies/ArmedRevisionView";
import { StarterPicker } from "../../features/strategies/StarterPicker";
import type { PolicyRead } from "../../features/settings/userPolicyClient";

const SLUG = "starter-dual-ma-crossover";
const SYMBOL = "XXBTZUSD";
const NAME = "Dual moving average";
const MARKET = "Kraken · BTC/USD";
const PACK_LABEL = "Dual MA crossover (educational example)";

const PACK = {
  schema_version: 1,
  id: SLUG,
  version: "1.0.0",
  label: PACK_LABEL,
  timeframe: "1h",
  indicators: { fast_sma: { fn: "sma", src: "close", len: 10 }, slow_sma: { fn: "sma", src: "close", len: 30 } },
  entry: ["fast_sma", "crosses_above", "slow_sma"],
  exit: ["fast_sma", "crosses_below", "slow_sma"],
  risk: { max_account_pct: 25, stop: { type: "pct", pct: 5 } },
  markets: [{ venue: "kraken", pair: SYMBOL }],
};

const DRAFT: PaperArmDraftSummary = {
  revision_id: "rev-starter",
  strategy_id: SLUG,
  state: "validated",
  runnable: true,
  label: PACK_LABEL,
  pair: SYMBOL,
  markets: [{ venue: "kraken", pair: SYMBOL }],
  timeframe: "1h",
};

const FLEET_ROW: FleetArmedDeployment = {
  venue: "kraken",
  pair: SYMBOL,
  mode: "paper",
  pack_id: SLUG,
  entries_paused: false,
  last_tick_ts_ms: null,
  last_tick_result: "",
  last_refusal_code: null,
  detail_href: `/?view=workstation&venue=kraken&pair=${SYMBOL}`,
};

/** The text a person reads without opening any Details. */
function visibleText(element: Element): string {
  const copy = element.cloneNode(true) as Element;
  for (const details of Array.from(copy.querySelectorAll("details"))) {
    details.remove();
  }
  return copy.textContent ?? "";
}

/** The slug and the symbol are behind a closed Details, and only there. */
function expectExactOnlyInDetails(element: Element): void {
  const shown = visibleText(element);
  expect(shown).not.toContain(SLUG);
  expect(shown).not.toContain(SYMBOL);
  const details = Array.from(element.querySelectorAll("details"));
  expect(details.length).toBeGreaterThan(0);
  for (const disclosure of details) {
    expect((disclosure as HTMLDetailsElement).open).toBe(false);
  }
  const hidden = details.map((disclosure) => disclosure.textContent ?? "").join(" ");
  expect(hidden.includes(SLUG) || hidden.includes(`kraken ${SYMBOL}`)).toBe(true);
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("Run's watch step", () => {
  it("names the starter and its market once, with the slug and symbol in Details, and groups the cash", async () => {
    const client = {
      getStatus: vi.fn(async () => ({
        schema_version: "1",
        armed: true,
        venue: "kraken",
        pair: SYMBOL,
        entries_paused: false,
        mode: "paper",
        pack_id: SLUG,
        armed_count: 1,
      })),
      getPosition: vi.fn(async () => ({
        schema_version: "1",
        armed: true,
        venue: "kraken",
        pair: SYMBOL,
        mode: "paper",
        free_cash: "1000.00",
        holdings: [],
        as_of_run: null,
      })),
    };
    render(
      <WatchRunFacts
        client={client}
        market={{ venue: "kraken", pair: SYMBOL }}
        row={FLEET_ROW}
        label={null}
        lossLimit={null}
        strategies={[DRAFT]}
        loadTimeframe={vi.fn().mockResolvedValue("1h")}
        onGone={vi.fn()}
      />,
    );
    const position = screen.getByTestId("run-guided-watch-position");
    await waitFor(() => {
      expect(position.textContent).toContain("1,000.00 USD of pretend cash");
    });
    const strategy = screen.getByTestId("run-guided-watch-strategy");
    await waitFor(() => {
      expect(visibleText(strategy)).toContain(NAME);
    });
    expect(visibleText(strategy)).not.toContain(PACK_LABEL);
    expectExactOnlyInDetails(strategy);
    const market = screen.getByTestId("run-guided-watch-market");
    expect(visibleText(market)).toContain(MARKET);
    expectExactOnlyInDetails(market);
  });

  it("names each run going the same way in the runs list", () => {
    render(<RunsList runs={[FLEET_ROW]} />);
    const run = screen.getByTestId(`run-guided-run-kraken-${SYMBOL}`);
    expect(visibleText(run)).toContain(NAME);
    expect(visibleText(run)).toContain(MARKET);
    expect(visibleText(run)).not.toContain(SLUG);
    expect(visibleText(run)).not.toContain(SYMBOL);
  });
});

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

function guidedProps(): GuidedRunProps {
  return {
    paperClient: { listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]) },
    packsClient: { listInstalled: vi.fn().mockResolvedValue([]) },
    libraryClient: {
      getJson: vi.fn(async (revisionId: string) => ({
        revision_id: revisionId,
        state: "validated" as const,
        bytes: JSON.stringify(PACK),
      })),
    },
    loadPolicy: vi.fn().mockResolvedValue(POLICY),
    onOpenStrategies: vi.fn(),
    onAskKrell: vi.fn(),
    onOpenAgentLimits: vi.fn(),
    onWatchInAdvanced: vi.fn(),
    onOpenRehearsal: vi.fn(),
  };
}

describe("Run's setup steps", () => {
  it("offers the starter by its one name and its market by its one name", async () => {
    render(<GuidedRun {...guidedProps()} />);
    const option = await screen.findByTestId("run-guided-strategy-rev-starter");
    expect(visibleText(option)).toContain(NAME);
    expect(visibleText(option)).toContain(`${MARKET} · 1h`);
    expect(visibleText(option)).not.toContain(PACK_LABEL);
    expect(visibleText(option)).not.toContain(SYMBOL);
  });
});

describe("Strategies", () => {
  it("heads the running starter with its one name and names its market once", () => {
    render(
      <ArmedRevisionView
        armed={{
          mode: "paper",
          venue: "kraken",
          pair: SYMBOL,
          packId: SLUG,
          label: PACK_LABEL,
          revision: { revision_id: "rev-starter", state: "deployed", bytes: JSON.stringify(PACK) },
          previouslyArmed: [],
        }}
        onMakeCopy={vi.fn()}
        onStartNew={vi.fn()}
      />,
    );
    expect(screen.getByTestId("strategies-armed-name").textContent).toBe(NAME);
    const facts = screen.getByTestId("strategies-armed-facts");
    expect(visibleText(facts)).toContain(MARKET);
    expectExactOnlyInDetails(facts);
  });

  it("names the starter the same way in the starter list", async () => {
    render(
      <StarterPicker
        onPick={vi.fn()}
        eager
        loadStarters={vi.fn().mockResolvedValue({
          schema_version: "1",
          catalogue_version: "1",
          examples: [
            {
              id: SLUG,
              label: "Dual moving-average crossover",
              description: "Educational example.",
              pack: PACK,
            },
          ],
        })}
      />,
    );
    const item = await screen.findByTestId(`starter-picker-item-${SLUG}`);
    expect(within(item).getByText(NAME)).toBeTruthy();
    expect(within(item).getByRole("button", { name: `Use ${NAME}` })).toBeTruthy();
  });
});

describe("Operations", () => {
  it("names the deployment's strategy and market once, never the bare slug", async () => {
    const deployment: DeploymentRow = {
      venue: "kraken",
      pair: SYMBOL,
      pack_id: SLUG,
      pack_version: "1",
      mode: "paper",
      entries_paused: false,
      promotion: { available: false, code: "live_promotion_owner_deferred" },
    };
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
      deployments: [deployment],
      alerts: [],
    };
    const client: OperationsClient = {
      getOperations: vi.fn().mockResolvedValue(view),
      promote: vi.fn(),
      pauseEntries: vi.fn(),
      resumeEntries: vi.fn(),
      engageKill: vi.fn(),
      releaseKill: vi.fn(),
      ackAlert: vi.fn(),
      getScheduler: vi.fn().mockResolvedValue({
        schema_version: "1",
        installed: false,
        enabled: false,
        last_error: null,
      }),
      installScheduler: vi.fn(),
      enableScheduler: vi.fn(),
    };
    render(<OperationsView client={client} />);
    const row = await screen.findByTestId(`ops-deployment-kraken-${SYMBOL}`);
    const identity = row.querySelector(".kbot-ops__deployment-identity") as Element;
    expect(visibleText(identity)).toContain(NAME);
    expect(visibleText(identity)).toContain(MARKET);
    expectExactOnlyInDetails(identity);
  });
});

/**
 * A strategy and a market read the same on every screen (M41.15). The
 * shipped Dual moving average starter, armed on Kraken's BTC/USD
 * (`kraken XXBTZUSD`), has the same strategy name and the same market name
 * on every screen that names it: Run (setup and watch), Strategies and
 * Operations, as the wizard and Home already call it. Its slug and its venue
 * symbol show only inside a closed Details. A starter the person saved under
 * a name of their own keeps that name wherever it is read, and the journal
 * splits a pair the way every other screen does. Money on these screens is
 * grouped: "1,000.00 USD", not "1000.00 USD".
 *
 * Run's market step shows the picked market's exact venue and symbol in a
 * Details under that choice, so it can be checked before arming, and an
 * unknown arm's alert has the sent market's in a Details beside it. A
 * strategy with no name but its slug shows the slug once, never again in
 * Details, and a run whose label isn't read yet reads by its slug, not by a
 * starter's title.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  DeploymentRow,
  JournalRecordRow,
  OperationsClient,
  OperationsViewModel,
} from "../../features/operations/client";
import { OperationsView } from "../../features/operations/OperationsView";
import { paperCommandLine } from "../../features/operations/paperCommandLine";
import type { PackRow } from "../../features/packs/client";
import type { FleetArmedDeployment, PaperArmDraftSummary } from "../../features/paper/client";
import { GuidedRun, type GuidedRunProps } from "../../features/run-guided/GuidedRun";
import { RunsList, WatchRunFacts } from "../../features/run-guided/GuidedWatch";
import { ArmedRevisionView } from "../../features/strategies/ArmedRevisionView";
import { StarterPicker } from "../../features/strategies/StarterPicker";
import type { PolicyRead } from "../../features/settings/userPolicyClient";
import { formatMarket } from "./marketName";

const SLUG = "starter-dual-ma-crossover";
const SYMBOL = "XXBTZUSD";
const NAME = "Dual moving average";
const MARKET = "Kraken · BTC/USD";
const PACK_LABEL = "Dual MA crossover (educational example)";
/** A name the person gave the starter when they saved it; it keeps the starter's id. */
const RENAMED = "My BTC 10/30";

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

  it("shows a strategy with no name but its slug once, with no Details repeating it", async () => {
    const client = {
      getStatus: vi.fn(async () => ({
        schema_version: "1",
        armed: true,
        venue: "kraken",
        pair: SYMBOL,
        entries_paused: false,
        mode: "paper",
        pack_id: "launch-dca",
        armed_count: 1,
      })),
    };
    render(
      <WatchRunFacts
        client={client}
        market={{ venue: "kraken", pair: SYMBOL }}
        row={{ ...FLEET_ROW, pack_id: "launch-dca" }}
        label={null}
        lossLimit={null}
        strategies={[]}
        loadTimeframe={vi.fn().mockResolvedValue("1h")}
        onGone={vi.fn()}
      />,
    );
    const strategy = screen.getByTestId("run-guided-watch-strategy");
    await waitFor(() => {
      expect(strategy.textContent).toContain("launch-dca");
    });
    expect(strategy.textContent?.split("launch-dca").length).toBe(2);
    expect(strategy.querySelector("details")).toBeNull();
  });

  it("names each run going the same way in the runs list", () => {
    render(<RunsList runs={[FLEET_ROW]} strategies={[DRAFT]} />);
    const run = screen.getByTestId(`run-guided-run-kraken-${SYMBOL}`);
    expect(visibleText(run)).toContain(NAME);
    expect(visibleText(run)).toContain(MARKET);
    expect(visibleText(run)).not.toContain(SLUG);
    expect(visibleText(run)).not.toContain(SYMBOL);
  });

  it("names a run in the runs list by its slug, once, while its label is unknown, never by a starter's title", () => {
    // No drafts read yet, or it failed: the runs row carries no label, and the
    // person may have saved this starter under a name of their own.
    for (const strategies of [undefined, null]) {
      render(<RunsList runs={[FLEET_ROW]} strategies={strategies} />);
      const run = screen.getByTestId(`run-guided-run-kraken-${SYMBOL}`);
      expect(visibleText(run)).not.toContain(NAME);
      expect(visibleText(run)).toContain(SLUG);
      expect(run.textContent?.split(SLUG).length).toBe(2);
      expect(visibleText(run)).toContain(MARKET);
      expect(screen.queryByTestId(`run-guided-run-details-kraken-${SYMBOL}-strategy-id`)).toBeNull();
      expect(screen.getByTestId(`run-guided-run-details-kraken-${SYMBOL}-market-id`).textContent).toContain(
        `kraken ${SYMBOL}`,
      );
      cleanup();
    }
  });

  it("names a run in the runs list by the label its saved strategy carries, as the watch facts do", () => {
    const drafted: PaperArmDraftSummary = {
      ...DRAFT,
      revision_id: "rev-trend",
      strategy_id: "my-trend",
      label: "Trend follow",
      pair: "SUIUSD",
      markets: [{ venue: "kraken", pair: "SUIUSD" }],
    };
    const renamed: PaperArmDraftSummary = { ...DRAFT, label: RENAMED };
    render(
      <RunsList
        runs={[FLEET_ROW, { ...FLEET_ROW, pair: "SUIUSD", pack_id: "my-trend", detail_href: "/?view=workstation" }]}
        strategies={[drafted, renamed]}
      />,
    );
    const trend = screen.getByTestId("run-guided-run-kraken-SUIUSD");
    expect(visibleText(trend)).toContain("Trend follow");
    expect(visibleText(trend)).not.toContain("my-trend");
    expect(visibleText(trend)).toContain("Kraken · SUI/USD");
    const starter = screen.getByTestId(`run-guided-run-kraken-${SYMBOL}`);
    expect(visibleText(starter)).toContain(RENAMED);
    expect(visibleText(starter)).not.toContain(NAME);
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

function guidedProps(drafts: PaperArmDraftSummary[] = [DRAFT], installed: PackRow[] = []): GuidedRunProps {
  return {
    paperClient: { listOwnedDrafts: vi.fn().mockResolvedValue(drafts) },
    packsClient: { listInstalled: vi.fn().mockResolvedValue(installed) },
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

function next(): void {
  fireEvent.click(screen.getByTestId("run-guided-next"));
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

  it("offers a starter the person saved under their own name by that name, and reviews it under that name", async () => {
    // The engine lists the newest revision first; Run offers that one, which the person renamed.
    const mine: PaperArmDraftSummary = { ...DRAFT, revision_id: "rev-mine", label: RENAMED };
    render(<GuidedRun {...guidedProps([mine, DRAFT])} />);
    const option = await screen.findByTestId("run-guided-strategy-rev-mine");
    expect(visibleText(option)).toContain(RENAMED);
    expect(visibleText(option)).not.toContain(NAME);
    expect(screen.queryByTestId("run-guided-strategy-rev-starter")).toBeNull();

    fireEvent.click(within(option).getByRole("radio"));
    next();
    next();
    await waitFor(() => {
      expect((screen.getByTestId("run-guided-next") as HTMLButtonElement).disabled).toBe(false);
    });
    next();
    const review = screen.getByTestId("run-guided-review");
    expect(visibleText(review)).toContain(RENAMED);
    expect(visibleText(review)).not.toContain(NAME);
    expect(visibleText(review)).toContain(MARKET);
    expectExactOnlyInDetails(review);
  });

  it("shows an installed pack with no name but its slug once, with no Details repeating it", async () => {
    const installed: PackRow[] = [
      { bucket: "installed", pack_id: "launch-dca", version: "1.2.0", permissions: [], rollback_ref: null },
      { bucket: "installed", pack_id: SLUG, version: "1.0.0", permissions: [], rollback_ref: null },
    ];
    render(<GuidedRun {...guidedProps([DRAFT], installed)} />);
    const section = await screen.findByTestId("run-guided-installed");
    const [unnamed, starter] = within(section).getAllByRole("listitem");
    expect(unnamed.textContent?.split("launch-dca").length).toBe(2);
    expect(unnamed.querySelector("details")).toBeNull();
    expect(visibleText(starter)).toContain(NAME);
    expectExactOnlyInDetails(starter);
  });

  it("shows the picked market by its one name, with its exact venue and symbol in a closed Details under that choice", async () => {
    const twoMarkets: PaperArmDraftSummary = {
      ...DRAFT,
      markets: [
        { venue: "kraken", pair: SYMBOL },
        { venue: "coinbase", pair: "BTC-USD" },
      ],
    };
    render(<GuidedRun {...guidedProps([twoMarkets])} />);
    fireEvent.click(within(await screen.findByTestId("run-guided-strategy-rev-starter")).getByRole("radio"));
    next();
    expect(screen.getByTestId("run-guided").getAttribute("data-guided-step")).toBe("market");

    const kraken = screen.getByTestId(`run-guided-market-kraken-${SYMBOL}`);
    const coinbase = screen.getByTestId("run-guided-market-coinbase-BTC-USD");
    const krakenRadio = within(kraken).getByRole("radio") as HTMLInputElement;
    const coinbaseRadio = within(coinbase).getByRole("radio") as HTMLInputElement;
    expect(krakenRadio.checked).toBe(true);
    // The choice reads by its one name; its exact venue and symbol are not in the choice itself.
    expect(kraken.textContent).toBe(MARKET);
    expect(kraken.querySelector("details")).toBeNull();

    const details = screen.getByTestId("run-guided-market-details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(kraken.nextElementSibling?.contains(details)).toBe(true);
    expect(within(details).getByText(`kraken ${SYMBOL}`).tagName).toBe("CODE");
    expect(within(details).getByRole("button", { name: `Copy venue symbol kraken ${SYMBOL}` })).toBeTruthy();
    expect(screen.queryByTestId("run-guided-market-details-strategy-id")).toBeNull();

    // Opening Details picks no market.
    fireEvent.click(within(details).getByText("Details"));
    expect(krakenRadio.checked).toBe(true);
    expect(coinbaseRadio.checked).toBe(false);

    // Details follows the picked market, with that market's exact venue and symbol.
    fireEvent.click(coinbaseRadio);
    expect(coinbaseRadio.checked).toBe(true);
    const moved = screen.getAllByTestId("run-guided-market-details");
    expect(moved).toHaveLength(1);
    expect(coinbase.nextElementSibling?.contains(moved[0])).toBe(true);
    expect(moved[0].textContent).toContain("coinbase BTC-USD");
    expect(moved[0].textContent).not.toContain(SYMBOL);
    expect(coinbase.textContent).toBe("Coinbase · BTC/USD");
  });

  it("names the market an unknown arm was sent for by its one name, with that market's exact venue and symbol in Details beside the alert", async () => {
    const twoMarkets: PaperArmDraftSummary = {
      ...DRAFT,
      markets: [
        { venue: "kraken", pair: SYMBOL },
        { venue: "coinbase", pair: "BTC-USD" },
      ],
    };
    const arm = vi.fn().mockRejectedValue(new Error("network down"));
    const getStatus = vi.fn(async () => ({ schema_version: "1", armed: false }));
    const props = guidedProps([twoMarkets]);
    render(
      <GuidedRun
        {...props}
        paperClient={{
          ...props.paperClient,
          listFleet: vi.fn(async () => ({ schema_version: "1", armed: false, armed_count: 0, deployments: [] })),
          arm,
          getStatus,
        }}
      />,
    );
    const step = (): string | null => screen.getByTestId("run-guided").getAttribute("data-guided-step");
    const toReview = async (): Promise<void> => {
      next();
      await waitFor(() => {
        expect((screen.getByTestId("run-guided-next") as HTMLButtonElement).disabled).toBe(false);
      });
      next();
      expect(step()).toBe("review");
    };
    fireEvent.click(within(await screen.findByTestId("run-guided-strategy-rev-starter")).getByRole("radio"));
    next();
    await toReview();
    await waitFor(() => {
      expect((screen.getByTestId("run-guided-arm") as HTMLButtonElement).disabled).toBe(false);
    });
    await act(async () => {
      fireEvent.click(screen.getByTestId("run-guided-arm"));
    });

    const unknown = await screen.findByTestId("run-guided-arm-unknown");
    expect(unknown.textContent).toContain(`the run on ${MARKET} started`);
    expect(unknown.textContent).not.toContain(SYMBOL);
    const sent = screen.getByTestId("run-guided-arm-sent-market-details") as HTMLDetailsElement;
    expect(sent.open).toBe(false);
    // Beside the alert, not inside it, so the alert reads as before.
    expect(unknown.contains(sent)).toBe(false);
    expect(unknown.nextElementSibling).toBe(sent);
    expect(within(sent).getByText(`kraken ${SYMBOL}`).tagName).toBe("CODE");

    // Another market picked since: Details still names the market the arm was sent for.
    fireEvent.click(screen.getByTestId("run-guided-back"));
    fireEvent.click(screen.getByTestId("run-guided-back"));
    expect(step()).toBe("market");
    fireEvent.click(within(screen.getByTestId("run-guided-market-coinbase-BTC-USD")).getByRole("radio"));
    await toReview();
    expect(within(screen.getByTestId("run-guided-review-market-details")).getByText("coinbase BTC-USD")).toBeTruthy();
    const stillSent = screen.getByTestId("run-guided-arm-sent-market-details");
    expect(stillSent.textContent).toContain(`kraken ${SYMBOL}`);
    expect(stillSent.textContent).not.toContain("coinbase");

    await act(async () => {
      fireEvent.click(within(screen.getByTestId("run-guided-arm-unknown")).getByRole("button", { name: "Check the run" }));
    });
    const notStarted = await screen.findByTestId("run-guided-arm-not-started");
    expect(notStarted.textContent).toBe(`No run started on ${MARKET}. You can arm again.`);
    const afterCheck = screen.getByTestId("run-guided-arm-sent-market-details");
    expect(notStarted.contains(afterCheck)).toBe(false);
    expect(notStarted.nextElementSibling).toBe(afterCheck);
    expect(afterCheck.textContent).toContain(`kraken ${SYMBOL}`);
    expect(getStatus).toHaveBeenCalledWith({ venue: "kraken", pair: SYMBOL });
    expect(getStatus).not.toHaveBeenCalledWith({ venue: "coinbase", pair: "BTC-USD" });
    expect(arm).toHaveBeenCalledTimes(1);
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

  it("heads a running starter the person renamed with the person's own name", () => {
    render(
      <ArmedRevisionView
        armed={{
          mode: "paper",
          venue: "kraken",
          pair: SYMBOL,
          packId: SLUG,
          label: RENAMED,
          revision: {
            revision_id: "rev-mine",
            state: "deployed",
            bytes: JSON.stringify({ ...PACK, label: RENAMED }),
          },
          previouslyArmed: [],
        }}
        onMakeCopy={vi.fn()}
        onStartNew={vi.fn()}
      />,
    );
    expect(screen.getByTestId("strategies-armed-name").textContent).toBe(RENAMED);
  });

  it("shows a running strategy with no name but its slug once in its facts, with no Details repeating it", () => {
    render(
      <ArmedRevisionView
        armed={{
          mode: "paper",
          venue: "kraken",
          pair: SYMBOL,
          packId: "launch-dca",
          label: "launch-dca",
          revision: null,
          previouslyArmed: [],
        }}
        onMakeCopy={vi.fn()}
        onStartNew={vi.fn()}
      />,
    );
    expect(screen.getByTestId("strategies-armed-name").textContent).toBe("launch-dca");
    const packId = screen.getByTestId("strategies-armed-pack-id");
    expect(packId.textContent).toBe("launch-dca");
    const strategy = packId.closest("dd") as Element;
    expect(strategy.textContent).toBe("launch-dca");
    expect(strategy.querySelector("details")).toBeNull();
    expect(screen.queryByTestId("strategies-armed-strategy-details")).toBeNull();
    // The market's exact venue and symbol stay in their own Details.
    expect(screen.getByTestId("strategies-armed-market-details").textContent).toContain(`kraken ${SYMBOL}`);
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

function operationsClient(deployment: DeploymentRow): OperationsClient {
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
  return {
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
}

const DEPLOYMENT: DeploymentRow = {
  venue: "kraken",
  pair: SYMBOL,
  pack_id: SLUG,
  pack_version: "1",
  mode: "paper",
  entries_paused: false,
  promotion: { available: false, code: "live_promotion_owner_deferred" },
};

describe("Operations", () => {
  it("names the deployment's strategy and market once, never the bare slug", async () => {
    render(<OperationsView client={operationsClient(DEPLOYMENT)} />);
    const row = await screen.findByTestId(`ops-deployment-kraken-${SYMBOL}`);
    const identity = row.querySelector(".kbot-ops__deployment-identity") as Element;
    expect(visibleText(identity)).toContain(NAME);
    expect(visibleText(identity)).toContain(MARKET);
    expectExactOnlyInDetails(identity);
  });

  it("shows a deployment's strategy with no name but its slug once, with only the market in Details", async () => {
    render(<OperationsView client={operationsClient({ ...DEPLOYMENT, pack_id: "launch-dca" })} />);
    const row = await screen.findByTestId(`ops-deployment-kraken-${SYMBOL}`);
    const identity = row.querySelector(".kbot-ops__deployment-identity") as Element;
    expect(identity.textContent?.split("launch-dca").length).toBe(2);
    expect(visibleText(identity)).toContain("launch-dca");
    expect(visibleText(identity)).toContain(MARKET);
    expect(screen.queryByTestId(`ops-deployment-details-kraken-${SYMBOL}-strategy-id`)).toBeNull();
    expect(screen.getByTestId(`ops-deployment-details-kraken-${SYMBOL}-market-id`).textContent).toContain(
      `kraken ${SYMBOL}`,
    );
  });

  it("names a market in the journal with the same pair as every other screen", () => {
    for (const [venue, pair, shown] of [
      ["kraken", SYMBOL, "BTC/USD"],
      ["kraken", "SUIUSD", "SUI/USD"],
      ["kraken", "XBTUSD", "BTC/USD"],
      ["okx", "SOLUSDT", "SOL/USDT"],
      ["coinbase", "ETH-USD", "ETH/USD"],
    ] as const) {
      const receipt: JournalRecordRow = {
        ts: 1_800_000_000,
        kind: "paper_command",
        venue,
        pack: SLUG,
        bar_ts: 0,
        mode: "paper",
        detail: { actor: "person", mode: "paper", venue, pair, command: "disarm", code: "disarmed", outcome: "applied" },
      };
      const market = formatMarket({ venue, pair });
      expect(market.endsWith(` · ${shown}`)).toBe(true);
      expect(paperCommandLine(receipt)).toBe(`Stopped ${shown} on ${market.split(" · ")[0]} (paper)`);
    }
  });
});

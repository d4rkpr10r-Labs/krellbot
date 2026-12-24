/**
 * Home and Operations name an armed run's strategy the way Run and
 * Strategies do (M41.15). Their run rows carry only the strategy's id, so
 * each reads the saved strategies Guided Run already reads
 * (`GET /api/v1/strategies/drafts`) and names the run by the label of the
 * newest runnable revision of that strategy on the run's market: a drafted
 * `my-trend` saved as "Trend follow" reads "Trend follow", and a starter the
 * person saved under their own name keeps that name. The id stays one step
 * away: in a closed Details on Operations, and in the name's title on Home,
 * whose hero keeps its height. Until that read answers, when it fails, or
 * with no reader, the run is named by its id alone, as before.
 */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DeploymentRow, OperationsClient, OperationsViewModel } from "../../features/operations/client";
import { OperationsView } from "../../features/operations/OperationsView";
import type { PaperArmDraftSummary, PaperClient } from "../../features/paper/client";
import { AppHome } from "../../shell/AppHome";

const STARTER = "starter-dual-ma-crossover";
const STARTER_TITLE = "Dual moving average";
const STARTER_PACK_LABEL = "Dual MA crossover (educational example)";

function run(packId: string, pair = "SOLUSD", venue = "kraken"): DeploymentRow {
  return {
    venue,
    pair,
    pack_id: packId,
    pack_version: "1.0.0",
    mode: "paper",
    entries_paused: false,
    promotion: { available: false, code: "live_promotion_owner_deferred" },
  };
}

function draft(
  strategyId: string,
  label: string,
  over: Partial<PaperArmDraftSummary> = {},
): PaperArmDraftSummary {
  return {
    revision_id: `rev-${strategyId}-${label}`,
    strategy_id: strategyId,
    state: "validated",
    runnable: true,
    label,
    pair: "SOLUSD",
    markets: [{ venue: "kraken", pair: "SOLUSD" }],
    timeframe: "1h",
    ...over,
  };
}

function paperClient(listOwnedDrafts: PaperClient["listOwnedDrafts"]): PaperClient {
  return {
    getStatus: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listOwnedDrafts,
  };
}

/** The text a person reads without opening any Details. */
function visibleText(element: Element): string {
  const copy = element.cloneNode(true) as Element;
  for (const details of Array.from(copy.querySelectorAll("details"))) {
    details.remove();
  }
  return copy.textContent ?? "";
}

function homeLine(): HTMLElement {
  return screen.getByTestId("app-home-active-paper");
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("Home's paper run line", () => {
  it("names a drafted strategy by the label it was saved with, with its id one hover away in a title", async () => {
    const list = vi.fn().mockResolvedValue([draft("my-trend", "Trend follow")]);
    render(<AppHome onNavigate={() => {}} armedPaperRuns={[run("my-trend")]} paperClient={paperClient(list)} />);
    await waitFor(() => {
      expect(visibleText(homeLine())).toContain("Trend follow");
    });
    expect(homeLine().textContent).not.toContain("my-trend");
    const name = screen.getByTestId("app-home-active-paper-name");
    expect(name.textContent).toBe("Trend follow");
    expect(name.getAttribute("title")).toBe("Strategy id my-trend");
    // Home's hero keeps its height: no Details is added to it.
    expect(screen.getByTestId("app-home").querySelector("details")).toBeNull();
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("names a starter the person saved under their own name by that name, not the starter's title", async () => {
    const list = vi.fn().mockResolvedValue([draft(STARTER, "My SOL 10/30")]);
    render(<AppHome onNavigate={() => {}} armedPaperRuns={[run(STARTER)]} paperClient={paperClient(list)} />);
    await waitFor(() => {
      expect(visibleText(homeLine())).toContain("My SOL 10/30");
    });
    expect(visibleText(homeLine())).not.toContain(STARTER_TITLE);
  });

  it("keeps a shipped starter's one name when its saved label is the one it shipped with", async () => {
    const list = vi.fn().mockResolvedValue([draft(STARTER, STARTER_PACK_LABEL)]);
    render(<AppHome onNavigate={() => {}} armedPaperRuns={[run(STARTER)]} paperClient={paperClient(list)} />);
    await waitFor(() => {
      expect(list).toHaveBeenCalledTimes(1);
    });
    await waitFor(() => {
      expect(visibleText(homeLine())).toContain(STARTER_TITLE);
    });
    expect(visibleText(homeLine())).not.toContain(STARTER_PACK_LABEL);
    expect(visibleText(homeLine())).not.toContain(STARTER);
  });

  it("names the run by its id alone until the read answers, and keeps that when the read fails", async () => {
    let fail: (reason: Error) => void = () => {};
    const list = vi.fn(
      () =>
        new Promise<PaperArmDraftSummary[]>((_resolve, reject) => {
          fail = reject;
        }),
    );
    render(<AppHome onNavigate={() => {}} armedPaperRuns={[run("my-trend")]} paperClient={paperClient(list)} />);
    expect(visibleText(homeLine())).toContain("my-trend");
    fail(new Error("drafts list failed: 503"));
    await Promise.resolve();
    await Promise.resolve();
    expect(visibleText(homeLine())).toContain("my-trend");
    expect(visibleText(homeLine())).not.toContain("Trend follow");
    // A slug-only name shows once, with no title repeating it.
    expect(screen.getByTestId("app-home-active-paper-name").hasAttribute("title")).toBe(false);
  });

  it("reads the saved strategies again when another strategy is armed, not on every read of the same runs", async () => {
    const list = vi
      .fn()
      .mockResolvedValueOnce([draft("my-trend", "Trend follow")])
      .mockResolvedValueOnce([
        draft("my-trend", "Trend follow"),
        draft("my-breakout", "Breakout", { pair: "ETHUSD", markets: [{ venue: "kraken", pair: "ETHUSD" }] }),
      ]);
    const client = paperClient(list);
    const { rerender } = render(
      <AppHome onNavigate={() => {}} armedPaperRuns={[run("my-trend")]} paperClient={client} />,
    );
    await waitFor(() => {
      expect(visibleText(homeLine())).toContain("Trend follow");
    });
    // The same runs, read again: no new read.
    rerender(<AppHome onNavigate={() => {}} armedPaperRuns={[run("my-trend")]} paperClient={client} />);
    expect(list).toHaveBeenCalledTimes(1);
    // A strategy armed since: one new read, which names it.
    rerender(
      <AppHome
        onNavigate={() => {}}
        armedPaperRuns={[run("my-breakout", "ETHUSD"), run("my-trend")]}
        paperClient={client}
      />,
    );
    await waitFor(() => {
      expect(visibleText(homeLine())).toContain("Breakout");
    });
    expect(visibleText(homeLine())).not.toContain("my-breakout");
    expect(list).toHaveBeenCalledTimes(2);
  });
});

function operationsClient(deployments: DeploymentRow[]): OperationsClient {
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
    deployments,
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

describe("Operations' deployment row", () => {
  it("names a drafted strategy by the label it was saved with, with its id and venue symbol in a closed Details", async () => {
    const list = vi.fn().mockResolvedValue([draft("my-trend", "Trend follow")]);
    render(
      <OperationsView client={operationsClient([run("my-trend")])} paperClient={paperClient(list)} />,
    );
    const row = await screen.findByTestId("ops-deployment-kraken-SOLUSD");
    const identity = row.querySelector(".kbot-ops__deployment-identity") as Element;
    await waitFor(() => {
      expect(visibleText(identity)).toContain("Trend follow");
    });
    expect(visibleText(identity)).not.toContain("my-trend");
    expect(visibleText(identity)).toContain("Kraken · SOL/USD");
    expect(screen.getByTestId("ops-deployment-details-kraken-SOLUSD-strategy-id").textContent).toContain("my-trend");
    expect(screen.getByTestId("ops-deployment-details-kraken-SOLUSD-market-id").textContent).toContain(
      "kraken SOLUSD",
    );
    expect((screen.getByTestId("ops-deployment-details-kraken-SOLUSD") as HTMLDetailsElement).open).toBe(false);
  });

  it("names a starter the person saved under their own name by that name", async () => {
    const list = vi.fn().mockResolvedValue([draft(STARTER, "My SOL 10/30")]);
    render(<OperationsView client={operationsClient([run(STARTER)])} paperClient={paperClient(list)} />);
    const row = await screen.findByTestId("ops-deployment-kraken-SOLUSD");
    const identity = row.querySelector(".kbot-ops__deployment-identity") as Element;
    await waitFor(() => {
      expect(visibleText(identity)).toContain("My SOL 10/30");
    });
    expect(visibleText(identity)).not.toContain(STARTER_TITLE);
  });

  it("names each row by its own strategy and market, as Home and Run do", async () => {
    const list = vi.fn().mockResolvedValue([
      draft("my-trend", "Trend follow"),
      draft("my-breakout", "Breakout", { pair: "ETHUSD", markets: [{ venue: "kraken", pair: "ETHUSD" }] }),
    ]);
    render(
      <OperationsView
        client={operationsClient([run("my-trend"), run("my-breakout", "ETHUSD")])}
        paperClient={paperClient(list)}
      />,
    );
    const trend = await screen.findByTestId("ops-deployment-kraken-SOLUSD");
    const breakout = screen.getByTestId("ops-deployment-kraken-ETHUSD");
    await waitFor(() => {
      expect(visibleText(trend.querySelector(".kbot-ops__deployment-identity") as Element)).toContain("Trend follow");
    });
    expect(visibleText(breakout.querySelector(".kbot-ops__deployment-identity") as Element)).toContain("Breakout");
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("names a row only by a runnable revision of its strategy that trades the row's market, as Run does", async () => {
    const list = vi.fn().mockResolvedValue([
      // The newest runnable revision of my-trend trades Coinbase, not the row's Kraken market.
      draft("my-trend", "Coinbase copy", { pair: "SOL-USD", markets: [{ venue: "coinbase", pair: "SOL-USD" }] }),
      draft("my-trend", "Unchecked edit", { runnable: false, state: "draft" }),
      draft("my-breakout", "Breakout", { pair: "ETHUSD", markets: [{ venue: "kraken", pair: "ETHUSD" }] }),
    ]);
    render(
      <OperationsView
        client={operationsClient([run("my-trend"), run("my-breakout", "ETHUSD")])}
        paperClient={paperClient(list)}
      />,
    );
    const trend = await screen.findByTestId("ops-deployment-kraken-SOLUSD");
    const breakout = screen.getByTestId("ops-deployment-kraken-ETHUSD");
    // The read has landed: the row it names reads by its label.
    await waitFor(() => {
      expect(visibleText(breakout.querySelector(".kbot-ops__deployment-identity") as Element)).toContain("Breakout");
    });
    const trendIdentity = visibleText(trend.querySelector(".kbot-ops__deployment-identity") as Element);
    expect(trendIdentity).toContain("my-trend");
    expect(trendIdentity).not.toMatch(/Coinbase copy|Unchecked edit/);
  });
});

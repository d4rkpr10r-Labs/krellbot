/**
 * Guided shows money like money (M39.41): the watch step rounds pretend
 * cash and the P&L to the quote's cents and a held quantity only past 8
 * places, with the exact engine text in a `title`; the limits step rounds
 * its "about" amounts to cents, half to even, without ".00". Fixture
 * numbers only, not market performance.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperArmDraftSummary, PaperChart, PaperPosition, PaperStatus } from "../paper/client";
import type { PolicyRead } from "../settings/userPolicyClient";
import { GuidedRun, type GuidedRunProps } from "./GuidedRun";
import { WatchRunFacts } from "./GuidedWatch";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

beforeEach(() => {
  window.localStorage.clear();
});

const MARKET = { venue: "kraken", pair: "SOLUSD" };

function watchClient(pnl: string, qty: string, cash = "500") {
  return {
    getStatus: vi.fn(
      async (): Promise<PaperStatus> => ({
        schema_version: "1",
        armed: true,
        venue: "kraken",
        pair: "SOLUSD",
        entries_paused: false,
        mode: "paper",
        pack_id: "my-sol-breakout",
      }),
    ),
    getPosition: vi.fn(
      async (): Promise<PaperPosition> => ({
        schema_version: "1",
        armed: true,
        venue: "kraken",
        pair: "SOLUSD",
        mode: "paper",
        free_cash: cash,
        holdings: [{ symbol: "SOL", qty }],
        as_of_run: null,
      }),
    ),
    getChart: vi.fn(
      async (): Promise<PaperChart> => ({
        schema_version: "1",
        armed: true,
        venue: "kraken",
        pair: "SOLUSD",
        mode: "paper",
        pnl: [{ ts_ms: 1, value: pnl }],
        position: [],
        marks: [],
      }),
    ),
  };
}

function renderWatch(pnl: string, qty: string, cash?: string): void {
  render(
    <WatchRunFacts
      client={watchClient(pnl, qty, cash)}
      market={MARKET}
      row={null}
      label={null}
      lossLimit={null}
      loadTimeframe={vi.fn().mockResolvedValue("1h")}
      onGone={vi.fn()}
    />,
  );
}

describe("the Guided watch step rounds money for the screen", () => {
  it("shows the P&L in cents and rounds a quantity past 8 places, with the exact engine text in the title", async () => {
    renderWatch("-117.3570248", "2.156440004");

    const pnl = screen.getByTestId("run-guided-watch-pnl");
    await waitFor(() => expect(pnl.textContent).toContain("-117.36 USD at the last simulated trade"));
    expect(pnl.textContent).not.toContain("117.3570248");
    expect(within(pnl).getByTitle("-117.3570248 USD at the last simulated trade")).toBeTruthy();

    const position = screen.getByTestId("run-guided-watch-position");
    await waitFor(() => expect(position.textContent).toContain("Holding 2.15644 SOL"));
    expect(position.querySelector("[title*='2.156440004 SOL']")).not.toBeNull();
  });

  it("shows a quantity with 8 places or fewer exactly as the engine sends it", async () => {
    renderWatch("1", "0.00540");
    const position = screen.getByTestId("run-guided-watch-position");
    await waitFor(() => expect(position.textContent).toContain("Holding 0.00540 SOL"));
  });

  it("says a P&L under a cent is a loss or a gain under 0.01, never 0.00 or -0.00", async () => {
    renderWatch("-0.004", "1");

    const pnl = screen.getByTestId("run-guided-watch-pnl");
    await waitFor(() => expect(pnl.textContent).toContain("A loss under 0.01 USD at the last simulated trade"));
    expect(within(pnl).getByTitle("-0.004 USD at the last simulated trade")).toBeTruthy();

    cleanup();
    renderWatch("0.004", "1");
    const gain = screen.getByTestId("run-guided-watch-pnl");
    await waitFor(() => expect(gain.textContent).toContain("A gain under 0.01 USD at the last simulated trade"));
    expect(within(gain).getByTitle("0.004 USD at the last simulated trade")).toBeTruthy();
  });

  it("rounds pretend cash to cents, and pads a whole balance to 1000.00", async () => {
    renderWatch("1", "2.5", "882.6429752");
    const position = screen.getByTestId("run-guided-watch-position");
    await waitFor(() => expect(position.textContent).toContain("Holding 2.5 SOL, with 882.64 USD of pretend cash left"));
    expect(within(position).getByTitle("Holding 2.5 SOL, with 882.6429752 USD of pretend cash left")).toBeTruthy();

    cleanup();
    render(
      <WatchRunFacts
        client={{
          ...watchClient("1", "1"),
          getPosition: vi.fn(
            async (): Promise<PaperPosition> => ({
              schema_version: "1",
              armed: true,
              venue: "kraken",
              pair: "SOLUSD",
              mode: "paper",
              free_cash: "1000",
              holdings: [],
              as_of_run: null,
            }),
          ),
        }}
        market={MARKET}
        row={null}
        label={null}
        lossLimit={null}
        loadTimeframe={vi.fn().mockResolvedValue("1h")}
        onGone={vi.fn()}
      />,
    );
    await waitFor(() =>
      expect(screen.getByTestId("run-guided-watch-position").textContent).toContain(
        "No open position. 1,000.00 USD of pretend cash.",
      ),
    );
  });

  it("capitalises pretend cash under a cent when it opens a sentence", async () => {
    render(
      <WatchRunFacts
        client={{
          ...watchClient("1", "1"),
          getPosition: vi.fn(
            async (): Promise<PaperPosition> => ({
              schema_version: "1",
              armed: true,
              venue: "kraken",
              pair: "SOLUSD",
              mode: "paper",
              free_cash: "0.004",
              holdings: [],
              as_of_run: null,
            }),
          ),
        }}
        market={MARKET}
        row={null}
        label={null}
        lossLimit={null}
        loadTimeframe={vi.fn().mockResolvedValue("1h")}
        onGone={vi.fn()}
      />,
    );
    const position = screen.getByTestId("run-guided-watch-position");
    await waitFor(() => expect(position.textContent).toContain("No open position. Under 0.01 USD of pretend cash."));
    expect(within(position).getByTitle("No open position. 0.004 USD of pretend cash.")).toBeTruthy();
  });

  it("leaves the title off when nothing was rounded", async () => {
    renderWatch("12.50", "3");

    const pnl = screen.getByTestId("run-guided-watch-pnl");
    await waitFor(() => expect(pnl.textContent).toContain("12.50 USD at the last simulated trade"));
    expect(pnl.querySelector("[title]")).toBeNull();
  });
});

const DRAFT: PaperArmDraftSummary = {
  revision_id: "rev-trend",
  strategy_id: "trend",
  state: "validated",
  runnable: true,
  label: "Trend follow",
  pair: "SUIUSD",
  markets: [{ venue: "kraken", pair: "SUIUSD" }],
  timeframe: "1h",
};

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
        bytes: JSON.stringify({ id: "p", risk: { max_account_pct: 25, stop: { kind: "pct", pct: 5 } } }),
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

describe("the Guided limits step rounds its approximate amounts", () => {
  it("drops an about-amount that would be under a cent, never 'about under 0.01'", async () => {
    render(<GuidedRun {...guidedProps()} />);
    const option = await screen.findByTestId("run-guided-strategy-rev-trend");
    fireEvent.click(within(option).getByRole("radio"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));

    fireEvent.change(screen.getByTestId("run-guided-balance"), { target: { value: "0.01" } });
    fireEvent.change(screen.getByTestId("run-guided-loss-limit"), { target: { value: "1" } });
    // 25% of 0.01 and 1% of 0.01 are both under a cent: the amount clauses are left out.
    await waitFor(() =>
      expect(screen.getByTestId("run-guided-risk-cap").textContent).toContain(
        "This strategy puts at most 25% of the balance into each buy. Later buys",
      ),
    );
    const explain = screen.getByTestId("run-guided-loss-limit-explain").textContent ?? "";
    expect(explain).toBe(
      "If today's losses reach this share of the balance, the run stops buying until 00:00 UTC. Selling and stops keep working. Leave it empty for no limit.",
    );
    for (const text of [screen.getByTestId("run-guided-risk-cap").textContent ?? "", explain]) {
      expect(text).not.toMatch(/under 0\.01/);
    }
  });

  it("rounds an about-amount to cents half to even and drops .00 for a whole amount", async () => {
    render(<GuidedRun {...guidedProps()} />);
    const option = await screen.findByTestId("run-guided-strategy-rev-trend");
    fireEvent.click(within(option).getByRole("radio"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));

    fireEvent.change(screen.getByTestId("run-guided-balance"), { target: { value: "1234.5" } });
    // 25% of 1234.5 is 308.625 exactly: a tie, so it rounds to the even 308.62.
    await waitFor(() =>
      expect(screen.getByTestId("run-guided-risk-cap").textContent).toContain("about 308.62 at the start"),
    );
    fireEvent.change(screen.getByTestId("run-guided-balance"), { target: { value: "999.99" } });
    fireEvent.change(screen.getByTestId("run-guided-loss-limit"), { target: { value: "7.5" } });
    // 25% of 999.99 is 249.9975 and 7.5% is 74.99925: both round up to a whole amount.
    expect(screen.getByTestId("run-guided-risk-cap").textContent).toContain("about 250 at the start");
    expect(screen.getByTestId("run-guided-loss-limit-explain").textContent).toContain(
      "7.5% of 999.99 stops new buys for the day after a 75 loss",
    );
  });
});

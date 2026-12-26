/**
 * Guided Run on a Coinbase pair that registry v2 adds (SOL-USD, LINK-USD):
 * the market step says scheduled public prices are available and still
 * offers the optional Load price data it offered before. An original
 * scheduled pair reads as before, without the load. Fake clients only.
 */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { PaperArmDraftSummary } from "../paper/client";
import type { PolicyRead } from "../settings/userPolicyClient";
import { GuidedRun, type GuidedRunProps } from "./GuidedRun";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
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
      max_risk_cap_pct: "3",
      require_daily_loss_limit: true,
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

function props(pair: string): GuidedRunProps {
  const draft: PaperArmDraftSummary = {
    revision_id: "rev-coinbase",
    strategy_id: "coinbase",
    state: "validated",
    runnable: true,
    label: "Coinbase trend",
    pair,
    markets: [{ venue: "coinbase", pair }],
    timeframe: "1h",
  };
  return {
    paperClient: { listOwnedDrafts: vi.fn().mockResolvedValue([draft]) },
    packsClient: { listInstalled: vi.fn().mockResolvedValue([]) },
    libraryClient: {
      getJson: vi.fn(async (revisionId: string) => ({
        revision_id: revisionId,
        state: "validated" as const,
        bytes: JSON.stringify({ id: "p", risk: { max_account_pct: 25, stop: { kind: "pct", pct: 5 } } }),
      })),
    },
    loadPolicy: vi.fn().mockResolvedValue(POLICY),
    loadPriceData: vi.fn(),
    onOpenStrategies: vi.fn(),
    onAskKrell: vi.fn(),
    onOpenAgentLimits: vi.fn(),
    onWatchInAdvanced: vi.fn(),
    onOpenRehearsal: vi.fn(),
  };
}

async function marketNote(pair: string): Promise<HTMLElement> {
  render(<GuidedRun {...props(pair)} />);
  const option = await screen.findByTestId("run-guided-strategy-rev-coinbase");
  fireEvent.click(within(option).getByRole("radio"));
  fireEvent.click(screen.getByTestId("run-guided-next"));
  expect(screen.getByTestId("run-guided").getAttribute("data-guided-step")).toBe("market");
  return screen.getByTestId("run-guided-market-availability");
}

it.each(["SOL-USD", "LINK-USD"])("says Coinbase %s is scheduled and keeps its optional price data load", async (pair) => {
  const note = await marketNote(pair);
  expect(note.textContent).toMatch(/scheduled public prices are available/i);
  expect(note.textContent).toMatch(/optional/i);
  expect(note.getAttribute("data-price-data")).toBe("idle");
  expect(screen.getByTestId("run-guided-load-price-data")).toBeDefined();
});

it("reads an original scheduled Coinbase pair as before, without the load", async () => {
  const note = await marketNote("BTC-USD");
  expect(note.textContent).toBe("Scheduled public prices are available for this market.");
  expect(screen.queryByTestId("run-guided-load-price-data")).toBeNull();
});

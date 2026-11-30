/**
 * Guided's watch offers "Start another paper run" (M39.40, finding B7): it
 * goes to step 1 for a new strategy, "Back to your runs" returns to the
 * watch, and arming there shows the runs going, the new one with them.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  FleetArmedDeployment,
  FleetArmedView,
  PaperArmDraftSummary,
  PaperCommandResult,
  PaperStatus,
} from "../paper/client";
import type { PolicyRead } from "../settings/userPolicyClient";
import { GuidedRun, type GuidedPaperClient, type GuidedRunProps } from "./GuidedRun";

const SUI: PaperArmDraftSummary = {
  revision_id: "rev-sui",
  strategy_id: "sui",
  state: "validated",
  runnable: true,
  label: "SUI trend",
  pair: "SUIUSD",
  markets: [{ venue: "kraken", pair: "SUIUSD" }],
  timeframe: "1h",
};

const ETH: PaperArmDraftSummary = {
  revision_id: "rev-eth",
  strategy_id: "eth",
  state: "validated",
  runnable: true,
  label: "ETH range breakout",
  pair: "ETH-USD",
  markets: [{ venue: "coinbase", pair: "ETH-USD" }],
  timeframe: "1h",
};

function row(draft: PaperArmDraftSummary): FleetArmedDeployment {
  const market = draft.markets?.[0] ?? { venue: "kraken", pair: draft.pair };
  return {
    ...market,
    mode: "paper",
    pack_id: draft.strategy_id,
    entries_paused: false,
    last_tick_ts_ms: null,
    last_tick_result: "no tick yet",
    last_refusal_code: null,
    detail_href: `/?view=workstation&venue=${market.venue}&pair=${market.pair}`,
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

/** A paper engine with SUI already going; `arm` adds the chosen strategy. */
function engine(withArm = true) {
  const going: PaperArmDraftSummary[] = [SUI];
  const fleet = (): FleetArmedView => ({
    schema_version: "1",
    armed: going.length > 0,
    armed_count: going.length,
    deployments: going.map(row),
  });
  const client = {
    listOwnedDrafts: vi.fn().mockResolvedValue([SUI, ETH]),
    listFleet: vi.fn(async () => fleet()),
    getStatus: vi.fn(async (): Promise<PaperStatus> => ({ schema_version: "1", armed: false })),
    ...(withArm
      ? {
          arm: vi.fn(async (input: { revision_id: string }): Promise<PaperCommandResult> => {
            going.push(input.revision_id === "rev-eth" ? ETH : SUI);
            return { schema_version: "1", code: "armed", ok: true, message: "armed" };
          }),
        }
      : {}),
  };
  return client as unknown as GuidedPaperClient & { arm?: ReturnType<typeof vi.fn> };
}

function props(client: GuidedPaperClient): GuidedRunProps {
  return {
    paperClient: client,
    packsClient: { listInstalled: vi.fn().mockResolvedValue([]) },
    libraryClient: {
      getJson: vi.fn(async (revisionId: string) => ({
        revision_id: revisionId,
        state: "validated" as const,
        bytes: JSON.stringify({ id: revisionId, risk: { max_account_pct: 25 } }),
      })),
    },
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

function step(): string | null {
  return screen.getByTestId("run-guided").getAttribute("data-guided-step");
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("Start another paper run from Guided's watch", () => {
  it("goes to step 1 for a new strategy, and Back to your runs returns to the watch", async () => {
    render(<GuidedRun {...props(engine())} />);
    await waitFor(() => expect(step()).toBe("watch"));

    fireEvent.click(screen.getByRole("button", { name: "Start another paper run" }));

    expect(step()).toBe("strategy");
    expect(screen.getByTestId("run-guided-progress").textContent).toBe("Step 1 of 4");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByTestId("run-guided-title")));
    const radios = within(await screen.findByTestId("run-guided-strategy-list")).getAllByRole("radio");
    expect(radios.every((radio) => !(radio as HTMLInputElement).checked)).toBe(true);

    const back = screen.getByTestId("run-guided-back") as HTMLButtonElement;
    expect(back.textContent).toBe("Back to your runs");
    expect(back.disabled).toBe(false);
    fireEvent.click(back);
    expect(step()).toBe("watch");
    expect(screen.getByTestId("run-guided-title").textContent).toBe("Your paper run");
  });

  it("arms the new strategy and shows both runs going", async () => {
    const client = engine();
    render(<GuidedRun {...props(client)} />);
    await waitFor(() => expect(step()).toBe("watch"));
    fireEvent.click(screen.getByRole("button", { name: "Start another paper run" }));

    const option = await screen.findByTestId("run-guided-strategy-rev-eth");
    fireEvent.click(within(option).getByRole("radio"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    expect(step()).toBe("review");
    await waitFor(() => expect((screen.getByTestId("run-guided-arm") as HTMLButtonElement).disabled).toBe(false));
    await act(async () => {
      fireEvent.click(screen.getByTestId("run-guided-arm"));
    });

    expect(client.arm).toHaveBeenCalledWith({
      revision_id: "rev-eth",
      venue: "coinbase",
      mode: "paper",
      paper_balance: "1000",
    });
    await waitFor(() => {
      expect(step()).toBe("watch");
      expect(screen.getByTestId("run-guided-title").textContent).toBe("Your paper runs");
      expect(screen.getByTestId("run-guided-run-kraken-SUIUSD")).toBeDefined();
      expect(screen.getByTestId("run-guided-run-coinbase-ETH-USD")).toBeDefined();
    });
    // Another can be started from the list too.
    expect(screen.getByRole("button", { name: "Start another paper run" })).toBeDefined();
  });

  it("is not offered when this screen cannot arm", async () => {
    render(<GuidedRun {...props(engine(false))} />);
    await waitFor(() => expect(step()).toBe("watch"));
    expect(screen.queryByRole("button", { name: "Start another paper run" })).toBeNull();
  });
});

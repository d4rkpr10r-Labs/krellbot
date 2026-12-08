/**
 * Guided's watch step reaches Advanced through a link, "See every detail in
 * Advanced", not a filled primary button (M41 "Run's controls where a person
 * looks"; docs/design-system.md, Controls: text-style actions are links, and
 * the teal fill marks one go button). A plain click opens Advanced in place,
 * on the watched market when the shell can; the link's address is that
 * run's own, so it also works in a new tab.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { FleetArmedDeployment, PaperArmDraftSummary, PaperStatus } from "../paper/client";
import type { PolicyRead } from "../settings/userPolicyClient";
import { GuidedRun, type GuidedPaperClient, type GuidedRunProps } from "./GuidedRun";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const DRAFT: PaperArmDraftSummary = {
  revision_id: "rev-starter",
  strategy_id: "starter",
  state: "validated",
  runnable: true,
  label: "Dual MA crossover (educational example)",
  pair: "SUIUSD",
  markets: [{ venue: "kraken", pair: "SUIUSD" }],
  timeframe: "1h",
};

const ROW: FleetArmedDeployment = {
  venue: "kraken",
  pair: "SUIUSD",
  mode: "paper",
  pack_id: "starter-dual-ma-crossover",
  entries_paused: false,
  last_tick_ts_ms: null,
  last_tick_result: "no tick yet",
  last_refusal_code: null,
  detail_href: "/?view=workstation&venue=kraken&pair=SUIUSD",
};

const STATUS: PaperStatus = {
  schema_version: "1",
  armed: true,
  venue: "kraken",
  pair: "SUIUSD",
  entries_paused: false,
  mode: "paper",
  pack_id: "starter-dual-ma-crossover",
};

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

function oneRun(): GuidedPaperClient {
  return {
    listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
    listFleet: vi.fn().mockResolvedValue({ schema_version: "1", armed: true, armed_count: 1, deployments: [ROW] }),
    getStatus: vi.fn().mockResolvedValue(STATUS),
    pauseEntries: vi.fn(),
  } as unknown as GuidedPaperClient;
}

function props(client: GuidedPaperClient, over: Partial<GuidedRunProps> = {}): GuidedRunProps {
  return {
    paperClient: client,
    packsClient: { listInstalled: vi.fn().mockResolvedValue([]) },
    libraryClient: { getJson: vi.fn() },
    loadPolicy: vi.fn(() => new Promise<PolicyRead>(() => undefined)),
    loadTimeframe: vi.fn().mockResolvedValue("1h"),
    onOpenStrategies: vi.fn(),
    onAskKrell: vi.fn(),
    onOpenAgentLimits: vi.fn(),
    onWatchInAdvanced: vi.fn(),
    onOpenRehearsal: vi.fn(),
    ...over,
  };
}

/** The M41.6 primary pill selector (shell.css): a filled pill marks the one go button. */
const PRIMARY_BUTTON = 'button[class*="--primary"], button[class*="__primary"]';

describe("the watch step's way to Advanced", () => {
  it("is a link to the run's own detail, and no filled primary button remains", async () => {
    const onOpenRunInAdvanced = vi.fn();
    const onWatchInAdvanced = vi.fn();
    render(<GuidedRun {...props(oneRun(), { onOpenRunInAdvanced, onWatchInAdvanced })} />);
    const watch = await screen.findByTestId("run-guided-running");

    expect(within(watch).queryByRole("button", { name: /in Advanced/ })).toBeNull();
    expect(screen.getByTestId("run-guided").querySelectorAll(PRIMARY_BUTTON)).toHaveLength(0);

    const link = within(watch).getByRole("link", { name: "See every detail in Advanced" });
    expect(link.getAttribute("href")).toBe("/?view=workstation&venue=kraken&pair=SUIUSD");
    const click = fireEvent.click(link);
    // Handled in place: the page doesn't reload.
    expect(click).toBe(false);
    expect(onOpenRunInAdvanced).toHaveBeenCalledWith("/?view=workstation&venue=kraken&pair=SUIUSD", "kraken", "SUIUSD");
    expect(onWatchInAdvanced).not.toHaveBeenCalled();
  });

  it("leaves a modified click to the browser, so the run opens in a new tab", async () => {
    const onOpenRunInAdvanced = vi.fn();
    render(<GuidedRun {...props(oneRun(), { onOpenRunInAdvanced })} />);
    const watch = await screen.findByTestId("run-guided-running");
    const link = within(watch).getByRole("link", { name: "See every detail in Advanced" });
    expect(fireEvent.click(link, { ctrlKey: true })).toBe(true);
    expect(onOpenRunInAdvanced).not.toHaveBeenCalled();
  });

  it("opens Advanced on a plain click when only the shell's count of runs is known", () => {
    const onWatchInAdvanced = vi.fn();
    const client = { listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]) } as GuidedPaperClient;
    render(<GuidedRun {...props(client, { armedRunCount: 1, onWatchInAdvanced })} />);
    const watch = screen.getByTestId("run-guided-running");
    expect(screen.getByTestId("run-guided").querySelectorAll(PRIMARY_BUTTON)).toHaveLength(0);
    fireEvent.click(within(watch).getByRole("link", { name: "See every detail in Advanced" }));
    expect(onWatchInAdvanced).toHaveBeenCalledTimes(1);
  });

  it("names the market it just armed in its address before any runs read lists the run, so a new tab opens on it", async () => {
    const armed = { value: false };
    const client = {
      listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
      // The first read lists nothing; the read after the arm hasn't answered yet.
      listFleet: vi
        .fn()
        .mockResolvedValueOnce({ schema_version: "1", armed: false, armed_count: 0, deployments: [] })
        .mockImplementation(() => new Promise(() => undefined)),
      arm: vi.fn(async () => {
        armed.value = true;
        return { schema_version: "1", code: "armed", ok: true, message: "armed" };
      }),
      getStatus: vi.fn(async () => (armed.value ? STATUS : { schema_version: "1", armed: false })),
    } as unknown as GuidedPaperClient;
    const onWatchInAdvanced = vi.fn();
    render(
      <GuidedRun
        {...props(client, {
          onWatchInAdvanced,
          loadPolicy: vi.fn().mockResolvedValue(ALLOWED),
          libraryClient: {
            getJson: vi.fn(async (revisionId: string) => ({
              revision_id: revisionId,
              state: "validated" as const,
              bytes: JSON.stringify({ id: "starter-dual-ma-crossover", risk: { max_account_pct: 25 } }),
            })),
          },
        })}
      />,
    );
    const option = await screen.findByTestId("run-guided-strategy-rev-starter");
    fireEvent.click(within(option).getByRole("radio"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    await waitFor(() => {
      expect((screen.getByTestId("run-guided-arm") as HTMLButtonElement).disabled).toBe(false);
    });
    await act(async () => {
      fireEvent.click(screen.getByTestId("run-guided-arm"));
    });

    const watch = await screen.findByTestId("run-guided-running");
    const link = within(watch).getByRole("link", { name: "See every detail in Advanced" });
    expect(link.getAttribute("href")).toBe("/?view=workstation&venue=kraken&pair=SUIUSD");
    expect(fireEvent.click(link, { metaKey: true })).toBe(true);
    expect(onWatchInAdvanced).not.toHaveBeenCalled();
  });
});

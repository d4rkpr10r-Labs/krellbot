/**
 * Home reads a held run as held (M39.36). A run the daily loss limit holds
 * says "Held", never "Waiting"; a paused run says "Paused"; and a pause with
 * a limit hold shows both. The hold comes from the engine's daily-loss-limit
 * read beside the health read.
 */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DeploymentRow } from "../features/operations/client";
import type { PaperClient, PaperDailyLossLimit } from "../features/paper/client";
import type { PaperHealth } from "../features/paper/paperHealth";
import { AppHome } from "./AppHome";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const HELD = "New buys held until 00:00 UTC (daily loss limit)";

function deployment(over: Partial<DeploymentRow> = {}): DeploymentRow {
  return {
    venue: "kraken",
    pair: "SOLUSD",
    pack_id: "my-sol-breakout",
    pack_version: "1.0.0",
    mode: "paper",
    entries_paused: false,
    promotion: { available: false, code: "live_disabled_paper_only_release" },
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

function limitRead(code: string | null, over: Partial<PaperDailyLossLimit> = {}): PaperDailyLossLimit {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    mode: "paper",
    daily_loss_limit_pct: "5",
    limit_amount: "50",
    code,
    reason: null,
    ...over,
  };
}

function paperClient(
  read: PaperHealth,
  code: string | null,
  over: Partial<PaperDailyLossLimit> = {},
): PaperClient {
  return {
    getStatus: vi.fn(),
    getHealth: vi.fn().mockResolvedValue(read),
    getDailyLossLimit: vi.fn().mockResolvedValue(limitRead(code, over)),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
  };
}

function homeStatus(): HTMLElement {
  return screen.getByTestId("app-home-active-paper");
}

describe("Home's paper run line", () => {
  it("calls a run the daily loss limit holds Held, not Waiting", async () => {
    render(
      <AppHome
        onNavigate={() => {}}
        armedPaperRuns={[deployment()]}
        paperClient={paperClient(health(), "daily_loss_limit")}
      />,
    );

    await waitFor(() => {
      expect(homeStatus().textContent).toContain("Held: my-sol-breakout");
    });
    expect(homeStatus().getAttribute("data-paper-state")).toBe("held");
    expect(homeStatus().textContent).toContain(HELD);
    expect(homeStatus().textContent).not.toContain("Waiting");
    expect(homeStatus().textContent).not.toMatch(/needs attention/i);
  });

  it("calls a run held when the limit holds buys even though the last check bought nothing", async () => {
    render(
      <AppHome
        onNavigate={() => {}}
        armedPaperRuns={[deployment()]}
        paperClient={paperClient(health({ state: "checked", held_reason: null }), "daily_loss_limit")}
      />,
    );

    await waitFor(() => {
      expect(homeStatus().textContent).toContain("Held: my-sol-breakout");
    });
    expect(homeStatus().textContent).toContain(HELD);
  });

  it("calls a paused run Paused, and shows a limit hold beside the pause", async () => {
    render(
      <AppHome
        onNavigate={() => {}}
        armedPaperRuns={[deployment({ entries_paused: true })]}
        paperClient={paperClient(health({ state: "paused", held_reason: null }), "daily_loss_limit")}
      />,
    );

    await waitFor(() => {
      expect(homeStatus().textContent).toContain(HELD);
    });
    expect(homeStatus().textContent).toContain("Paused: my-sol-breakout");
    expect(homeStatus().getAttribute("data-paper-state")).toBe("paused");
    expect(homeStatus().textContent).toContain("New buys are paused.");
  });

  // The last tick was held, but the engine's limit read says the hold has
  // lifted since: the read wins, and the next tick hasn't run yet.
  it.each([
    ["the limit was turned off", { daily_loss_limit_pct: null, limit_amount: null }],
    ["the limit was raised past today's loss", { daily_loss_limit_pct: "90", limit_amount: "900" }],
    ["the UTC day turned", { day: "2026-11-30" } as Partial<PaperDailyLossLimit>],
  ])("stops saying Held once the hold lifts: %s", async (_case, over) => {
    const client = paperClient(health(), null, over);
    render(<AppHome onNavigate={() => {}} armedPaperRuns={[deployment()]} paperClient={client} />);

    await waitFor(() => {
      expect(client.getDailyLossLimit).toHaveBeenCalled();
    });
    await waitFor(() => {
      expect(homeStatus().textContent).toContain("Running: my-sol-breakout");
    });
    expect(homeStatus().getAttribute("data-paper-state")).toBe("running");
    expect(screen.queryByTestId("app-home-active-paper-hold")).toBeNull();
  });

  it("falls back to the last check's hold when the limit can't be read", async () => {
    const client: PaperClient = {
      ...paperClient(health(), null),
      getDailyLossLimit: vi.fn().mockRejectedValue(new Error("daily loss limit read failed: 503")),
    };
    render(<AppHome onNavigate={() => {}} armedPaperRuns={[deployment()]} paperClient={client} />);

    await waitFor(() => {
      expect(homeStatus().textContent).toContain("Held: my-sol-breakout");
    });
    expect(homeStatus().textContent).toContain(HELD);
  });

  it("calls a paused run Paused from the runs read even before or without the health read", async () => {
    const client: PaperClient = {
      ...paperClient(health(), null),
      getHealth: vi.fn().mockRejectedValue(new Error("Paper run status unavailable")),
    };
    render(
      <AppHome onNavigate={() => {}} armedPaperRuns={[deployment({ entries_paused: true })]} paperClient={client} />,
    );

    expect(homeStatus().textContent).toContain("Paused: my-sol-breakout");
    expect(homeStatus().getAttribute("data-paper-state")).toBe("paused");
  });

  it("keeps Running for a checked run nothing holds", async () => {
    const client = paperClient(health({ state: "checked", held_reason: null }), null);
    render(<AppHome onNavigate={() => {}} armedPaperRuns={[deployment()]} paperClient={client} />);

    await waitFor(() => {
      expect(homeStatus().textContent).toContain("Running: my-sol-breakout");
    });
    await waitFor(() => {
      expect(client.getDailyLossLimit).toHaveBeenCalledWith({ venue: "kraken", pair: "SOLUSD" });
    });
    expect(homeStatus().textContent).not.toContain("held");
  });
});

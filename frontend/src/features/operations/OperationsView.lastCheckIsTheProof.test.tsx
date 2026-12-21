/**
 * What shows a paper run is working is its last check, read from paper
 * health (`last_check`, the latest tick of the current arm), with Run one
 * click away for what it did. The page header's read age no longer says
 * what it is not proof of; it says only what it is. A run with no check yet
 * says so, and a failed read says it could not read it: no time is made up.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { plainTimeFromSeconds } from "../../components/format/timeFormat";
import type { PaperHealth } from "../paper/paperHealth";
import { OperationsView } from "./OperationsView";
import type { DeploymentRow, OperationsClient, OperationsViewModel } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const LAST_CHECK_S = 1_766_322_000;

function deployment(over: Partial<DeploymentRow> = {}): DeploymentRow {
  return {
    venue: "kraken",
    pair: "SUIUSD",
    pack_id: "trend-follow",
    pack_version: "1.0.0",
    mode: "paper",
    entries_paused: false,
    promotion: { available: false, code: "live_disabled" },
    ...over,
  };
}

function view(deployments: DeploymentRow[]): OperationsViewModel {
  return {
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
}

function makeClient(deployments: DeploymentRow[]): OperationsClient {
  return {
    getOperations: vi.fn().mockResolvedValue(view(deployments)),
    promote: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    ackAlert: vi.fn(),
  };
}

function health(over: Partial<PaperHealth> = {}): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    pack_id: "trend-follow",
    state: "checked",
    last_check: LAST_CHECK_S,
    last_success: LAST_CHECK_S,
    ...over,
  };
}

describe("Operations names the last check as what shows a paper run is working", () => {
  it("drops 'not proof the bot is trading' from the read age and keeps what the age is", async () => {
    render(<OperationsView client={makeClient([])} />);
    await screen.findByTestId("ops-deployments");
    await waitFor(() => {
      expect(screen.getByTestId("ops-last-read-age").textContent).toMatch(/ago/);
    });
    const age = screen.getByTestId("ops-last-read-age").textContent ?? "";
    expect(age).toContain("local server read age only — not exchange-candle freshness");
    expect(age).not.toMatch(/proof/i);
    expect(screen.getByTestId("operations-view").textContent).not.toMatch(/not proof the bot is trading/i);
  });

  it("gives a paper run's last check as a plain local time from paper health, with Run one click away", async () => {
    const getHealth = vi.fn().mockResolvedValue(health());
    const onOpenRun = vi.fn();
    render(
      <OperationsView
        client={makeClient([deployment()])}
        paperClient={{ getHealth }}
        onOpenRun={onOpenRun}
      />,
    );
    const line = await screen.findByTestId("ops-last-check-kraken-SUIUSD");
    const shown = plainTimeFromSeconds(LAST_CHECK_S);
    await waitFor(() => {
      expect(line.textContent).toBe(`Last check ${shown.text}. See Run for what it did.`);
    });
    expect(getHealth).toHaveBeenCalledWith({ venue: "kraken", pair: "SUIUSD" });
    const time = line.querySelector("time") as HTMLTimeElement;
    expect(time.dateTime).toBe(shown.iso);
    expect(time.textContent).toBe(shown.text);

    fireEvent.click(within(line).getByRole("button", { name: "See Run for what it did" }));
    expect(onOpenRun).toHaveBeenCalledTimes(1);
  });

  it("names Run in words when there is no way to open it from here", async () => {
    render(
      <OperationsView
        client={makeClient([deployment()])}
        paperClient={{ getHealth: vi.fn().mockResolvedValue(health()) }}
      />,
    );
    const line = await screen.findByTestId("ops-last-check-kraken-SUIUSD");
    await waitFor(() => {
      expect(line.textContent).toBe(
        `Last check ${plainTimeFromSeconds(LAST_CHECK_S).text}. See Run for what it did.`,
      );
    });
    expect(within(line).queryByRole("button")).toBeNull();
  });

  it("says plainly that no check has run yet, with no time made up", async () => {
    render(
      <OperationsView
        client={makeClient([deployment()])}
        paperClient={{ getHealth: vi.fn().mockResolvedValue(health({ last_check: null, last_success: null, state: "waiting" })) }}
        onOpenRun={vi.fn()}
      />,
    );
    const line = await screen.findByTestId("ops-last-check-kraken-SUIUSD");
    await waitFor(() => {
      expect(line.textContent).toBe("No check has run yet.");
    });
    expect(line.querySelector("time")).toBeNull();
  });

  it("says it could not read the last check when the paper health read fails", async () => {
    render(
      <OperationsView
        client={makeClient([deployment()])}
        paperClient={{ getHealth: vi.fn().mockRejectedValue(new Error("Paper run status unavailable")) }}
        onOpenRun={vi.fn()}
      />,
    );
    const line = await screen.findByTestId("ops-last-check-kraken-SUIUSD");
    await waitFor(() => {
      expect(line.textContent).toBe("Krellbot could not read this run's last check.");
    });
    expect(line.querySelector("time")).toBeNull();
  });

  it("reads paper health for paper rows only, and says nothing when no paper run is armed there", async () => {
    const getHealth = vi.fn().mockResolvedValue({ armed: false } satisfies PaperHealth);
    render(
      <OperationsView
        client={makeClient([deployment(), deployment({ venue: "coinbase", pair: "SUI-USD", mode: "live" })])}
        paperClient={{ getHealth }}
      />,
    );
    await screen.findByTestId("ops-deployment-coinbase-SUI-USD");
    await waitFor(() => {
      expect(getHealth).toHaveBeenCalledTimes(1);
    });
    expect(getHealth).toHaveBeenCalledWith({ venue: "kraken", pair: "SUIUSD" });
    await new Promise((resolve) => setTimeout(resolve, 25));
    expect(screen.queryByTestId("ops-last-check-kraken-SUIUSD")).toBeNull();
    expect(screen.queryByTestId("ops-last-check-coinbase-SUI-USD")).toBeNull();
  });

  it("shows no last-check line when no paper health reader is given", async () => {
    render(<OperationsView client={makeClient([deployment()])} paperClient={{ listOwnedDrafts: vi.fn().mockResolvedValue([]) }} />);
    await screen.findByTestId("ops-deployment-kraken-SUIUSD");
    expect(screen.queryByTestId("ops-last-check-kraken-SUIUSD")).toBeNull();
  });
});

describe("Operations reads a paper run's last check again every 30 seconds", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  async function settle(ms = 0): Promise<void> {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  }

  // With fake timers, RTL's findBy* polling never advances, so each test
  // flushes the reads itself and then uses synchronous queries.
  async function rendered(): Promise<void> {
    await settle();
    await settle();
  }

  function shownTime(): string | null | undefined {
    return screen.getByTestId("ops-last-check-kraken-SUIUSD").querySelector("time")?.textContent;
  }

  it("shows a later check's time once the next read has it", async () => {
    const later = LAST_CHECK_S + 3600;
    const getHealth = vi
      .fn()
      .mockResolvedValueOnce(health())
      .mockResolvedValue(health({ last_check: later, last_success: later }));
    render(
      <OperationsView client={makeClient([deployment()])} paperClient={{ getHealth }} onOpenRun={vi.fn()} />,
    );
    await rendered();
    expect(shownTime()).toBe(plainTimeFromSeconds(LAST_CHECK_S).text);
    expect(getHealth).toHaveBeenCalledTimes(1);

    await settle(30_000);
    await settle();
    expect(getHealth).toHaveBeenCalledTimes(2);
    expect(shownTime()).toBe(plainTimeFromSeconds(later).text);
  });

  it("drops the earlier time when a later read fails, rather than keep showing it", async () => {
    const getHealth = vi
      .fn()
      .mockResolvedValueOnce(health())
      .mockRejectedValue(new Error("Paper run status unavailable"));
    render(
      <OperationsView client={makeClient([deployment()])} paperClient={{ getHealth }} onOpenRun={vi.fn()} />,
    );
    await rendered();
    expect(shownTime()).toBe(plainTimeFromSeconds(LAST_CHECK_S).text);

    await settle(30_000);
    await settle();
    expect(getHealth).toHaveBeenCalledTimes(2);
    const line = screen.getByTestId("ops-last-check-kraken-SUIUSD");
    expect(line.textContent).toBe("Krellbot could not read this run's last check.");
    expect(line.querySelector("time")).toBeNull();
  });
});

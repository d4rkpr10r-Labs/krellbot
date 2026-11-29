/**
 * Paper status reads held buys as held (M39.36). The entries line reads the
 * engine's daily-loss-limit read beside `entries_paused`: a limit hold says
 * "New buys held until 00:00 UTC (daily loss limit)", never "Entries active",
 * and a pause with a hold shows both.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperDailyLossLimit, PaperStatus } from "./client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const SELECT = { venue: "kraken", pair: "SOLUSD" };

function status(over: Partial<PaperStatus> = {}): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    entries_paused: false,
    mode: "paper",
    pack_id: "my-sol-breakout",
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
    code: null,
    reason: null,
    ...over,
  };
}

function client(
  getStatus: PaperClient["getStatus"],
  getDailyLossLimit: NonNullable<PaperClient["getDailyLossLimit"]>,
): PaperClient {
  return {
    getStatus,
    getDailyLossLimit,
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
  };
}

const HELD = "New buys held until 00:00 UTC (daily loss limit)";

describe("Paper status entries line", () => {
  it("says new buys are held while the daily loss limit holds them", async () => {
    const getDailyLossLimit = vi.fn().mockResolvedValue(limitRead({ code: "daily_loss_limit" }));
    render(<StatusPanel client={client(vi.fn().mockResolvedValue(status()), getDailyLossLimit)} select={SELECT} />);

    await waitFor(() => {
      expect(screen.getByTestId("paper-status-entries").textContent).toBe(HELD);
    });
    expect(screen.getByTestId("paper-status-entries").textContent).not.toMatch(/active/i);
    expect(getDailyLossLimit).toHaveBeenCalledWith(SELECT);
  });

  it("shows a pause and a limit hold together", async () => {
    const getDailyLossLimit = vi.fn().mockResolvedValue(limitRead({ code: "daily_loss_limit" }));
    render(
      <StatusPanel
        client={client(vi.fn().mockResolvedValue(status({ entries_paused: true })), getDailyLossLimit)}
        select={SELECT}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("paper-status-entries").textContent).toBe(`Entries paused. ${HELD}`);
    });
  });

  it("keeps Entries active when nothing holds new buys", async () => {
    const getDailyLossLimit = vi.fn().mockResolvedValue(limitRead({ code: null }));
    render(<StatusPanel client={client(vi.fn().mockResolvedValue(status()), getDailyLossLimit)} select={SELECT} />);

    await waitFor(() => {
      expect(getDailyLossLimit).toHaveBeenCalled();
    });
    await waitFor(() => {
      expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries active");
    });
  });

  it("reads the hold again with each status read, so a new day's release shows", async () => {
    // Each read answers with its own body, as the HTTP client does.
    const getStatus = vi.fn(async () => status());
    const getDailyLossLimit = vi
      .fn()
      .mockResolvedValueOnce(limitRead({ code: "daily_loss_limit" }))
      .mockResolvedValue(limitRead({ code: null }));
    render(<StatusPanel client={client(getStatus, getDailyLossLimit)} select={SELECT} />);
    await waitFor(() => {
      expect(screen.getByTestId("paper-status-entries").textContent).toBe(HELD);
    });

    fireEvent.click(screen.getByRole("button", { name: /refresh status/i }));

    await waitFor(() => {
      expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries active");
    });
    expect(getDailyLossLimit.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("reads the hold again when Run is selected again, on the shell's refresh key", async () => {
    const getStatus = vi.fn(async () => status());
    const getDailyLossLimit = vi
      .fn()
      .mockResolvedValueOnce(limitRead({ code: null }))
      .mockResolvedValue(limitRead({ code: "daily_loss_limit" }));
    const panelClient = client(getStatus, getDailyLossLimit);
    const view = render(<StatusPanel client={panelClient} select={SELECT} refreshKey={0} />);
    await waitFor(() => {
      expect(getDailyLossLimit).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries active");

    // A tick held the next buy; the person comes back to Run.
    view.rerender(<StatusPanel client={panelClient} select={SELECT} refreshKey={1} />);

    await waitFor(() => {
      expect(screen.getByTestId("paper-status-entries").textContent).toBe(HELD);
    });
    expect(getDailyLossLimit).toHaveBeenCalledTimes(2);
  });
});

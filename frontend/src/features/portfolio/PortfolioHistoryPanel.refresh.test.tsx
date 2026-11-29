/**
 * Portfolio history has its own Refresh: it re-runs the panel's one read,
 * is disabled while reading, keeps the last read on screen meanwhile and
 * announces completion politely. A late answer never replaces a newer one.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PortfolioHistoryPanel } from "./PortfolioHistoryPanel";
import type { PortfolioClient, PortfolioHistory } from "./client";

afterEach(() => {
  cleanup();
});

function history(lastPnl: string, deployments = 1): PortfolioHistory {
  return {
    schema_version: "1",
    equity: [{ ts_ms: 2000, value: "1000" }],
    deployments: Array.from({ length: deployments }, (_, i) => ({
      venue: "binance",
      pair: `PAIR${i}`,
      pack_id: "j10-btc-sma-cross",
      mode: "paper",
      status: "active",
      starting_cash: "1000",
      fills_total: 2,
      first_ts_ms: 1000,
      last_ts_ms: 3000,
      last_pnl: lastPnl,
      pnl: [{ ts_ms: 3000, value: lastPnl }],
    })),
  };
}

type Pending = { resolve: (value: PortfolioHistory) => void; reject: (reason: unknown) => void };

/** A client whose every read waits until the test answers it. */
function heldClient(): { client: PortfolioClient; reads: Pending[] } {
  const reads: Pending[] = [];
  const getHistory = vi.fn(
    () => new Promise<PortfolioHistory>((resolve, reject) => reads.push({ resolve, reject })),
  );
  return { client: { getHistory }, reads };
}

function refreshButton(): HTMLButtonElement {
  return screen.getByTestId("portfolio-history-refresh") as HTMLButtonElement;
}

describe("Portfolio history's Refresh", () => {
  it("re-reads once, disabled while reading, keeps the last read shown and announces completion politely", async () => {
    const { client, reads } = heldClient();
    render(<PortfolioHistoryPanel client={client} />);
    expect(refreshButton().disabled).toBe(true);
    await act(async () => {
      reads[0].resolve(history("7.10"));
    });
    expect(screen.getByTestId("portfolio-deployment-pnl").textContent).toBe("last P&L 7.10");
    expect(refreshButton().disabled).toBe(false);
    expect(refreshButton().textContent).toBe("Refresh");
    const status = screen.getByTestId("portfolio-history-refresh-status");
    expect(status.getAttribute("role")).toBe("status");
    // Mount is not a refresh: nothing to announce yet.
    expect(status.textContent).toBe("");

    fireEvent.click(refreshButton());
    expect(client.getHistory).toHaveBeenCalledTimes(2);
    expect(refreshButton().disabled).toBe(true);
    expect(refreshButton().textContent).toBe("Refreshing…");
    expect(refreshButton().getAttribute("aria-busy")).toBe("true");
    // The last read stays on screen while the new one is in flight.
    expect(screen.getByTestId("portfolio-history-count").textContent).toBe("1 deployment");
    expect(screen.getByTestId("portfolio-deployment-pnl").textContent).toBe("last P&L 7.10");
    // A second press while reading is not another read.
    fireEvent.click(refreshButton());
    expect(client.getHistory).toHaveBeenCalledTimes(2);

    await act(async () => {
      reads[1].resolve(history("7.12", 2));
    });
    expect(screen.getByTestId("portfolio-history-count").textContent).toBe("2 deployments");
    expect(refreshButton().disabled).toBe(false);
    expect(screen.getByTestId("portfolio-history-refresh-status").textContent).toBe(
      "Portfolio history refreshed.",
    );
  });

  it("says when the refreshed read failed instead of keeping an old claim", async () => {
    const { client, reads } = heldClient();
    render(<PortfolioHistoryPanel client={client} />);
    await act(async () => {
      reads[0].resolve(history("7.10"));
    });
    fireEvent.click(refreshButton());
    await act(async () => {
      reads[1].reject(new Error("portfolio history failed: 503"));
    });
    expect(screen.getByTestId("portfolio-history-unavailable").textContent).toMatch(/503/);
    expect(screen.getByTestId("portfolio-history-refresh-status").textContent).toBe("");
    expect(refreshButton().disabled).toBe(false);
  });

  it("re-reads once per refreshKey bump, never on a re-render with the same key", async () => {
    const client: PortfolioClient = { getHistory: vi.fn().mockResolvedValue(history("7.10")) };
    const view = render(<PortfolioHistoryPanel client={client} refreshKey={0} />);
    await screen.findByTestId("portfolio-history-count");
    expect(client.getHistory).toHaveBeenCalledTimes(1);
    view.rerender(<PortfolioHistoryPanel client={client} refreshKey={0} />);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(client.getHistory).toHaveBeenCalledTimes(1);
    view.rerender(<PortfolioHistoryPanel client={client} refreshKey={1} />);
    await waitFor(() => {
      expect(client.getHistory).toHaveBeenCalledTimes(2);
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(client.getHistory).toHaveBeenCalledTimes(2);
  });

  it("still announces a press when Run is selected again before its read lands", async () => {
    const { client, reads } = heldClient();
    const view = render(<PortfolioHistoryPanel client={client} refreshKey={0} />);
    await act(async () => {
      reads[0].resolve(history("1.00"));
    });
    fireEvent.click(refreshButton());
    view.rerender(<PortfolioHistoryPanel client={client} refreshKey={1} />);
    await act(async () => {
      reads[2].resolve(history("2.00"));
    });
    expect(screen.getByTestId("portfolio-history-refresh-status").textContent).toBe(
      "Portfolio history refreshed.",
    );
    // The press's own late answer changes nothing.
    await act(async () => {
      reads[1].resolve(history("0.50"));
    });
    expect(screen.getByTestId("portfolio-deployment-pnl").textContent).toBe("last P&L 2.00");

    // A later selection of Run alone does not announce.
    view.rerender(<PortfolioHistoryPanel client={client} refreshKey={2} />);
    await act(async () => {
      reads[3].resolve(history("3.00"));
    });
    expect(screen.getByTestId("portfolio-history-refresh-status").textContent).toBe("");
  });

  it("never lets a late answer replace a newer one", async () => {
    const { client, reads } = heldClient();
    const view = render(<PortfolioHistoryPanel client={client} refreshKey={0} />);
    await act(async () => {
      reads[0].resolve(history("1.00"));
    });
    fireEvent.click(refreshButton());
    view.rerender(<PortfolioHistoryPanel client={client} refreshKey={1} />);
    expect(client.getHistory).toHaveBeenCalledTimes(3);
    await act(async () => {
      reads[2].resolve(history("3.00"));
    });
    await act(async () => {
      reads[1].resolve(history("2.00"));
    });
    expect(screen.getByTestId("portfolio-deployment-pnl").textContent).toBe("last P&L 3.00");
    expect(refreshButton().disabled).toBe(false);
  });
});

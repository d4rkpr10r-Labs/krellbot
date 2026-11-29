/**
 * The armed records read held buys as held (M39.36): each row's Entries
 * reads the engine's daily-loss-limit read for its own market beside
 * `entries_paused`.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ArmedRecordsList } from "./ArmedRecordsList";
import type { PaperArmedRecord, PaperArmedView, PaperDailyLossLimit } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function record(over: Partial<PaperArmedRecord> = {}): PaperArmedRecord {
  return { venue: "kraken", pair: "SOLUSD", mode: "paper", pack_id: "mode-dca", entries_paused: false, ...over };
}

function viewOf(records: PaperArmedRecord[]): PaperArmedView {
  return { schema_version: "1", armed: records.length > 0, records };
}

function limitRead(venue: string, pair: string, code: string | null): PaperDailyLossLimit {
  return {
    schema_version: "1",
    armed: true,
    venue,
    pair,
    mode: "paper",
    daily_loss_limit_pct: "5",
    limit_amount: "50",
    code,
    reason: null,
  };
}

const HELD = "New buys held until 00:00 UTC (daily loss limit)";

describe("armed records Entries", () => {
  it("reads held, paused and held, and active per row", async () => {
    const records = [
      record(),
      record({ venue: "coinbase", pair: "ETH-USD", pack_id: "eth-breakout", entries_paused: true }),
      record({ venue: "binance", pair: "BTCUSDT", pack_id: "btc-sma" }),
    ];
    const getDailyLossLimit = vi.fn(async ({ venue, pair }: { venue: string; pair: string }) =>
      limitRead(venue, pair, venue === "binance" ? null : "daily_loss_limit"),
    );
    render(<ArmedRecordsList client={{ listArmed: vi.fn().mockResolvedValue(viewOf(records)), getDailyLossLimit }} />);

    await waitFor(() => {
      expect(screen.getByTestId("paper-armed-status-kraken-SOLUSD").textContent).toBe(HELD);
    });
    expect(screen.getByTestId("paper-armed-status-coinbase-ETH-USD").textContent).toBe(`Entries paused. ${HELD}`);
    expect(screen.getByTestId("paper-armed-status-binance-BTCUSDT").textContent).toBe("Entries active");
    // The held sentence wraps at word boundaries in a narrow (390 px) cell; a short chip keeps one line.
    expect(screen.getByTestId("paper-armed-status-kraken-SOLUSD").className).toContain("kbot-paper-armed__chip--wrap");
    expect(screen.getByTestId("paper-armed-status-binance-BTCUSDT").className).not.toContain(
      "kbot-paper-armed__chip--wrap",
    );
  });

  it("reads the holds again when Run is selected again, on the shell's run refresh key", async () => {
    const listArmed = vi.fn(async () => viewOf([record()]));
    const getDailyLossLimit = vi
      .fn()
      .mockResolvedValueOnce(limitRead("kraken", "SOLUSD", null))
      .mockResolvedValue(limitRead("kraken", "SOLUSD", "daily_loss_limit"));
    const armedClient = { listArmed, getDailyLossLimit };
    const rendered = render(<ArmedRecordsList client={armedClient} runRefreshKey={0} />);
    await waitFor(() => {
      expect(getDailyLossLimit).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByTestId("paper-armed-status-kraken-SOLUSD").textContent).toBe("Entries active");

    rendered.rerender(<ArmedRecordsList client={armedClient} runRefreshKey={1} />);

    await waitFor(() => {
      expect(screen.getByTestId("paper-armed-status-kraken-SOLUSD").textContent).toBe(HELD);
    });
    expect(getDailyLossLimit).toHaveBeenCalledTimes(2);
  });

  it("shows the hold in the selected record's detail", async () => {
    const getDailyLossLimit = vi.fn(async () => limitRead("kraken", "SOLUSD", "daily_loss_limit"));
    render(
      <ArmedRecordsList client={{ listArmed: vi.fn().mockResolvedValue(viewOf([record()])), getDailyLossLimit }} />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("paper-armed-status-kraken-SOLUSD").textContent).toBe(HELD);
    });

    fireEvent.click(screen.getByTestId("paper-armed-row"));

    const detail = await screen.findByTestId("paper-armed-detail");
    expect(detail.textContent).toContain(HELD);
  });
});

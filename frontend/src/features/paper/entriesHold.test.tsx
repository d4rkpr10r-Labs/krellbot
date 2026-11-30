/**
 * Held buys read as held (M39.36): one set of words for whether new buys
 * are on, paused, held by the daily loss limit, or both, read beside
 * `entries_paused` from the engine's daily-loss-limit read.
 */
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { PaperDailyLossLimit } from "./client";
import {
  LOSS_LIMIT_HELD,
  entriesStatusText,
  lossLimitHold,
  lossLimitHoldText,
  useDailyLossLimitRead,
  useLossLimitHolds,
} from "./entriesHold";
import { refusalEntries, refusalHistory, refusalSentence } from "./refusalWords";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const KRAKEN = { venue: "kraken", pair: "SOLUSD" };
const BINANCE = { venue: "binance", pair: "BTCUSDT" };

function read(over: Partial<PaperDailyLossLimit> = {}): PaperDailyLossLimit {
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

describe("the hold words", () => {
  it("names the daily loss limit hold the same way everywhere", () => {
    expect(LOSS_LIMIT_HELD).toBe("New buys held until 00:00 UTC (daily loss limit)");
    expect(lossLimitHoldText("daily_loss_limit")).toBe(LOSS_LIMIT_HELD);
    expect(lossLimitHoldText("loss_limit_unavailable")).toBe(
      "New buys held (today's loss can't be worked out)",
    );
  });

  it("takes the live words from the refusal-words module, consistent with Paper status's sentence", () => {
    expect(refusalEntries("daily_loss_limit")).toBe(LOSS_LIMIT_HELD);
    expect(refusalEntries("loss_limit_unavailable")).toBe(lossLimitHoldText("loss_limit_unavailable"));
    expect(refusalEntries("insufficient_cash")).toBeNull();
    // The live label, the present sentence and the history reason name one hold.
    expect(refusalSentence("daily_loss_limit")).toMatch(/^New buys held until 00:00 UTC: today's loss reached the limit/);
    expect(refusalHistory("daily_loss_limit")).toBe("Held: today's loss reached the limit");
    expect(refusalSentence("loss_limit_unavailable")).toContain("today's loss can't be worked out");
    expect(lossLimitHoldText("loss_limit_unavailable")).toContain("today's loss can't be worked out");
  });

  it("reads a pause, a limit hold, and both together", () => {
    expect(entriesStatusText(false, null)).toBe("Entries active");
    expect(entriesStatusText(true, null)).toBe("Entries paused");
    expect(entriesStatusText(false, "daily_loss_limit")).toBe(
      "New buys held until 00:00 UTC (daily loss limit)",
    );
    expect(entriesStatusText(true, "daily_loss_limit")).toBe(
      "Entries paused. New buys held until 00:00 UTC (daily loss limit)",
    );
  });

  it("takes the hold from the read's code, only for the market it answers", () => {
    expect(lossLimitHold(read({ code: "daily_loss_limit" }), KRAKEN)).toBe("daily_loss_limit");
    expect(lossLimitHold(read({ code: "loss_limit_unavailable", reason: "state_unreadable" }), KRAKEN)).toBe(
      "loss_limit_unavailable",
    );
    expect(lossLimitHold(read({ code: null }), KRAKEN)).toBeNull();
    expect(lossLimitHold(read({ code: "daily_loss_limit" }), BINANCE)).toBeNull();
    expect(lossLimitHold({ schema_version: "1", armed: false }, KRAKEN)).toBeNull();
    expect(lossLimitHold(read({ code: "something_else" }), KRAKEN)).toBeNull();
    expect(lossLimitHold(null, KRAKEN)).toBeNull();
  });
});

describe("the hold reads", () => {
  it("reads each market once and keys the holds by market", async () => {
    const getDailyLossLimit = vi.fn(async (select: { venue: string; pair: string }) =>
      select.venue === "kraken" ? read({ code: "daily_loss_limit" }) : read({ ...BINANCE, code: null }),
    );
    const client = { getDailyLossLimit };
    const markets = [KRAKEN, BINANCE];
    const { result } = renderHook(() => useLossLimitHolds(client, markets, 0));

    await waitFor(() => {
      expect(result.current.get("kraken\u0000SOLUSD")).toBe("daily_loss_limit");
    });
    expect(result.current.has("binance\u0000BTCUSDT")).toBe(false);
    expect(getDailyLossLimit).toHaveBeenCalledTimes(2);
    expect(getDailyLossLimit).toHaveBeenCalledWith(KRAKEN);
    expect(getDailyLossLimit).toHaveBeenCalledWith(BINANCE);
  });

  it("reads again when the refresh changes, and a released hold clears", async () => {
    const getDailyLossLimit = vi
      .fn()
      .mockResolvedValueOnce(read({ code: "daily_loss_limit" }))
      .mockResolvedValue(read({ code: null }));
    const client = { getDailyLossLimit };
    const { result, rerender } = renderHook(({ refresh }) => useDailyLossLimitRead(client, KRAKEN, refresh), {
      initialProps: { refresh: 0 },
    });
    await waitFor(() => {
      expect(result.current.status).toBe("ready");
    });
    expect(result.current.status === "ready" && result.current.value.code).toBe("daily_loss_limit");

    rerender({ refresh: 1 });
    await waitFor(() => {
      expect(result.current.status === "ready" && result.current.value.code).toBeNull();
    });
    expect(getDailyLossLimit).toHaveBeenCalledTimes(2);
  });

  it("knows no hold without a reader, and a failed read is never a hold", async () => {
    const none = renderHook(() => useDailyLossLimitRead({}, KRAKEN, 0));
    expect(none.result.current.status).toBe("none");

    const client = { getDailyLossLimit: vi.fn().mockRejectedValue(new Error("daily loss limit read failed: 503")) };
    const failed = renderHook(() => useLossLimitHolds(client, [KRAKEN], 0));
    await act(async () => {
      await Promise.resolve();
    });
    expect(failed.result.current.size).toBe(0);
  });
});

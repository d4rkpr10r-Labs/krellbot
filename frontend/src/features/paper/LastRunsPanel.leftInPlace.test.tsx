// A stopped run that left its position and resting stop in the paper wallet
// reads "Stopped, position left in place" in Paper runs, with the same plain
// sentence Paper status and Portfolio show, instead of "closed".
//
// SYNTHETIC FIXTURES: every history and leftover below is in-memory test data
// standing in for the loopback paper API. Numbers are fixture data, not
// market performance.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LastRunsPanel } from "./LastRunsPanel";
import type { PaperClient, PaperRun, PaperRunsClient } from "./client";
import type { PaperLeftInPlaceRun } from "./leftInPlace";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function run(overrides: Partial<PaperRun>): PaperRun {
  return {
    venue: "coinbase",
    pair: "ETH-USD",
    pack_id: "eth-breakout",
    first_ts_ms: Date.UTC(2026, 2, 2, 0, 0, 0),
    last_ts_ms: Date.UTC(2026, 2, 2, 17, 0, 0),
    ticks_total: 18,
    last_refusal_code: null,
    mode: "paper",
    status: "closed",
    summary: "18 ticks, 3 fills, no refusal, closed",
    recent_fills: [{ coid: "entry-eth-17", side: "buy", ts_ms: 1_000 }],
    ...overrides,
  };
}

const ETH = run({});
const BTC = run({ venue: "binance", pair: "BTCUSDT", pack_id: "btc-sma", status: "active", summary: "18 ticks, 3 fills, no refusal, active" });
const SOL = run({ venue: "kraken", pair: "SOLUSD", pack_id: "mode-dca", summary: "18 ticks, 10 fills, last refusal daily_loss_limit, closed" });

const ETH_LEFT: PaperLeftInPlaceRun = {
  venue: "coinbase",
  pair: "ETH-USD",
  pack_id: "eth-breakout",
  left_in_place: { asset: "ETH", qty: "0.16856", stop: "1634.10" },
};
const SENTENCE = "Left in place when you stopped this run: 0.16856 ETH, stop at 1634.10. This record alone cannot confirm whether exits are managed.";

function makeClient(left: PaperLeftInPlaceRun[] | Error | undefined) {
  const listRuns = vi.fn().mockResolvedValue({ schema_version: "1", runs: [ETH, BTC, SOL] });
  const listLeftInPlace =
    left instanceof Error ? vi.fn().mockRejectedValue(left) : vi.fn().mockResolvedValue(left ?? []);
  const client = {
    getStatus: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listRuns,
    ...(left === undefined ? {} : { listLeftInPlace }),
  } as unknown as PaperClient & PaperRunsClient;
  return { client, listRuns, listLeftInPlace };
}

async function renderLoaded(client: PaperClient & PaperRunsClient): Promise<void> {
  render(<LastRunsPanel client={client} />);
  await screen.findByTestId("paper-last-runs-table");
}

const row = (venue: string, pair: string) => screen.getByTestId(`paper-last-runs-row-${venue}-${pair}`);
const chip = (venue: string, pair: string) => screen.getByTestId(`paper-last-runs-status-${venue}-${pair}`);

describe("LastRunsPanel: a stopped run's leftovers", () => {
  it("labels the run stopped with its position left in place, and says what was left", async () => {
    const { client } = makeClient([ETH_LEFT]);
    await renderLoaded(client);
    await waitFor(() => expect(chip("coinbase", "ETH-USD").textContent).toBe("Stopped, position left in place"));
    const eth = row("coinbase", "ETH-USD");
    expect(within(eth).getByTestId("paper-last-runs-left-coinbase-ETH-USD").textContent).toBe(SENTENCE);
    expect(eth.querySelector(".kbot-paper-runs__result")?.textContent).toBe(
      "18 ticks, 3 fills, no refusal, stopped, position left in place",
    );
    expect(eth.textContent).not.toMatch(/closed/);
  });

  it("says the same in the run's detail, whose summary matches its row", async () => {
    const { client } = makeClient([ETH_LEFT]);
    await renderLoaded(client);
    await waitFor(() => expect(chip("coinbase", "ETH-USD").textContent).toBe("Stopped, position left in place"));
    fireEvent.click(row("coinbase", "ETH-USD"));
    const detail = screen.getByTestId("paper-last-runs-detail");
    expect(within(detail).getByTestId("paper-last-runs-detail-summary").textContent).toBe(
      row("coinbase", "ETH-USD").querySelector(".kbot-paper-runs__result")?.textContent,
    );
    expect(within(detail).getByTestId("paper-last-runs-detail-left").textContent).toBe(SENTENCE);
  });

  it("says there is no stop when none rests", async () => {
    const { client } = makeClient([{ ...ETH_LEFT, left_in_place: { ...ETH_LEFT.left_in_place, stop: null } }]);
    await renderLoaded(client);
    expect((await screen.findByTestId("paper-last-runs-left-coinbase-ETH-USD")).textContent).toBe(
      "Left in place when you stopped this run: 0.16856 ETH, with no stop. This record alone cannot confirm whether exits are managed.",
    );
  });

  it("leaves a run with nothing left, and a running one, as they were", async () => {
    // A leftover listed for a running strategy is never shown: that run manages its position.
    const { client } = makeClient([ETH_LEFT, { ...ETH_LEFT, venue: "binance", pair: "BTCUSDT", pack_id: "btc-sma" }]);
    await renderLoaded(client);
    await waitFor(() => expect(chip("coinbase", "ETH-USD").textContent).toBe("Stopped, position left in place"));
    expect(chip("kraken", "SOLUSD").textContent).toBe("closed");
    expect(row("kraken", "SOLUSD").querySelector(".kbot-paper-runs__result")?.textContent).toBe(SOL.summary);
    expect(chip("binance", "BTCUSDT").textContent).toBe("active");
    expect(screen.queryByTestId("paper-last-runs-left-kraken-SOLUSD")).toBeNull();
    expect(screen.queryByTestId("paper-last-runs-left-binance-BTCUSDT")).toBeNull();
  });

  it("reads what was left again on Refresh", async () => {
    const { client, listLeftInPlace } = makeClient([ETH_LEFT]);
    await renderLoaded(client);
    await waitFor(() => expect(chip("coinbase", "ETH-USD").textContent).toBe("Stopped, position left in place"));
    listLeftInPlace.mockResolvedValue([]);
    fireEvent.click(screen.getByTestId("paper-last-runs-refresh"));
    await waitFor(() => expect(chip("coinbase", "ETH-USD").textContent).toBe("closed"));
    expect(listLeftInPlace).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("paper-last-runs-left-coinbase-ETH-USD")).toBeNull();
  });

  it("shows the runs as before when the client cannot read leftovers, or the read fails", async () => {
    for (const left of [undefined, new Error("paper left-in-place refused: 500")]) {
      const { client } = makeClient(left);
      await renderLoaded(client);
      expect(chip("coinbase", "ETH-USD").textContent).toBe("closed");
      expect(screen.queryByTestId("paper-last-runs-error")).toBeNull();
      cleanup();
    }
  });

  it("keeps the leftover sentence wrapping inside its cell at 390px, in the caution tone", () => {
    const here = dirname(fileURLToPath(import.meta.url));
    const css = readFileSync(join(here, "LastRunsPanel.signal.css"), "utf8");
    const rule = /\.kbot-paper-runs \.kbot-paper-runs__left\s*\{([^}]*)\}/.exec(css)?.[1] ?? "";
    expect(rule).toMatch(/overflow-wrap:\s*anywhere/);
    expect(rule).toMatch(/white-space:\s*normal/);
    expect(rule).toMatch(/var\(--caution-text/);
  });
});

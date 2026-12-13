import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperStatus } from "./client";
import type { PaperLeftInPlaceRun } from "./leftInPlace";

/**
 * After Stop paper run, the stop note also says what the stopped run left in
 * its paper wallet: the strategy-owned position and its resting stop, which
 * remain under exit management. Numbers are synthetic.
 */

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const armed = (pair: string): PaperStatus => ({
  schema_version: "1",
  armed: true,
  venue: "coinbase",
  pair,
  mode: "paper",
  pack_id: `pack-${pair}`,
});
const none: PaperStatus = { schema_version: "1", armed: false };

const ETH_LEFT: PaperLeftInPlaceRun = {
  venue: "coinbase",
  pair: "ETH-USD",
  pack_id: "pack-ETH-USD",
  left_in_place: { asset: "ETH", qty: "0.16856", stop: "1634.10" },
};

/** Runs on coinbase; stopping one removes it. `left` is what the leftovers read returns once stopped. */
function makeClient(running: string[], left: PaperLeftInPlaceRun[] | Error) {
  let stopped = false;
  const getLeftInPlace = vi.fn(async (select: { venue: string; pair: string }) => {
    if (left instanceof Error) throw left;
    return stopped ? left.filter((run) => run.venue === select.venue && run.pair === select.pair) : [];
  });
  const client = {
    getStatus: vi.fn((select?: { venue: string; pair: string }) => {
      const pair = select?.pair ?? running[0];
      return Promise.resolve(pair !== undefined && running.includes(pair) ? armed(pair) : none);
    }),
    disarm: vi.fn(async (_venue: string, pair: string) => {
      running.splice(running.indexOf(pair), 1);
      stopped = true;
      return {
        schema_version: "1",
        code: "disarmed",
        ok: true,
        message: "disarmed",
        effect: "changed",
        revision_before: "a",
        revision_after: "b",
      };
    }),
    getLeftInPlace,
  } as unknown as PaperClient;
  return { client, getLeftInPlace };
}

async function stopEth(client: PaperClient): Promise<HTMLElement> {
  render(<StatusPanel client={client} select={{ venue: "coinbase", pair: "ETH-USD" }} />);
  fireEvent.click(await screen.findByRole("button", { name: /^stop paper run$/i }));
  return screen.findByRole("status");
}

describe("StatusPanel stop note: what a stopped run leaves in place", () => {
  it("says the position and resting stop left in place, and holds focus on that note", async () => {
    const { client, getLeftInPlace } = makeClient(["ETH-USD"], [ETH_LEFT]);
    const note = await stopEth(client);
    expect(note.getAttribute("data-testid")).toBe("paper-status-stopped-note");
    expect(note.textContent).toBe(
      "Stopped pack-ETH-USD on coinbase ETH-USD. " +
        "Left in place when you stopped this run: 0.16856 ETH, stop at 1634.10. The strategy keeps managing exits on paper ticks until this position is sold.",
    );
    expect(document.activeElement).toBe(note);
    // Read once, for the stopped market, after the stop was confirmed.
    expect(getLeftInPlace.mock.calls).toEqual([[{ venue: "coinbase", pair: "ETH-USD" }]]);
  });

  it("says it before naming the run the panel shows next", async () => {
    const { client } = makeClient(["ETH-USD", "BTC-USD"], [ETH_LEFT]);
    const note = await stopEth(client);
    expect(note.textContent).toBe(
      "Stopped pack-ETH-USD on coinbase ETH-USD. " +
        "Left in place when you stopped this run: 0.16856 ETH, stop at 1634.10. The strategy keeps managing exits on paper ticks until this position is sold. " +
        "Showing pack-BTC-USD on coinbase BTC-USD, still running.",
    );
    expect(document.activeElement).toBe(note);
  });

  it("says there is no stop when none rests", async () => {
    const { client } = makeClient(["ETH-USD"], [{ ...ETH_LEFT, left_in_place: { ...ETH_LEFT.left_in_place, stop: null } }]);
    const note = await stopEth(client);
    expect(note.textContent).toBe(
      "Stopped pack-ETH-USD on coinbase ETH-USD. " +
        "Left in place when you stopped this run: 0.16856 ETH, with no stop. The strategy keeps managing exits on paper ticks until this position is sold.",
    );
  });

  it("keeps the note as it was when nothing is left, or only another strategy's on that market", async () => {
    const other = { ...ETH_LEFT, pack_id: "older-ETH-pack" };
    const { client } = makeClient(["ETH-USD"], [other]);
    const note = await stopEth(client);
    expect(note.textContent).toBe("Stopped pack-ETH-USD on coinbase ETH-USD.");
  });

  it("keeps the note as it was when the leftovers read fails", async () => {
    const { client } = makeClient(["ETH-USD", "BTC-USD"], new Error("paper left-in-place refused: 500"));
    const note = await stopEth(client);
    expect(note.textContent).toBe(
      "Stopped pack-ETH-USD on coinbase ETH-USD. Showing pack-BTC-USD on coinbase BTC-USD, still running.",
    );
    expect(document.activeElement).toBe(note);
  });
});

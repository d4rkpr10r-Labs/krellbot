/**
 * Why different? belongs to the paper run the status shows. Picking another
 * run closes an open comparison, and the earlier run's late answer never
 * appears. Every client is an in-memory fake.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { PaperClient, PaperCommandResult, PaperStatus, PaperStatusSelect } from "./client";
import { StatusPanel } from "./StatusPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const ETH = { venue: "coinbase", pair: "ETH-USD", pack: "j10-eth-breakout" };
const SOL = { venue: "kraken", pair: "SOLUSD", pack: "mode-dca" };
type Market = typeof ETH;

const pick = (select?: PaperStatusSelect): Market => (select?.pair === SOL.pair ? SOL : ETH);
const OK: PaperCommandResult = {
  schema_version: "1", code: "ok", ok: true, message: "ok", effect: "changed", revision_before: "a", revision_after: "b",
};

function client(): PaperClient {
  return {
    getStatus: vi.fn((select?: PaperStatusSelect) => {
      const m = pick(select);
      const status: PaperStatus = {
        schema_version: "1", armed: true, venue: m.venue, pair: m.pair, entries_paused: false, mode: "paper",
        pack_id: m.pack, armed_count: 2,
      };
      return Promise.resolve(status);
    }),
    getPosition: vi.fn((select?: PaperStatusSelect) => {
      const m = pick(select);
      return Promise.resolve({
        schema_version: "1", armed: true, venue: m.venue, pair: m.pair, mode: "paper", free_cash: "900",
        holdings: [], as_of_run: null,
      });
    }),
    pauseEntries: vi.fn().mockResolvedValue(OK),
    resumeEntries: vi.fn().mockResolvedValue(OK),
    disarm: vi.fn().mockResolvedValue(OK),
  };
}

it("closes an open comparison when the status shows another run and drops the earlier answer", async () => {
  let answer: (body: object) => void = () => undefined;
  const compare: string[] = [];
  vi.stubGlobal("fetch", (url: string) => {
    if (!url.startsWith("/api/v1/paper/replay-compare")) return Promise.resolve(new Response(null, { status: 404 }));
    compare.push(url);
    return new Promise<Response>((resolve) => { answer = (body) => resolve(Response.json(body)); });
  });
  const paper = client();
  const view = render(<StatusPanel client={paper} select={{ venue: ETH.venue, pair: ETH.pair }} />);
  const toggle = await screen.findByRole("button", { name: "Why different?" });
  fireEvent.click(toggle);
  expect(await screen.findByText("Comparing the full interval…")).toBeDefined();
  expect(compare).toEqual([expect.stringContaining("venue=coinbase&pair=ETH-USD&start=first")]);

  view.rerender(<StatusPanel client={paper} select={{ venue: SOL.venue, pair: SOL.pair }} />);
  await waitFor(() =>
    expect(screen.getByTestId("paper-status-pack").textContent).toBe(`${SOL.pack} on ${SOL.venue} ${SOL.pair}`),
  );
  expect(screen.getByRole("button", { name: "Why different?" }).getAttribute("aria-expanded")).toBe("false");
  answer({
    schema_version: "1", mode: "paper", venue: ETH.venue, pair: ETH.pair, pack_id: ETH.pack,
    status: "unavailable", unavailable: { message: "Late ETH answer." },
  });
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(screen.queryByText(/Late ETH answer/)).toBeNull();
  expect(screen.queryByText("Comparing the full interval…")).toBeNull();
  expect(compare).toHaveLength(1);
});

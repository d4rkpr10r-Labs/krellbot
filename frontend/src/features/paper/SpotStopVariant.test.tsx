import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LastRunsPanel } from "./LastRunsPanel";
import type { PaperClient, PaperRunsClient } from "./client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function open() {
  const run = {
    venue: "coinbase",
    pair: "ETH-USD",
    pack_id: "eth",
    mode: "paper",
    first_ts_ms: 1,
    last_ts_ms: 2,
    ticks_total: 24,
    status: "active",
    last_refusal_code: null,
    summary: "24 ticks",
    recent_fills: [],
  };
  const client = {
    listRuns: vi.fn().mockResolvedValue({ schema_version: "1", runs: [run] }),
  } as unknown as PaperClient & PaperRunsClient;
  render(<LastRunsPanel client={client} />);
  fireEvent.click(await screen.findByTestId("paper-last-runs-row-coinbase-ETH-USD"));
  fireEvent.click(screen.getByText("Replay a stop rule"));
}

it("selects a versioned stop model on an active run and discards old results on change", async () => {
  const sha = "f".repeat(64);
  const fetch = vi.fn().mockResolvedValue(
    Response.json({
      schema_version: "1",
      status: "simulated",
      venue: "coinbase",
      pair: "ETH-USD",
      pack_id: "eth",
      stop_model: { id: "ratcheted_v1", assumptions: "Only raises on continuing entry signals." },
      first_stop: { index: 10, bar_ts: 1772445600000, trigger: "3403.11", price: "3059.98" },
      stop_count: 1,
      raise_count: 5,
      pnl: "-2",
      bar_count: 24,
      scenario_sha256: sha,
      ordered_decision_sha256: sha,
      cash_sha256: sha,
      pack_sha256: sha,
      data_manifest_sha256: sha,
    }),
  );
  vi.stubGlobal("fetch", fetch);
  await open();
  expect(fetch).not.toHaveBeenCalled();
  const select = screen.getByLabelText("Stop model");
  fireEvent.change(select, { target: { value: "ratcheted_v1" } });
  fireEvent.click(screen.getByRole("button", { name: "Run stop replay" }));
  expect((await screen.findByText(/First stop/)).textContent).toContain("index 10");
  expect(fetch.mock.calls[0][0]).toContain("stop_model=ratcheted_v1");
  fireEvent.change(select, { target: { value: "static_v1" } });
  expect(screen.queryByText(/First stop/)).toBeNull();
});

it("never substitutes a simulated result for unavailable evidence", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValue(
        Response.json({
          status: "unavailable",
          unavailable: { code: "holdout_locked", message: "Holdout locked." },
        }),
      ),
  );
  await open();
  fireEvent.click(screen.getByRole("button", { name: "Run stop replay" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Holdout locked");
  expect(screen.queryByText(/First stop/)).toBeNull();
});

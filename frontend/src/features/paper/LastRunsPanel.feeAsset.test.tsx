// Pin the zone so the fill-time column is deterministic on any host.
process.env.TZ = "UTC";

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { formatMoney } from "../../components/format/decimalFormat";
import { LastRunsPanel } from "./LastRunsPanel";
import { createLastRunsHttpClient } from "./client";
import type { PaperClient, PaperHistory, PaperRunFills, PaperRunsClient } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// Fixture numbers only, not market performance. A HollaEx buy pays its fee in
// BTC, out of what it bought; its stop sells and pays in USDT.
const BUY_TS = Date.UTC(2026, 2, 2, 5, 0, 0);
const STOP_TS = Date.UTC(2026, 2, 2, 6, 0, 0);

const HISTORY: PaperHistory = {
  schema_version: "1",
  runs: [
    {
      venue: "hollaex",
      pair: "BTC-USDT",
      pack_id: "isolated-hollaex",
      first_ts_ms: BUY_TS,
      last_ts_ms: STOP_TS,
      ticks_total: 2,
      last_refusal_code: null,
      mode: "paper",
      status: "active",
      summary: "2 ticks, 2 fills, no refusal, active",
      recent_fills: [
        { coid: "buy-1", side: "buy", ts_ms: BUY_TS },
        { coid: "stop-1", side: "sell", ts_ms: STOP_TS },
      ],
    },
  ],
};

const WIRE = {
  schema_version: "1",
  mode: "paper",
  venue: "hollaex",
  pair: "BTC-USDT",
  base: "BTC",
  quote: "USDT",
  fills: [
    { coid: "buy-1", side: "buy", kind: "market", qty: "0.00275", price: "90045.00", fee: "0.0000034375", fee_asset: "BTC", trigger: null, ts_ms: BUY_TS },
    { coid: "stop-1", side: "sell", kind: "stop", qty: "0.00270", price: "79960.00", fee: "0.269865000000", fee_asset: "USDT", trigger: "85500.00", ts_ms: STOP_TS },
  ],
};

function jsonResponse(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

async function readFills(body: unknown): Promise<PaperRunFills> {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(body)));
  return createLastRunsHttpClient().listRunFills("hollaex", "BTC-USDT");
}

type Client = PaperClient & PaperRunsClient;

function clientWith(fills: PaperRunFills): Client {
  return {
    getStatus: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listRuns: vi.fn().mockImplementation(async () => structuredClone(HISTORY)),
    listRunFills: vi.fn().mockResolvedValue(fills),
  } as unknown as Client;
}

async function feeCells(fills: PaperRunFills): Promise<string[]> {
  render(<LastRunsPanel client={clientWith(fills)} />);
  await waitFor(() => expect(screen.getByTestId("paper-last-runs-table")).toBeDefined());
  fireEvent.click(screen.getByTestId("paper-last-runs-row-hollaex-BTC-USDT"));
  const table = screen.getByTestId("paper-last-runs-fills-table");
  const heads = Array.from(table.querySelectorAll("thead th")).map((th) => th.textContent ?? "");
  const fee = heads.indexOf("Fee");
  await waitFor(() => expect(table.querySelector("tbody tr td:nth-child(4)")?.textContent).not.toBe("—"));
  return Array.from(table.querySelectorAll("tbody tr")).map((tr) => tr.querySelectorAll("td")[fee]?.textContent ?? "");
}

describe("a paper fill's fee reads in the asset the wallet took it in", () => {
  it("keeps the fee asset the engine names when it is the run's base or quote", async () => {
    const fills = await readFills(WIRE);

    expect(fills.fills.map((fill) => [fill.fee, fill.fee_asset])).toEqual([
      ["0.0000034375", "BTC"],
      ["0.269865000000", "USDT"],
    ]);
  });

  it("leaves the fee asset out when the engine names none, and drops a fee named in any other asset", async () => {
    const fills = await readFills({
      ...WIRE,
      fills: [
        { ...WIRE.fills[0], fee_asset: undefined },
        { ...WIRE.fills[0], fee_asset: null },
        { ...WIRE.fills[0], fee_asset: "ETH" },
        { ...WIRE.fills[0], fee_asset: "" },
        { ...WIRE.fills[1], fee_asset: 5 },
      ],
    });

    expect(fills.fills.map((fill) => [fill.fee, "fee_asset" in fill])).toEqual([
      ["0.0000034375", false],
      ["0.0000034375", false],
      [null, false],
      [null, false],
      [null, false],
    ]);
  });

  it("shows a HollaEx buy's BTC fee in BTC and its stop's fee in USDT", async () => {
    const fills = await readFills(WIRE);

    const cells = await feeCells(fills);

    expect(cells).toEqual([formatMoney("0.0000034375", "BTC"), "0.27 USDT"]);
    expect(cells[0]).toMatch(/^0\.0000034\d BTC$/);
  });

  it("reads a fee in the quote only when the engine names no asset for it", async () => {
    const fills = await readFills({ ...WIRE, fills: WIRE.fills.map(({ fee_asset: _asset, ...fill }) => fill) });

    expect(await feeCells(fills)).toEqual([formatMoney("0.0000034375", "USDT"), "0.27 USDT"]);
  });
});

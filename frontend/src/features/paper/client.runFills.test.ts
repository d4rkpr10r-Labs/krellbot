import { afterEach, describe, expect, it, vi } from "vitest";
import { createLastRunsHttpClient } from "./client";
import { getCsrf } from "../../session";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

const ETH_FILLS = {
  schema_version: "1",
  mode: "paper",
  venue: "coinbase",
  pair: "ETH-USD",
  base: "ETH",
  quote: "USD",
  fills: [
    { coid: "entry-ETH-USD-1", side: "buy", kind: "market", qty: "0.10696", price: "3402.81", fee: "4.36", trigger: null, ts_ms: 1_000 },
    { coid: "stop-ETH-USD-7200000", side: "sell", kind: "stop", qty: "0.10696", price: "3059.98", fee: "3.92", trigger: "3350.55", ts_ms: 2_000 },
  ],
};

describe("listRunFills reads one run's fill prices", () => {
  it("is one of the Paper runs client's reads, beside the runs and what stopped runs left in place", () => {
    expect(Object.keys(createLastRunsHttpClient()).sort()).toEqual(["listLeftInPlace", "listRunFills", "listRuns"]);
  });

  it("GETs /api/v1/paper/fills for the run's venue and pair, with credentials and the CSRF header", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(ETH_FILLS));
    vi.stubGlobal("fetch", fetchMock);

    const fills = await createLastRunsHttpClient().listRunFills("coinbase", "ETH-USD");

    expect(fetchMock).toHaveBeenCalledOnce();
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/paper/fills?venue=coinbase&pair=ETH-USD");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
    expect(init.headers).toEqual({ "X-Krellbot-CSRF": getCsrf() });
    expect(fills).toEqual({ ...ETH_FILLS, mode: undefined });
  });

  it("keeps every amount as the exact decimal string the engine sent", async () => {
    const exact = { ...ETH_FILLS, fills: [{ ...ETH_FILLS.fills[1], qty: "0.100000000000000001", price: "3059.980", fee: "0.0950" }] };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(exact)));

    const [fill] = (await createLastRunsHttpClient().listRunFills("coinbase", "ETH-USD")).fills;

    expect([fill.qty, fill.price, fill.fee, fill.trigger]).toEqual(["0.100000000000000001", "3059.980", "0.0950", "3350.55"]);
  });

  it("drops an amount that is not a plain decimal string instead of coercing it", async () => {
    const odd = { ...ETH_FILLS, fills: [{ ...ETH_FILLS.fills[1], qty: 0.1, price: "3e3", fee: "", trigger: "NaN" }] };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(odd)));

    const [fill] = (await createLastRunsHttpClient().listRunFills("coinbase", "ETH-USD")).fills;

    expect([fill.qty, fill.price, fill.fee, fill.trigger]).toEqual([null, null, null, null]);
  });

  it("refuses a body for another market, so one run never shows another's fills", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ ...ETH_FILLS, pair: "BTC-USD" })));

    await expect(createLastRunsHttpClient().listRunFills("coinbase", "ETH-USD")).rejects.toThrow("fill prices unavailable");
  });

  it("names the refusal code when the read is refused", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ schema_version: "1", code: "invalid_pair", detail: "pair must be a pair id" }, 400)),
    );

    await expect(createLastRunsHttpClient().listRunFills("coinbase", "eth")).rejects.toThrow("fill prices unavailable: invalid_pair");
  });

  it("encodes the venue and pair into the query", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ ...ETH_FILLS, venue: "kraken", pair: "A&B" }));
    vi.stubGlobal("fetch", fetchMock);

    await createLastRunsHttpClient().listRunFills("kraken", "A&B");

    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/paper/fills?venue=kraken&pair=A%26B");
  });
});

it("retains a hosted HollaEx fee in the asset actually charged", async () => {
  const item = {...ETH_FILLS.fills[0], qty:"0.003", fee:"0.00000375", fee_asset:"BTC"};
  const raw={...ETH_FILLS, venue:"hollaex",pair:"BTC-USDT",base:"BTC",quote:"USDT",fills:[item]};
  vi.stubGlobal("fetch",vi.fn().mockResolvedValue(jsonResponse(raw)));
  const [fill]=(await createLastRunsHttpClient().listRunFills("hollaex","BTC-USDT")).fills;
  expect(fill).toEqual(item);
});

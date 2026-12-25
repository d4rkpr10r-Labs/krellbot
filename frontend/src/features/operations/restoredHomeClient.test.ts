import { afterEach, describe, expect, it, vi } from "vitest";
import { adaptRestoredHomeView, createRestoredHomeHttpClient } from "./restoredHomeClient";

vi.mock("../../session", () => ({
  getCsrf: () => "test-csrf",
}));

/** One held venue as the engine sends it: Kraken agrees with the restored records. */
function heldKraken(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    venue: "kraken",
    label: "Kraken",
    message: "This home was restored from a backup. The exchange agrees with the restored records.",
    record_readable: true,
    account: {
      available: true,
      key_source: "keychain",
      label: "Kraken account",
      message: "Krellbot reads this account with the trade-only key in this computer's keychain.",
      balances: [
        { asset: "SUI", amount: "5" },
        { asset: "USD", amount: "120.5" },
      ],
    },
    arms: [
      {
        pack_id: "trend-follow",
        pair: "SUIUSD",
        base: "SUI",
        label: "Trend follow",
        agrees: true,
        message: "Kraken agrees with the restored records for this run.",
        restored: { position: "5", stop_qty: "5", unknown_orders: 0 },
        venue: { position: "5", stops: [{ qty: "5", stop_price: "1.2" }], other_orders: 1 },
      },
    ],
    can_confirm: true,
    confirm_token: "a".repeat(64),
    ...overrides,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("createRestoredHomeHttpClient", () => {
  it("reads the comparison with the session's cookie and CSRF header", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ schema_version: "1", venues: [heldKraken()] }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const view = await createRestoredHomeHttpClient().getRestoredHome();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/operations/restored-home");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
    expect((init.headers as Record<string, string>)["X-Krellbot-CSRF"]).toBe("test-csrf");
    const [block] = view.venues;
    expect(block.venue).toBe("kraken");
    expect(block.can_confirm).toBe(true);
    expect(block.account.balances).toEqual([
      { asset: "SUI", amount: "5" },
      { asset: "USD", amount: "120.5" },
    ]);
    expect(block.arms[0].venue.stops).toEqual([{ qty: "5", stop_price: "1.2" }]);
  });

  it("throws when the read is refused, so nothing is shown as known", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ ok: false, status: 403, json: async () => ({ detail: "forbidden" }) }),
    );
    await expect(createRestoredHomeHttpClient().getRestoredHome()).rejects.toThrow(/403/);
  });

  it("confirms the venue and the exact comparison it was shown, through the state-change gate", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        schema_version: "1",
        code: "restore_confirmed",
        ok: true,
        message: "Confirmed. The restore no longer holds live runs on Kraken.",
        effect: "changed",
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = await createRestoredHomeHttpClient().confirmRestoredHome("kraken", "b".repeat(64));

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/operations/restored-home/confirm");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("include");
    const headers = init.headers as Record<string, string>;
    expect(headers["X-Krellbot-CSRF"]).toBe("test-csrf");
    expect(headers["Content-Type"]).toBe("application/json");
    expect(JSON.parse(String(init.body))).toEqual({ venue: "kraken", token: "b".repeat(64) });
    expect(result).toEqual({
      ok: true,
      code: "restore_confirmed",
      message: "Confirmed. The restore no longer holds live runs on Kraken.",
    });
  });

  it("reports a refused confirmation in plain words and never as confirmed", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ ok: false, status: 403, json: async () => ({ detail: "csrf" }) }),
    );
    const refused = await createRestoredHomeHttpClient().confirmRestoredHome("kraken", "c");
    expect(refused.ok).toBe(false);
    expect(refused.message).toBe("The confirmation was not accepted. Nothing changed.");

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 500,
        json: async () => ({ ok: true, message: "Confirmed." }),
      }),
    );
    const failed = await createRestoredHomeHttpClient().confirmRestoredHome("kraken", "c");
    expect(failed.ok).toBe(false);
  });
});

describe("adaptRestoredHomeView", () => {
  it("offers nothing to confirm when a run cannot be shown or the token is missing", () => {
    const brokenArm = adaptRestoredHomeView({
      venues: [heldKraken({ arms: [...(heldKraken().arms as unknown[]), { pair: "" }] })],
    });
    expect(brokenArm.venues[0].arms).toHaveLength(1);
    expect(brokenArm.venues[0].can_confirm).toBe(false);

    const noToken = adaptRestoredHomeView({ venues: [heldKraken({ confirm_token: "" })] });
    expect(noToken.venues[0].can_confirm).toBe(false);

    const noArms = adaptRestoredHomeView({ venues: [heldKraken({ arms: "none" })] });
    expect(noArms.venues[0].can_confirm).toBe(false);
  });

  it("shows an amount it cannot read as unread, never as a number of its own", () => {
    const view = adaptRestoredHomeView({
      venues: [
        heldKraken({
          arms: [
            {
              pack_id: "trend-follow",
              pair: "SUIUSD",
              base: "SUI",
              label: "Trend follow",
              agrees: false,
              message: "",
              restored: { position: "NaN", stop_qty: 5, unknown_orders: -1 },
              venue: { position: null, stops: [{ qty: "five" }], other_orders: 1.5 },
            },
          ],
        }),
      ],
    });
    const [arm] = view.venues[0].arms;
    expect(arm.restored).toEqual({ position: null, stop_qty: null, unknown_orders: null });
    expect(arm.venue).toEqual({ position: null, stops: null, other_orders: null });
  });

  it("reads no venue from a body that names none", () => {
    expect(adaptRestoredHomeView(null)).toEqual({ venues: [] });
    expect(adaptRestoredHomeView({ venues: "kraken" })).toEqual({ venues: [] });
    expect(adaptRestoredHomeView({ venues: [{ label: "Kraken" }] })).toEqual({ venues: [] });
  });
});

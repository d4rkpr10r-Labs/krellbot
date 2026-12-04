import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LivePreflight } from "./LivePreflight";
import { summarizePreflightCode } from "./preflightCodeLabel";

// Preflight asks the venue to check the first order the arm would send
// (Kraken AddOrder with validate=true, or Coinbase's order preview) and the
// panel shows the answer in plain words.

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function respond(body: unknown): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => body,
  } as Response);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

async function submit(venue: string): Promise<void> {
  render(<LivePreflight />);
  fireEvent.change(await screen.findByTestId("live-preflight-account"), {
    target: { value: venue },
  });
  fireEvent.change(screen.getByTestId("live-preflight-revision"), {
    target: { value: "rev-1" },
  });
  fireEvent.click(screen.getByTestId("live-preflight-submit"));
  await waitFor(() => {
    expect(screen.getByTestId("live-preflight-result")).toBeDefined();
  });
}

const BASE = {
  schema_version: "1",
  effect: "unchanged",
  account_id: "kraken",
  revision_id: "rev-1",
  balances: { USD: "1000" },
  permissions: { can_trade: true, can_withdraw: false },
};

describe("LivePreflight order check", () => {
  it("says the venue accepts the order, and shows the order it checked", async () => {
    respond({
      ...BASE,
      code: "ok",
      ok: true,
      message: "sandbox preflight ok",
      order_check: {
        status: "accepted",
        words: "Kraken accepts this order",
        venue: "kraken",
        pair: "XBTUSD",
        qty: "0.00995518",
        stop: "45000.0",
        reasons: [],
      },
    });

    await submit("kraken");

    const answer = screen.getByTestId("live-preflight-order-check");
    expect(answer.textContent).toBe("Kraken accepts this order");
    expect(answer.getAttribute("data-status")).toBe("accepted");
    expect(answer.className).toContain("result-line--ok");
    expect(screen.getByTestId("live-preflight-order").textContent).toBe(
      "first order: buy 0.00995518 XBTUSD, stop 45000.0",
    );
  });

  it("shows the venue's reason when it refuses the order", async () => {
    respond({
      ...BASE,
      account_id: "coinbase",
      code: "order_refused",
      ok: false,
      effect: "refused",
      message: "Coinbase refused this order: Insufficient fund",
      order_check: {
        status: "refused",
        words: "Coinbase refused this order: Insufficient fund",
        venue: "coinbase",
        pair: "BTC-USD",
        qty: "0.00987648",
        stop: "45000.0",
        reasons: ["PREVIEW_INSUFFICIENT_FUND"],
      },
    });

    await submit("coinbase");

    const answer = screen.getByTestId("live-preflight-order-check");
    expect(answer.textContent).toBe("Coinbase refused this order: Insufficient fund");
    expect(answer.className).toContain("result-line--refused");
    expect(screen.getByTestId("live-preflight-result").textContent).toContain(
      "Order refused by the venue",
    );
  });

  it("says why no order was checked, without an order line", async () => {
    respond({
      ...BASE,
      code: "ok",
      ok: true,
      message: "sandbox preflight ok",
      order_check: {
        status: "not_checked",
        words: "No order was checked: Krellbot found no runnable strategy revision with this id.",
        venue: "kraken",
        pair: null,
        qty: null,
        stop: null,
        reasons: [],
      },
    });

    await submit("kraken");

    const answer = screen.getByTestId("live-preflight-order-check");
    expect(answer.textContent).toBe(
      "No order was checked: Krellbot found no runnable strategy revision with this id.",
    );
    expect(answer.className).not.toContain("result-line--ok");
    expect(answer.className).not.toContain("result-line--refused");
    expect(screen.queryByTestId("live-preflight-order")).toBeNull();
  });

  it("shows nothing about an order when the answer carries no order check", async () => {
    respond({ ...BASE, code: "ok", ok: true, message: "sandbox preflight ok" });

    await submit("kraken");

    expect(screen.queryByTestId("live-preflight-order-check")).toBeNull();
    expect(screen.queryByTestId("live-preflight-order")).toBeNull();
  });

  it("labels the order_refused code in plain words", () => {
    expect(summarizePreflightCode("order_refused")).toEqual({
      label: "Order refused by the venue",
      code: "order_refused",
      isKnown: true,
      isUnknown: false,
    });
  });
});

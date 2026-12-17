import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RestoredHomePanel } from "./RestoredHomePanel";
import type {
  RestoredHomeArm,
  RestoredHomeClient,
  RestoredHomeConfirmResult,
  RestoredHomeVenue,
  RestoredHomeView,
} from "./restoredHomeClient";

/**
 * Fake clients only: no network, no keys, no orders. The comparison is the
 * engine's; this panel shows it, and confirms exactly what it showed.
 */

afterEach(() => {
  cleanup();
});

const TOKEN = "f".repeat(64);

function arm(over: Partial<RestoredHomeArm> = {}): RestoredHomeArm {
  return {
    pack_id: "trend-follow",
    pair: "SUIUSD",
    base: "SUI",
    label: "Trend follow",
    agrees: true,
    message: "Kraken agrees with the restored records for this run.",
    restored: { position: "5", stop_qty: "5", unknown_orders: 0 },
    venue: { position: "7.5", stops: [{ qty: "5", stop_price: "1.2" }], other_orders: 1 },
    ...over,
  };
}

function held(over: Partial<RestoredHomeVenue> = {}): RestoredHomeVenue {
  return {
    venue: "kraken",
    label: "Kraken",
    message:
      "This home was restored from a backup. The exchange agrees with the restored records. New live buys " +
      "on Kraken start again once you confirm the account and the records below.",
    record_readable: true,
    account: {
      available: true,
      label: "Kraken account",
      message:
        "Krellbot reads this account with the trade-only key in this computer's keychain. Live runs on Kraken " +
        "use the same key.",
      balances: [
        { asset: "SUI", amount: "7.5" },
        { asset: "USD", amount: "120.5" },
      ],
    },
    arms: [arm()],
    can_confirm: true,
    confirm_token: TOKEN,
    ...over,
  };
}

function client(
  views: RestoredHomeView[],
  confirmRestoredHome: RestoredHomeClient["confirmRestoredHome"] = vi
    .fn<RestoredHomeClient["confirmRestoredHome"]>()
    .mockResolvedValue({
      ok: true,
      code: "restore_confirmed",
      message: "Confirmed. The restore no longer holds live runs on Kraken.",
    }),
): RestoredHomeClient {
  const getRestoredHome = vi.fn<RestoredHomeClient["getRestoredHome"]>();
  for (const view of views) {
    getRestoredHome.mockResolvedValueOnce(view);
  }
  getRestoredHome.mockResolvedValue(views[views.length - 1] ?? { venues: [] });
  return { getRestoredHome, confirmRestoredHome };
}

async function settle(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

describe("RestoredHomePanel", () => {
  it("shows nothing, and reads once, when no restore holds a venue", async () => {
    const quiet = client([{ venues: [] }]);
    const { container } = render(<RestoredHomePanel client={quiet} />);
    await settle();
    expect(container.innerHTML).toBe("");
    expect(quiet.getRestoredHome).toHaveBeenCalledTimes(1);
  });

  it("shows nothing when the comparison cannot be read", async () => {
    const failing: RestoredHomeClient = {
      getRestoredHome: vi.fn().mockRejectedValue(new Error("no network in this test")),
      confirmRestoredHome: vi.fn(),
    };
    const { container } = render(<RestoredHomePanel client={failing} />);
    await settle();
    expect(container.innerHTML).toBe("");
    expect(failing.confirmRestoredHome).not.toHaveBeenCalled();
  });

  it("shows the account it will use and each run's restored records beside what the exchange reports", async () => {
    render(<RestoredHomePanel client={client([{ venues: [held()] }])} />);
    const block = await screen.findByTestId("ops-restored-home-venue-kraken");
    expect(screen.getByRole("heading", { name: "Restored home" })).toBeTruthy();

    const account = within(block).getByTestId("ops-restored-home-account-kraken");
    expect(account.textContent).toContain("Kraken account");
    expect(account.textContent).toContain("trade-only key");
    expect(account.textContent).toContain("SUI7.5");
    expect(account.textContent).toContain("USD120.5");

    const restored = within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD-restored");
    expect(restored.textContent).toContain("Restored records");
    expect(restored.textContent).toContain("5 SUI held for this run.");
    expect(restored.textContent).toContain("This run needs a stop covering 5 SUI.");
    expect(restored.textContent).toContain("No order with an unknown outcome.");

    const venue = within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD-venue");
    expect(venue.textContent).toContain("Kraken reports now");
    expect(venue.textContent).toContain("7.5 SUI in the account.");
    expect(venue.textContent).toContain("This run's stop covers 5 SUI at 1.2.");
    expect(venue.textContent).toContain("1 other order on this market, left as it is.");

    expect(within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD").textContent).toContain(
      "Kraken · SUI/USD",
    );
    // Plain sentences: no engine code reaches the screen.
    expect(screen.getByTestId("ops-restored-home").textContent).not.toMatch(/_/);
  });

  it("offers no confirmation while the exchange does not agree, and says why", async () => {
    const disagreeing = held({
      message:
        "This home was restored from a backup. New live buys on Kraken wait until you confirm the account and " +
        "the records below, and sales and stop changes wait until the exchange agrees with the records.",
      arms: [
        arm({
          agrees: false,
          message: "Kraken holds less SUI than the restored records, so nothing is sold for this run.",
          restored: { position: "5", stop_qty: "5", unknown_orders: 2 },
          venue: { position: "1", stops: null, other_orders: null },
        }),
      ],
      can_confirm: false,
    });
    render(<RestoredHomePanel client={client([{ venues: [disagreeing] }])} />);
    const block = await screen.findByTestId("ops-restored-home-venue-kraken");
    expect(within(block).queryByRole("button", { name: /Confirm/ })).toBeNull();
    expect(within(block).getByTestId("ops-restored-home-message-kraken").className).toContain("--caution");
    expect(within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD-message").textContent).toContain(
      "nothing is sold",
    );
    const restored = within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD-restored");
    expect(restored.textContent).toContain(
      "2 orders with an unknown outcome. Krellbot never sends them again. When the kill switch is released and " +
        "live ticks run on this exchange again (they need a live grant for this market), each live tick asks " +
        "Kraken about them.",
    );
    const venue = within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD-venue");
    expect(venue.textContent).toContain("This run's stops were not read.");
  });

  const HELD_MESSAGE =
    "This home was restored from a backup. New live buys on Kraken wait until you confirm the account and " +
    "the records below, and sales and stop changes wait until the exchange agrees with the records.";

  it("says a restored buy the exchange has not answered for waits for its answer", async () => {
    const unanswered =
      "An order in the restored records has an unknown outcome. Krellbot never sends it again. When the kill " +
      "switch is released and live ticks run on this exchange again (they need a live grant for this market), " +
      "each live tick asks the exchange for that order's own record, and the comparison runs again once the " +
      "exchange answers.";
    const waiting = held({
      message: HELD_MESSAGE,
      arms: [
        arm({
          agrees: false,
          message: unanswered,
          restored: { position: "0", stop_qty: "0", unknown_orders: 1 },
          venue: { position: "5", stops: null, other_orders: null },
        }),
      ],
      can_confirm: false,
    });
    const fake = client([{ venues: [waiting] }]);
    render(<RestoredHomePanel client={fake} />);
    const block = await screen.findByTestId("ops-restored-home-venue-kraken");

    expect(within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD-message").textContent).toBe(unanswered);
    const restored = within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD-restored");
    expect(restored.textContent).toContain(
      "1 order with an unknown outcome. Krellbot never sends it again. When the kill switch is released and live " +
        "ticks run on this exchange again (they need a live grant for this market), each live tick asks Kraken " +
        "about it.",
    );
    expect(within(block).queryByRole("button", { name: /Confirm/ })).toBeNull();
    expect(fake.confirmRestoredHome).not.toHaveBeenCalled();
  });

  it("says nothing of live ticks for an order with an unknown outcome in a build that runs none", async () => {
    // The engine's words for the paper-only build, which is what ships: no live grant can be typed there.
    const paperOnly = held({
      message:
        "v0.9.7 is a paper-only release: live order send is disabled regardless of environment, stored keys, or " +
        "authorization. This is temporary; an owner-approved code change can re-enable live trading.",
      account: {
        available: false,
        label: "Kraken account",
        message: "Krellbot does not read the Kraken account in this build.",
        balances: [],
      },
      arms: [
        arm({
          agrees: false,
          message: "Krellbot does not read the exchange for this run in this build.",
          restored: { position: "0", stop_qty: "0", unknown_orders: 1 },
          venue: { position: null, stops: null, other_orders: null },
        }),
      ],
      can_confirm: false,
    });
    const fake = client([{ venues: [paperOnly] }]);
    render(<RestoredHomePanel client={fake} />);
    const block = await screen.findByTestId("ops-restored-home-venue-kraken");

    const restored = within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD-restored");
    expect(restored.textContent).toContain("1 order with an unknown outcome. Krellbot never sends it again.");
    expect(restored.textContent).not.toContain("live tick");
    expect(restored.textContent).not.toContain("grant");
    expect(within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD-venue").textContent).toContain(
      "Not read.",
    );
    expect(within(block).queryByRole("button", { name: /Confirm/ })).toBeNull();
    expect(fake.confirmRestoredHome).not.toHaveBeenCalled();
  });

  it("says a restored buy that filled has nothing from Krellbot protecting it, and offers no confirmation", async () => {
    const unprotected =
      "The exchange has answered: this run's buy, not yet settled in the restored records, filled 5. Now the " +
      "account holds 5, no stop from this run rests on this market, and Krellbot leaves the other order there alone. " +
      "Krellbot does not place a stop or sell for this run, and never sends the buy again: the restored records " +
      "cannot show these 5 are still this run's, because another copy of this home may have traded after the " +
      "backup. So nothing from Krellbot protects these 5. You can place a stop or sell at the exchange yourself, " +
      "and Krellbot leaves those orders alone while this run is held. This run's buys, sales and stop changes " +
      "stay held, the account and records cannot be confirmed, and the hold does not clear by itself.";
    const filled = held({
      message: HELD_MESSAGE,
      arms: [
        arm({
          agrees: false,
          message: unprotected,
          restored: { position: "5", stop_qty: "5", unknown_orders: 0 },
          venue: { position: "5", stops: [], other_orders: 1 },
        }),
      ],
      can_confirm: false,
    });
    const fake = client([{ venues: [filled] }]);
    render(<RestoredHomePanel client={fake} />);
    const block = await screen.findByTestId("ops-restored-home-venue-kraken");

    const message = within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD-message");
    expect(message.textContent).toBe(unprotected);
    expect(message.className).toContain("--caution");
    expect(message.textContent).not.toContain("once the exchange answers");
    // The exchange has answered: no order of this run is left with an unknown outcome.
    const restored = within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD-restored");
    expect(restored.textContent).toContain("No order with an unknown outcome.");
    expect(restored.textContent).not.toContain("asks Kraken");
    // The cover the records need, beside "nothing protects these 5": never a line that reads as protection.
    expect(restored.textContent).toContain("This run needs a stop covering 5 SUI.");
    expect(restored.textContent).not.toContain("Stops covering");
    const venue = within(block).getByTestId("ops-restored-home-arm-kraken-SUIUSD-venue");
    expect(venue.textContent).toContain("5 SUI in the account.");
    expect(venue.textContent).toContain("No stop from this run.");
    expect(venue.textContent).toContain("1 other order on this market, left as it is.");
    // No control the build lacks: no confirmation, and nothing is sent from here.
    expect(within(block).queryByRole("button", { name: /Confirm/ })).toBeNull();
    expect(within(block).queryAllByRole("button")).toEqual([]);
    expect(fake.confirmRestoredHome).not.toHaveBeenCalled();
  });

  it("confirms the venue with the comparison it showed, then reads again", async () => {
    const confirmRestoredHome = vi
      .fn<RestoredHomeClient["confirmRestoredHome"]>()
      .mockResolvedValue({
        ok: true,
        code: "restore_confirmed",
        message:
          "Confirmed. The restore no longer holds live runs on Kraken. The kill switch is still on: new buys " +
          "start once you release it.",
      });
    const fake = client([{ venues: [held()] }, { venues: [] }], confirmRestoredHome);
    render(<RestoredHomePanel client={fake} />);
    const confirm = await screen.findByRole("button", { name: "Confirm the Kraken account and records" });

    fireEvent.click(confirm);

    await waitFor(() => expect(fake.getRestoredHome).toHaveBeenCalledTimes(2));
    expect(confirmRestoredHome).toHaveBeenCalledTimes(1);
    expect(confirmRestoredHome).toHaveBeenCalledWith("kraken", TOKEN);
    const result = await screen.findByTestId("ops-restored-home-result-kraken");
    expect(result.getAttribute("role")).toBe("status");
    expect(result.textContent).toContain("The kill switch is still on");
    // The venue is no longer held: its comparison and its button are gone, the answer stays.
    expect(screen.queryByTestId("ops-restored-home-venue-kraken")).toBeNull();
    expect(screen.queryByRole("button", { name: /Confirm/ })).toBeNull();
  });

  it("sends one confirmation however often the button is pressed", async () => {
    let answer: (value: RestoredHomeConfirmResult) => void = () => undefined;
    const confirmRestoredHome = vi.fn<RestoredHomeClient["confirmRestoredHome"]>(
      () =>
        new Promise<RestoredHomeConfirmResult>((resolve) => {
          answer = resolve;
        }),
    );
    render(<RestoredHomePanel client={client([{ venues: [held()] }], confirmRestoredHome)} />);
    const confirm = await screen.findByRole("button", { name: "Confirm the Kraken account and records" });

    fireEvent.click(confirm);
    fireEvent.click(confirm);
    expect(confirmRestoredHome).toHaveBeenCalledTimes(1);
    expect((screen.getByTestId("ops-restored-home-confirm-kraken") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId("ops-restored-home-confirm-kraken").textContent).toBe("Confirming…");

    await act(async () => {
      answer({ ok: true, code: "restore_confirmed", message: "Confirmed." });
    });
    await settle();
    expect(confirmRestoredHome).toHaveBeenCalledTimes(1);
  });

  it("shows a refused confirmation as an alert and shows the comparison read again", async () => {
    const confirmRestoredHome = vi
      .fn<RestoredHomeClient["confirmRestoredHome"]>()
      .mockResolvedValue({
        ok: false,
        code: "restore_changed",
        message:
          "What the exchange reports changed since you looked. Read the comparison again before you confirm. " +
          "Nothing changed.",
      });
    const changed = held({ confirm_token: "e".repeat(64), arms: [arm({ venue: { ...arm().venue, other_orders: 2 } })] });
    const fake = client([{ venues: [held()] }, { venues: [changed] }], confirmRestoredHome);
    render(<RestoredHomePanel client={fake} />);
    fireEvent.click(await screen.findByRole("button", { name: "Confirm the Kraken account and records" }));

    const result = await screen.findByTestId("ops-restored-home-result-kraken");
    expect(result.getAttribute("role")).toBe("alert");
    expect(result.textContent).toContain("Nothing changed.");
    await waitFor(() =>
      expect(screen.getByTestId("ops-restored-home-arm-kraken-SUIUSD-venue").textContent).toContain(
        "2 other orders on this market, left as they are.",
      ),
    );
  });

  it("says plainly when the confirmation got no answer", async () => {
    const confirmRestoredHome = vi
      .fn<RestoredHomeClient["confirmRestoredHome"]>()
      .mockRejectedValue(new TypeError("Failed to fetch"));
    render(<RestoredHomePanel client={client([{ venues: [held()] }], confirmRestoredHome)} />);
    fireEvent.click(await screen.findByRole("button", { name: "Confirm the Kraken account and records" }));

    const result = await screen.findByTestId("ops-restored-home-result-kraken");
    expect(result.getAttribute("role")).toBe("alert");
    expect(result.textContent).toContain("may not have been saved");
    expect(result.textContent).not.toContain("Failed to fetch");
  });

  it("reads again only when asked, and keeps what it showed if that read fails", async () => {
    const getRestoredHome = vi
      .fn<RestoredHomeClient["getRestoredHome"]>()
      .mockResolvedValueOnce({ venues: [held()] })
      .mockRejectedValueOnce(new Error("engine unavailable"));
    render(<RestoredHomePanel client={{ getRestoredHome, confirmRestoredHome: vi.fn() }} />);
    await screen.findByTestId("ops-restored-home-venue-kraken");
    await settle();
    expect(getRestoredHome).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Read again" }));

    const failed = await screen.findByTestId("ops-restored-home-read-failed");
    expect(failed.getAttribute("role")).toBe("alert");
    expect(failed.textContent).not.toContain("engine unavailable");
    expect(screen.getByTestId("ops-restored-home-venue-kraken")).toBeTruthy();
    expect(getRestoredHome).toHaveBeenCalledTimes(2);
  });

  it("names each held venue apart, with its own confirmation", async () => {
    const coinbase = held({
      venue: "coinbase",
      label: "Coinbase",
      message: "This home was restored from a backup. New live buys on Coinbase wait until you confirm.",
      account: { available: false, label: "Coinbase account", message: "Coinbase did not answer.", balances: [] },
      arms: [
        arm({
          pair: "SUI-USD",
          agrees: false,
          message: "The Coinbase account could not be read, so these records cannot be compared with it yet.",
          venue: { position: null, stops: null, other_orders: null },
        }),
      ],
      can_confirm: false,
      confirm_token: "d".repeat(64),
    });
    render(<RestoredHomePanel client={client([{ venues: [coinbase, held()] }])} />);
    await screen.findByTestId("ops-restored-home-venue-coinbase");
    expect(screen.getByRole("heading", { name: "Coinbase" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Kraken" })).toBeTruthy();
    expect(screen.queryByTestId("ops-restored-home-confirm-coinbase")).toBeNull();
    expect(screen.getByTestId("ops-restored-home-confirm-kraken")).toBeTruthy();
    expect(screen.getByTestId("ops-restored-home-arm-coinbase-SUI-USD-venue").textContent).toBe("Coinbase reports nowNot read.");
  });
});

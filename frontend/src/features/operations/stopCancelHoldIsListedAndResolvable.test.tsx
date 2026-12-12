/**
 * A stop cancel that cannot settle shows in Operations and can be resolved
 * (M46.K7). Each run its stop cancel record holds is listed under Unresolved
 * orders in one plain sentence of fixed words and its market, worded for
 * paper or live, with the stop's order IDs only in a closed Details. Check
 * the stop sends only `operations.settle_stop_cancel` for that venue and
 * pair, whose engine reads the venue's answer and never sends an order; the
 * answer is shown as the engine gave it, and the list reads again.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OperationsView } from "./OperationsView";
import { StopCancelHoldsList } from "./StopCancelHoldsList";
import { UnresolvedOrdersList } from "./UnresolvedOrdersList";
import {
  createHttpClient,
  type AlertRow,
  type OperationsClient,
  type OperationsViewModel,
  type SettleStopCancelResult,
  type StopCancelHoldRow,
  type UnresolvedOrderRow,
} from "./client";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const ORDER_IDS = ["OSTOP1-CANARY-111111", "OSTOP2-CANARY-222222"];

const LIVE_SENTENCE =
  "Krellbot started to cancel the stop of the live run on Kraken · SUI/USD and has not seen the cancel confirmed, so the run's new buys and stop raises are held. Once the stop has left the book, its exits, Close and stop repair are held too, until the exchange shows what the stop did.";
const PAPER_SENTENCE =
  "Krellbot started to cancel the stop of the paper run on Coinbase · BTC/USD and has not seen the cancel confirmed, so the run's new buys and stop raises are held. Once the stop has left the book, its exits, Close and stop repair are held too, and checking the stop cannot end that hold: the paper venue keeps no record of what a cancelled stop did.";
const UNREADABLE_LIVE_SENTENCE =
  "Krellbot cannot read its own record of a stop cancel for the live run on Kraken · SUI/USD, so it cannot tell which stop to look up at the exchange: the run's exits, Close, stop repair, stop raises and new buys are held, and checking the stop cannot end this hold.";
const UNREADABLE_PAPER_SENTENCE =
  "Krellbot cannot read its own record of a stop cancel for the paper run on Coinbase · BTC/USD, so it cannot tell which stop to look up at the paper venue: the run's exits, Close, stop repair, stop raises and new buys are held, and checking the stop cannot end this hold.";

const SETTLED_MESSAGE =
  "The exchange showed what the stop did, so this stop cancel no longer holds the run. Nothing was sent to the exchange.";
const UNAVAILABLE_MESSAGE =
  "The exchange did not show what the stop did, so the hold stays: the run's exits, Close, stop repair, stop raises and new buys wait. The run's next tick that reads a new bar asks again, and you can check the stop again later. Nothing was sent to the exchange.";

function liveHold(over: Partial<StopCancelHoldRow> = {}): StopCancelHoldRow {
  return { venue: "kraken", pair: "SUIUSD", mode: "live", order_ids: [...ORDER_IDS], ...over };
}

function paperHold(over: Partial<StopCancelHoldRow> = {}): StopCancelHoldRow {
  return { venue: "coinbase", pair: "BTC-USD", mode: "paper", order_ids: ["P-1"], ...over };
}

function answer(over: Partial<SettleStopCancelResult> = {}): SettleStopCancelResult {
  return {
    schema_version: "1",
    code: "stop_cancel_settled",
    ok: true,
    effect: "changed",
    message: SETTLED_MESSAGE,
    venue: "kraken",
    pair: "SUIUSD",
    mode: "live",
    ...over,
  };
}

function makeClient(over: Partial<OperationsClient> = {}): OperationsClient {
  return {
    getOperations: vi.fn(),
    promote: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    ackAlert: vi.fn(),
    armLive: vi.fn(),
    resolveOrder: vi.fn(),
    ...over,
  };
}

/** Check the stop sends nothing but its own command: no order, kill, ack or resolve. */
function expectNothingElseSent(client: OperationsClient): void {
  for (const name of [
    "promote",
    "pauseEntries",
    "resumeEntries",
    "engageKill",
    "releaseKill",
    "ackAlert",
    "armLive",
    "resolveOrder",
  ] as const) {
    expect(client[name]).not.toHaveBeenCalled();
  }
}

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

describe("the stop cancel holds client", () => {
  it("reads the holds with the session's read and keeps only well-formed rows", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({
        schema_version: "1",
        holds: [
          { venue: "kraken", pair: "SUIUSD", mode: "live", order_ids: ["A", 7, "", "B"] },
          { venue: "kraken", pair: "ETHUSD", mode: "paper", order_ids: "not-a-list" },
          { venue: "", pair: "SUIUSD", mode: "live", order_ids: [] },
          { venue: "kraken", mode: "live", order_ids: [] },
          { venue: "kraken", pair: "SOLUSD", mode: 3, order_ids: [] },
          "not-a-row",
          null,
        ],
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const rows = await createHttpClient().listStopCancelHolds!();
    expect(fetchMock).toHaveBeenCalledOnce();
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/operations/stop-cancel-holds");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
    expect(rows).toEqual([
      { venue: "kraken", pair: "SUIUSD", mode: "live", order_ids: ["A", "B"] },
      { venue: "kraken", pair: "ETHUSD", mode: "paper", order_ids: [] },
    ]);
  });

  it("says the holds could not be read instead of returning none", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ schema_version: "1", error: "holds_unavailable" }, 503)),
    );
    await expect(createHttpClient().listStopCancelHolds!()).rejects.toThrow(
      "stop cancel holds failed: 503",
    );
  });

  it("posts only operations.settle_stop_cancel with the run's venue and pair", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(answer()));
    vi.stubGlobal("fetch", fetchMock);
    const result = await createHttpClient().settleStopCancel!("kraken", "SUIUSD");
    expect(fetchMock).toHaveBeenCalledOnce();
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/commands");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("include");
    expect(JSON.parse(String(init.body))).toEqual({
      schema_version: "1",
      command: "operations.settle_stop_cancel",
      payload: { venue: "kraken", pair: "SUIUSD" },
    });
    expect(result.code).toBe("stop_cancel_settled");
  });
});

describe("Operations lists each run a stop cancel record holds", () => {
  it("adds nothing while no run is held", async () => {
    const listStopCancelHolds = vi.fn().mockResolvedValue([]);
    const client = makeClient({ listStopCancelHolds, settleStopCancel: vi.fn() });
    const { container } = render(<StopCancelHoldsList client={client} />);
    await waitFor(() => expect(listStopCancelHolds).toHaveBeenCalledOnce());
    expect(container.innerHTML).toBe("");
    expect(screen.queryByTestId("ops-stop-cancel-holds")).toBeNull();
  });

  it("adds nothing for a client without the holds read", () => {
    const { container } = render(<StopCancelHoldsList client={makeClient()} />);
    expect(container.innerHTML).toBe("");
  });

  it("says what a live hold holds and why in one sentence, with its IDs only in a closed Details", async () => {
    const client = makeClient({
      listStopCancelHolds: vi.fn().mockResolvedValue([liveHold()]),
      settleStopCancel: vi.fn(),
    });
    render(<StopCancelHoldsList client={client} />);
    const row = await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
    expect(within(row).getByText("Kraken · SUI/USD")).toBeTruthy();
    expect(within(row).getByTestId("ops-stop-cancel-hold-kraken-SUIUSD-mode").textContent).toBe(
      "Live",
    );
    const sentence = within(row).getByTestId("ops-stop-cancel-hold-kraken-SUIUSD-sentence");
    expect(sentence.textContent).toBe(LIVE_SENTENCE);
    for (const id of ORDER_IDS) {
      expect(sentence.textContent).not.toContain(id);
    }
    expect(sentence.textContent).not.toMatch(/stop-cancels|\.json|KRELLBOT_HOME|Error/);

    const details = within(row).getByTestId(
      "ops-stop-cancel-hold-kraken-SUIUSD-details",
    ) as HTMLDetailsElement;
    expect(details.tagName).toBe("DETAILS");
    expect(details.open).toBe(false);
    const ids = within(details).getByTestId("ops-stop-cancel-hold-kraken-SUIUSD-order-ids");
    for (const id of ORDER_IDS) {
      expect(ids.textContent).toContain(id);
    }
    expect(details.textContent).toContain("kraken SUIUSD");

    const check = within(row).getByRole("button", { name: "Check the stop" });
    expect(check.getAttribute("aria-describedby")).toBe(sentence.id);
    expectNothingElseSent(client);
  });

  it("words a paper hold for the paper venue, never the exchange", async () => {
    render(
      <StopCancelHoldsList
        client={makeClient({
          listStopCancelHolds: vi.fn().mockResolvedValue([paperHold()]),
          settleStopCancel: vi.fn(),
        })}
      />,
    );
    const row = await screen.findByTestId("ops-stop-cancel-hold-coinbase-BTC-USD");
    expect(within(row).getByTestId("ops-stop-cancel-hold-coinbase-BTC-USD-mode").textContent).toBe(
      "Paper",
    );
    const sentence = within(row).getByTestId("ops-stop-cancel-hold-coinbase-BTC-USD-sentence");
    expect(sentence.textContent).toBe(PAPER_SENTENCE);
    expect(sentence.textContent).not.toMatch(/exchange|live/);
  });

  it.each([
    ["live", liveHold({ order_ids: [] }), "ops-stop-cancel-hold-kraken-SUIUSD", UNREADABLE_LIVE_SENTENCE],
    [
      "paper",
      paperHold({ order_ids: [] }),
      "ops-stop-cancel-hold-coinbase-BTC-USD",
      UNREADABLE_PAPER_SENTENCE,
    ],
  ])(
    "lists a %s hold whose record cannot be read in its own sentence, with no stop to check",
    async (_mode, hold, testId, sentence) => {
      const settleStopCancel = vi.fn();
      const client = makeClient({
        listStopCancelHolds: vi.fn().mockResolvedValue([hold]),
        settleStopCancel,
      });
      render(<StopCancelHoldsList client={client} />);
      const row = await screen.findByTestId(testId);
      expect(within(row).getByTestId(`${testId}-sentence`).textContent).toBe(sentence);
      expect(within(row).queryByTestId(`${testId}-order-ids`)).toBeNull();
      expect(within(row).queryByRole("button", { name: "Check the stop" })).toBeNull();
      expect(settleStopCancel).not.toHaveBeenCalled();
      expectNothingElseSent(client);
    },
  );

  it("lists every held run, each with its own action", async () => {
    render(
      <StopCancelHoldsList
        client={makeClient({
          listStopCancelHolds: vi.fn().mockResolvedValue([liveHold(), paperHold()]),
          settleStopCancel: vi.fn(),
        })}
      />,
    );
    const rows = await screen.findByTestId("ops-stop-cancel-hold-rows");
    expect(within(rows).getAllByRole("listitem")).toHaveLength(2);
    expect(within(rows).getAllByRole("button", { name: "Check the stop" })).toHaveLength(2);
  });

  it("says the list could not be read, and Retry reads it again", async () => {
    const listStopCancelHolds = vi
      .fn()
      .mockRejectedValueOnce(new Error("stop cancel holds failed: 503"))
      .mockResolvedValueOnce([liveHold()]);
    render(
      <StopCancelHoldsList
        client={makeClient({ listStopCancelHolds, settleStopCancel: vi.fn() })}
      />,
    );
    const error = await screen.findByTestId("ops-stop-cancel-error");
    expect(error.getAttribute("role")).toBe("alert");
    expect(error.textContent).toContain("Could not load stop cancels");
    fireEvent.click(screen.getByTestId("ops-stop-cancel-retry"));
    await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
    expect(screen.queryByTestId("ops-stop-cancel-error")).toBeNull();
    expect(listStopCancelHolds).toHaveBeenCalledTimes(2);
  });

  it("reads the list again when its refresh key changes", async () => {
    const listStopCancelHolds = vi.fn().mockResolvedValue([]);
    const client = makeClient({ listStopCancelHolds, settleStopCancel: vi.fn() });
    const { rerender } = render(<StopCancelHoldsList client={client} refreshKey="" />);
    await waitFor(() => expect(listStopCancelHolds).toHaveBeenCalledTimes(1));
    listStopCancelHolds.mockResolvedValue([liveHold()]);
    rerender(<StopCancelHoldsList client={client} refreshKey="a1:100" />);
    await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
    expect(listStopCancelHolds).toHaveBeenCalledTimes(2);
  });
});

describe("Check the stop settles a hold from the venue's answer only", () => {
  it("sends only the settle for that run, shows the answer and reads the list again", async () => {
    const listStopCancelHolds = vi
      .fn()
      .mockResolvedValueOnce([liveHold()])
      .mockResolvedValueOnce([]);
    const settleStopCancel = vi.fn().mockResolvedValue(answer());
    const onChecked = vi.fn();
    const client = makeClient({ listStopCancelHolds, settleStopCancel });
    render(<StopCancelHoldsList client={client} onChecked={onChecked} />);
    const row = await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
    fireEvent.click(within(row).getByRole("button", { name: "Check the stop" }));

    const feedback = await screen.findByTestId("ops-stop-cancel-feedback");
    expect(feedback.getAttribute("role")).toBe("status");
    expect(feedback.textContent).toBe(`Kraken · SUI/USD: ${SETTLED_MESSAGE}`);
    await waitFor(() =>
      expect(screen.queryByTestId("ops-stop-cancel-hold-kraken-SUIUSD")).toBeNull(),
    );
    expect(screen.getByTestId("ops-stop-cancel-empty").textContent).toBe(
      "No run is held by a stop cancel.",
    );
    expect(settleStopCancel).toHaveBeenCalledOnce();
    expect(settleStopCancel).toHaveBeenCalledWith("kraken", "SUIUSD");
    expect(listStopCancelHolds).toHaveBeenCalledTimes(2);
    expect(onChecked).toHaveBeenCalledOnce();
    expect(onChecked).toHaveBeenCalledWith(answer());
    expectNothingElseSent(client);
  });

  it("keeps the run listed and says the hold stays when the venue does not answer", async () => {
    const listStopCancelHolds = vi.fn().mockResolvedValue([liveHold()]);
    const settleStopCancel = vi.fn().mockResolvedValue(
      answer({
        code: "stop_record_unavailable",
        ok: false,
        effect: "unchanged",
        message: UNAVAILABLE_MESSAGE,
      }),
    );
    const client = makeClient({ listStopCancelHolds, settleStopCancel });
    render(<StopCancelHoldsList client={client} />);
    const row = await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
    fireEvent.click(within(row).getByRole("button", { name: "Check the stop" }));

    const feedback = await screen.findByTestId("ops-stop-cancel-feedback");
    expect(feedback.getAttribute("role")).toBe("alert");
    expect(feedback.textContent).toBe(`Kraken · SUI/USD: ${UNAVAILABLE_MESSAGE}`);
    await waitFor(() => expect(listStopCancelHolds).toHaveBeenCalledTimes(2));
    const again = screen.getByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
    await waitFor(() =>
      expect(
        (within(again).getByRole("button", { name: "Check the stop" }) as HTMLButtonElement)
          .disabled,
      ).toBe(false),
    );
    expect(settleStopCancel).toHaveBeenCalledOnce();
    expectNothingElseSent(client);
  });

  it("says a check whose answer did not arrive sent no order, keeps the run, and reports that no answer came", async () => {
    const listStopCancelHolds = vi.fn().mockResolvedValue([liveHold()]);
    const settleStopCancel = vi
      .fn()
      .mockRejectedValue(new Error("operations.settle_stop_cancel failed: 403"));
    const onChecked = vi.fn();
    const client = makeClient({ listStopCancelHolds, settleStopCancel });
    render(<StopCancelHoldsList client={client} onChecked={onChecked} />);
    const row = await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
    fireEvent.click(within(row).getByRole("button", { name: "Check the stop" }));

    const feedback = await screen.findByTestId("ops-stop-cancel-feedback");
    expect(feedback.getAttribute("role")).toBe("alert");
    expect(feedback.textContent).toContain("Could not check the stop.");
    expect(feedback.textContent).toContain("never sends an order");
    expect(screen.getByTestId("ops-stop-cancel-hold-kraken-SUIUSD")).toBeTruthy();
    // The check may still have recorded something: no answer is not "nothing changed".
    expect(onChecked).toHaveBeenCalledOnce();
    expect(onChecked).toHaveBeenCalledWith(null);
    expectNothingElseSent(client);
  });

  it("checks one stop at a time", async () => {
    let finish: (value: SettleStopCancelResult) => void = () => undefined;
    const settleStopCancel = vi.fn().mockImplementation(
      () =>
        new Promise<SettleStopCancelResult>((resolve) => {
          finish = resolve;
        }),
    );
    render(
      <StopCancelHoldsList
        client={makeClient({
          listStopCancelHolds: vi.fn().mockResolvedValue([liveHold(), paperHold()]),
          settleStopCancel,
        })}
      />,
    );
    const live = await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD-check");
    const paper = screen.getByTestId("ops-stop-cancel-hold-coinbase-BTC-USD-check");
    fireEvent.click(live);
    await waitFor(() => expect((live as HTMLButtonElement).disabled).toBe(true));
    expect(live.textContent).toBe("Checking…");
    expect((paper as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(paper);
    expect(settleStopCancel).toHaveBeenCalledOnce();
    finish(answer({ code: "stop_still_resting", ok: false, effect: "unchanged", message: "x" }));
    await waitFor(() =>
      expect(
        (screen.getByTestId("ops-stop-cancel-hold-coinbase-BTC-USD-check") as HTMLButtonElement)
          .disabled,
      ).toBe(false),
    );
  });
});

function view(alerts: AlertRow[] = []): OperationsViewModel {
  return {
    schema_version: "1",
    live: {
      schema_version: "1",
      live_enabled: false,
      authorized: [],
      kill_switch: { engaged: false, reason: null, engaged_at: null },
      promotion_available: false,
      promotion_code: "live_promotion_owner_deferred",
    },
    deployments: [],
    alerts,
  };
}

const HELD_ALERT: AlertRow = {
  id: "stop-cancel-held-kraken-SUIUSD",
  kind: "stop_cancel_held",
  severity: "critical",
  code: "stop_cancel_unreconciled",
  venue: "kraken",
  pair: "SUIUSD",
  count: 1,
  first_ts: 1_765_000_000,
  last_ts: 1_765_000_100,
  acknowledged: false,
};

describe("Operations opens Unresolved orders while a stop cancel holds a run", () => {
  it("keeps the section open and lists the run while its alert is raised", async () => {
    const client = makeClient({
      getOperations: vi.fn().mockResolvedValue(view([HELD_ALERT])),
      listStopCancelHolds: vi.fn().mockResolvedValue([liveHold()]),
      settleStopCancel: vi.fn(),
      listUnresolvedOrders: vi.fn().mockResolvedValue([]),
    });
    render(<OperationsView client={client} />);
    const row = await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
    const panel = screen.getByTestId("ops-unresolved-orders-panel");
    expect(panel.getAttribute("data-open")).toBe("1");
    expect(panel.contains(row)).toBe(true);
    expect(
      within(row).getByTestId("ops-stop-cancel-hold-kraken-SUIUSD-sentence").textContent,
    ).toBe(LIVE_SENTENCE);
  });

  it("leaves the section closed when no stop cancel holds a run", async () => {
    const client = makeClient({
      getOperations: vi.fn().mockResolvedValue(view()),
      listStopCancelHolds: vi.fn().mockResolvedValue([]),
      settleStopCancel: vi.fn(),
      listUnresolvedOrders: vi.fn().mockResolvedValue([]),
    });
    render(<OperationsView client={client} />);
    await screen.findByTestId("ops-alerts");
    await waitFor(() => expect(client.listStopCancelHolds).toHaveBeenCalled());
    expect(screen.getByTestId("ops-unresolved-orders-panel").getAttribute("data-open")).toBe("0");
    expect(screen.queryByTestId("ops-stop-cancel-holds")).toBeNull();
  });

  it("reads the view and Unresolved orders again after a check that changed the hold", async () => {
    const getOperations = vi
      .fn()
      .mockResolvedValueOnce(view([HELD_ALERT]))
      .mockResolvedValue(view());
    const listUnresolvedOrders = vi.fn().mockResolvedValue([]);
    const client = makeClient({
      getOperations,
      listStopCancelHolds: vi.fn().mockResolvedValueOnce([liveHold()]).mockResolvedValue([]),
      settleStopCancel: vi.fn().mockResolvedValue(
        answer({ code: "stop_sale_held", effect: "changed", message: "held" }),
      ),
      listUnresolvedOrders,
    });
    render(<OperationsView client={client} />);
    const row = await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
    await waitFor(() => expect(listUnresolvedOrders).toHaveBeenCalledTimes(1));
    const reads = getOperations.mock.calls.length;
    fireEvent.click(within(row).getByRole("button", { name: "Check the stop" }));
    await waitFor(() => expect(listUnresolvedOrders).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(getOperations.mock.calls.length).toBeGreaterThan(reads));
    await waitFor(() =>
      expect(screen.getByTestId("ops-unresolved-orders-panel").getAttribute("data-open")).toBe(
        "1",
      ),
    );
    expectNothingElseSent(client);
  });

  it.each([
    ["stopped part way", answer({ code: "check_failed", ok: false, effect: "unknown", message: "x" })],
    [
      "could not finish recording what it read",
      answer({ code: "settle_incomplete", ok: false, effect: "changed", message: "x" }),
    ],
  ])(
    "reads Unresolved orders again after a check that %s, as it may have held a sale",
    async (_case, result) => {
      const listUnresolvedOrders = vi.fn().mockResolvedValue([]);
      const client = makeClient({
        getOperations: vi.fn().mockResolvedValue(view([HELD_ALERT])),
        listStopCancelHolds: vi.fn().mockResolvedValue([liveHold()]),
        settleStopCancel: vi.fn().mockResolvedValue(result),
        listUnresolvedOrders,
      });
      render(<OperationsView client={client} />);
      const row = await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
      await waitFor(() => expect(listUnresolvedOrders).toHaveBeenCalledTimes(1));
      fireEvent.click(within(row).getByRole("button", { name: "Check the stop" }));
      const feedback = await screen.findByTestId("ops-stop-cancel-feedback");
      expect(feedback.getAttribute("role")).toBe("alert");
      await waitFor(() => expect(listUnresolvedOrders).toHaveBeenCalledTimes(2));
      expect(screen.getByTestId("ops-stop-cancel-hold-kraken-SUIUSD")).toBeTruthy();
      expectNothingElseSent(client);
    },
  );

  // A check whose reply was lost may have held a sale; the retry then finds no record.
  it.each([
    [
      "whose answer did not arrive",
      () => vi.fn().mockRejectedValue(new TypeError("Failed to fetch")),
    ],
    [
      "that finds no stop cancel holds the run any more",
      () =>
        vi.fn().mockResolvedValue(
          answer({
            code: "nothing_held",
            ok: true,
            effect: "unchanged",
            message: "No stop cancel holds this run. Nothing changed.",
          }),
        ),
    ],
  ])(
    "reads Unresolved orders again after a check %s, as a sale may have been held meanwhile",
    async (_case, settle) => {
      const listUnresolvedOrders = vi.fn().mockResolvedValue([]);
      const getOperations = vi.fn().mockResolvedValue(view([HELD_ALERT]));
      const client = makeClient({
        getOperations,
        listStopCancelHolds: vi.fn().mockResolvedValue([liveHold()]),
        settleStopCancel: settle(),
        listUnresolvedOrders,
      });
      render(<OperationsView client={client} />);
      const row = await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
      await waitFor(() => expect(listUnresolvedOrders).toHaveBeenCalledTimes(1));
      const reads = getOperations.mock.calls.length;
      fireEvent.click(within(row).getByRole("button", { name: "Check the stop" }));
      await screen.findByTestId("ops-stop-cancel-feedback");
      await waitFor(() => expect(listUnresolvedOrders).toHaveBeenCalledTimes(2));
      await waitFor(() => expect(getOperations.mock.calls.length).toBeGreaterThan(reads));
      expectNothingElseSent(client);
    },
  );

  it.each([
    ["was refused", answer({ code: "tick_running", ok: false, effect: "refused", message: "x" })],
    [
      "left the hold as it was",
      answer({ code: "stop_record_unavailable", ok: false, effect: "unchanged", message: "x" }),
    ],
  ])(
    "leaves Unresolved orders as they are after a check that %s",
    async (_case, result) => {
      const listUnresolvedOrders = vi.fn().mockResolvedValue([]);
      const listStopCancelHolds = vi.fn().mockResolvedValue([liveHold()]);
      const getOperations = vi.fn().mockResolvedValue(view([HELD_ALERT]));
      const client = makeClient({
        getOperations,
        listStopCancelHolds,
        settleStopCancel: vi.fn().mockResolvedValue(result),
        listUnresolvedOrders,
      });
      render(<OperationsView client={client} />);
      const row = await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
      await waitFor(() => expect(listUnresolvedOrders).toHaveBeenCalledTimes(1));
      const reads = getOperations.mock.calls.length;
      const holdReads = listStopCancelHolds.mock.calls.length;
      fireEvent.click(within(row).getByRole("button", { name: "Check the stop" }));
      await screen.findByTestId("ops-stop-cancel-feedback");
      await waitFor(() => expect(listStopCancelHolds.mock.calls.length).toBeGreaterThan(holdReads));
      await waitFor(() => expect(getOperations.mock.calls.length).toBeGreaterThan(reads));
      expect(listUnresolvedOrders).toHaveBeenCalledTimes(1);
    },
  );
});

// A sale a check holds is what the stop's record showed beyond what the journal recorded,
// whether or not the exchange lists its fill yet: Unresolved orders says what the answer says.
// Only a tick that reads a new bar records a listed fill, so the person waits for the
// strategy's next bar and two ticks, which they can see, before confirming.
const STOP_HOLD_HELP_TEXT =
  "Krellbot cancelled this strategy's stop to exit or close, or started to. The stop's own order record at the exchange showed it had already sold the quantity below, beyond what Krellbot had recorded from exchange fills, so Krellbot holds it here. If the exchange lists that sale's fill, the next tick that reads a new bar for this strategy records it, and this hold leaves the list by itself on the tick after that. A tick that reads no new bar for this strategy does not record it, so for a strategy on daily bars this can take more than a day. Confirm the sale here only if it is still listed after this strategy's next bar has closed and two ticks have run since. Until this hold is settled, new buys on this exchange wait, and so do this strategy's exits, Close, stop repair and stop raises. Nothing is sent to the exchange.";

describe("Unresolved orders words a held stop sale as the check's answer does", () => {
  it("never says no fill lists the sale, and says to confirm only after the strategy's next bar and two ticks", async () => {
    const hold = "9d2e7c1a0b3f5e8d42";
    const row: UnresolvedOrderRow = {
      client_order_id: hold,
      age_seconds: 120,
      last_lookup_result: "none",
      held_stop: { stop_order_id: "kb-entry-CANARY", order_ids: [...ORDER_IDS], qty: "0.4" },
    };
    const client = makeClient({ listUnresolvedOrders: vi.fn().mockResolvedValue([row]) });
    render(<UnresolvedOrdersList client={client} />);
    fireEvent.click(await screen.findByTestId(`ops-unresolved-resolve-${hold}`));
    const form = await screen.findByTestId("ops-unresolved-resolve-form");
    expect(within(form).getByText(STOP_HOLD_HELP_TEXT)).toBeTruthy();
    expect(form.textContent).not.toContain("no exchange fill lists");
    expect(client.resolveOrder).not.toHaveBeenCalled();
  });
});

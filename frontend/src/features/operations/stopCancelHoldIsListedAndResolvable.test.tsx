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
import {
  createHttpClient,
  type AlertRow,
  type OperationsClient,
  type OperationsViewModel,
  type SettleStopCancelResult,
  type StopCancelHoldRow,
} from "./client";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const ORDER_IDS = ["OSTOP1-CANARY-111111", "OSTOP2-CANARY-222222"];

const LIVE_SENTENCE =
  "Krellbot asked the exchange to cancel the stop of the live run on Kraken · SUI/USD and has not seen the cancel confirmed, so the run's new buys and stop raises are held, and its exits, Close and stop repair are held too while the exchange does not show what the stop did.";
const PAPER_SENTENCE =
  "Krellbot asked the paper venue to cancel the stop of the paper run on Coinbase · BTC/USD and has not seen the cancel confirmed, so the run's new buys and stop raises are held, and its exits, Close and stop repair are held too while the paper venue does not show what the stop did.";

const SETTLED_MESSAGE =
  "The exchange showed what the stop did, so this stop cancel no longer holds the run. Nothing was sent to the exchange.";
const UNAVAILABLE_MESSAGE =
  "The exchange did not show what the stop did, so the hold stays: the run's exits, Close, stop repair, stop raises and new buys wait. Try again later. Nothing was sent to the exchange.";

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

  it("lists a hold whose record cannot be read, with no stop IDs to show", async () => {
    render(
      <StopCancelHoldsList
        client={makeClient({
          listStopCancelHolds: vi.fn().mockResolvedValue([liveHold({ order_ids: [] })]),
          settleStopCancel: vi.fn(),
        })}
      />,
    );
    const row = await screen.findByTestId("ops-stop-cancel-hold-kraken-SUIUSD");
    expect(within(row).getByTestId("ops-stop-cancel-hold-kraken-SUIUSD-sentence").textContent).toBe(
      LIVE_SENTENCE,
    );
    expect(within(row).queryByTestId("ops-stop-cancel-hold-kraken-SUIUSD-order-ids")).toBeNull();
    expect(within(row).getByRole("button", { name: "Check the stop" })).toBeTruthy();
  });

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

  it("says a check that could not reach Krellbot changed nothing it sent, and keeps the run", async () => {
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
    expect(onChecked).not.toHaveBeenCalled();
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
});

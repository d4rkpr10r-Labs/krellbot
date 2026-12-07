import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { UnresolvedOrdersList } from "./UnresolvedOrdersList";
import {
  createHttpClient,
  type OperationsClient,
  type ResolveOrderResult,
  type UnresolvedOrderRow,
} from "./client";

// A cancelled stop's own exchange order record showed it sold a quantity that
// no listed fill explains yet. The record is the evidence, so Resolve shows the
// stop, its exchange orders, that quantity and that the stop is cancelled, and
// offers only to confirm that quantity: never "did not execute", never less.

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const HOLD = "9d2e7c1a0b3f5e8d42";
const STOP_ID = "kb-entry-CANARY";
const ORDER_IDS = ["OSTOPA-CANARY-111111", "OSTOPB-CANARY-222222"];
const SOLD = "0.4";

function stopHoldRow(over: Partial<UnresolvedOrderRow> = {}): UnresolvedOrderRow {
  return {
    client_order_id: HOLD,
    age_seconds: 120,
    last_lookup_result: "none",
    held_stop: { stop_order_id: STOP_ID, order_ids: [...ORDER_IDS], qty: SOLD },
    ...over,
  };
}

function resolved(over: Partial<ResolveOrderResult> = {}): ResolveOrderResult {
  return {
    schema_version: "1",
    code: "order_resolved",
    ok: true,
    effect: "changed",
    message: "Order resolved. Nothing was sent to the exchange.",
    client_order_id: HOLD,
    outcome: "filled",
    filled_qty: SOLD,
    evidence: "operator_asserted",
    attributed: true,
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
    ...over,
  };
}

function expectNothingElseSent(client: OperationsClient): void {
  for (const name of [
    "promote",
    "pauseEntries",
    "resumeEntries",
    "engageKill",
    "releaseKill",
    "ackAlert",
    "armLive",
  ] as const) {
    expect(client[name]).not.toHaveBeenCalled();
  }
}

async function openStopHold(
  rows: UnresolvedOrderRow[] = [stopHoldRow()],
  answer: ResolveOrderResult = resolved(),
) {
  const listUnresolvedOrders = vi.fn().mockResolvedValueOnce(rows).mockResolvedValue([]);
  const resolveOrder = vi.fn().mockResolvedValue(answer);
  const client = makeClient({ listUnresolvedOrders, resolveOrder });
  render(<UnresolvedOrdersList client={client} />);
  fireEvent.click(await screen.findByTestId(`ops-unresolved-resolve-${HOLD}`));
  const form = await screen.findByTestId("ops-unresolved-resolve-form");
  return { client, form, resolveOrder };
}

function confirmHold(form: HTMLElement, value: string = HOLD): void {
  fireEvent.change(within(form).getByTestId("ops-unresolved-confirm"), {
    target: { value },
  });
}

function submit(form: HTMLElement): HTMLButtonElement {
  return within(form).getByTestId("ops-unresolved-submit") as HTMLButtonElement;
}

describe("a held stop execution in Resolve", () => {
  it("names the stop, its exchange orders, what its record showed sold and that it is cancelled", async () => {
    const { form } = await openStopHold();
    expect(screen.getByTestId("ops-unresolved-stop-hold-tag").textContent).toBe(
      "Held stop execution",
    );
    expect(screen.queryByTestId("ops-unresolved-held-tag")).toBeNull();
    expect(within(form).getByTestId("ops-unresolved-stop-hold-stop-id").textContent).toBe(STOP_ID);
    expect(within(form).getByTestId("ops-unresolved-stop-hold-order-ids").textContent).toBe(
      ORDER_IDS.join(", "),
    );
    expect(within(form).getByTestId("ops-unresolved-stop-hold-qty").textContent).toBe(SOLD);
    expect(within(form).getByTestId("ops-unresolved-stop-hold-protection").textContent).toBe(
      "Cancelled. Krellbot places no replacement stop while this is held.",
    );
    const text = form.textContent ?? "";
    expect(text).toContain("cancelled this strategy's stop");
    expect(text).toContain("exits, Close, stop repair and stop raises");
    expect(text).toContain("Nothing is sent to the exchange.");
  });

  it("offers only to confirm what the record showed: no 'did not execute', no quantity to type", async () => {
    const { form } = await openStopHold();
    expect(within(form).queryAllByRole("radio")).toEqual([]);
    expect(within(form).queryByTestId("ops-unresolved-executed-qty")).toBeNull();
    expect(within(form).queryByTestId("ops-unresolved-unaccounted-qty")).toBeNull();
    expect(within(form).queryByTestId("ops-unresolved-accept-evidence")).toBeNull();
    const text = form.textContent ?? "";
    expect(text).not.toContain("It did not execute");
    expect(text).not.toContain("Already accounted for");
    expect(submit(form).textContent).toBe(`Confirm stop sold ${SOLD}`);
  });

  it("never offers the venue record, even when a lookup is recorded", async () => {
    for (const lookup of ["filled", "absent", "open"]) {
      const { form } = await openStopHold([stopHoldRow({ last_lookup_result: lookup })]);
      expect(within(form).queryByTestId("ops-unresolved-accept-evidence")).toBeNull();
      expect(within(form).getByTestId("ops-unresolved-stop-hold")).toBeTruthy();
      cleanup();
    }
  });

  it("sends the record's quantity as executed once the hold ID is typed back", async () => {
    const { client, form, resolveOrder } = await openStopHold();
    expect(submit(form).disabled).toBe(true);
    confirmHold(form, HOLD.slice(1));
    expect(submit(form).disabled).toBe(true);
    confirmHold(form);
    fireEvent.click(submit(form));
    await waitFor(() => expect(resolveOrder).toHaveBeenCalledOnce());
    expect(resolveOrder).toHaveBeenCalledWith({
      client_order_id: HOLD,
      outcome: "executed",
      executed_qty: SOLD,
      confirmation: HOLD,
    });
    expectNothingElseSent(client);
  });

  it("shows the server's refusal and keeps the form open", async () => {
    const message =
      "The exchange's record of this stop shows it executed the held quantity. Resolve it as executed with that quantity: less would count units the stop already sold as still owned. Nothing changed.";
    const { form } = await openStopHold(
      [stopHoldRow()],
      resolved({ ok: false, code: "executed_below_stop_record", effect: "unchanged", message }),
    );
    confirmHold(form);
    fireEvent.click(submit(form));
    expect((await screen.findByTestId("ops-unresolved-resolve-error")).textContent).toBe(message);
    expect(screen.getByTestId("ops-unresolved-stop-hold")).toBeTruthy();
  });

  it("keeps the order form for every other unresolved order", async () => {
    const other = "coid-stuck-OTHER";
    const listUnresolvedOrders = vi.fn().mockResolvedValue([
      stopHoldRow(),
      { client_order_id: other, age_seconds: 30, last_lookup_result: "none" },
    ]);
    const client = makeClient({ listUnresolvedOrders, resolveOrder: vi.fn() });
    render(<UnresolvedOrdersList client={client} />);
    const row = await screen.findByTestId(`ops-unresolved-row-${other}`);
    expect(within(row).queryByTestId("ops-unresolved-stop-hold-tag")).toBeNull();
    fireEvent.click(screen.getByTestId(`ops-unresolved-resolve-${other}`));
    const form = await screen.findByTestId("ops-unresolved-resolve-form");
    expect(within(form).getByText("What happened at the exchange?")).toBeTruthy();
    expect(within(form).queryByTestId("ops-unresolved-stop-hold")).toBeNull();
  });
});

describe("listUnresolvedOrders and a held stop execution", () => {
  function jsonResponse(body: unknown): Response {
    return { ok: true, status: 200, json: async () => body } as Response;
  }

  it("keeps the held stop of the hold that has one, and adds none to other rows", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse({
          schema_version: "1",
          orders: [
            {
              client_order_id: HOLD,
              age_seconds: 5,
              last_lookup_result: "none",
              held_stop: { stop_order_id: STOP_ID, order_ids: ORDER_IDS, qty: SOLD },
            },
            { client_order_id: "coid-plain", age_seconds: 9, last_lookup_result: "absent" },
          ],
        }),
      ),
    );
    const rows = await createHttpClient().listUnresolvedOrders!();
    expect(rows[0]?.held_stop).toEqual({ stop_order_id: STOP_ID, order_ids: ORDER_IDS, qty: SOLD });
    expect(rows[1] !== undefined && "held_stop" in rows[1]).toBe(false);
  });

  it("keeps the row but drops a held stop it cannot read", async () => {
    const broken = [
      null,
      "held",
      [],
      { stop_order_id: "", order_ids: ORDER_IDS, qty: SOLD },
      { stop_order_id: 7, order_ids: ORDER_IDS, qty: SOLD },
      { stop_order_id: STOP_ID, order_ids: [], qty: SOLD },
      { stop_order_id: STOP_ID, order_ids: "OSTOPA-CANARY-111111", qty: SOLD },
      { stop_order_id: STOP_ID, order_ids: ["OSTOPA-CANARY-111111", ""], qty: SOLD },
      { stop_order_id: STOP_ID, order_ids: [7], qty: SOLD },
      { stop_order_id: STOP_ID, order_ids: ORDER_IDS, qty: 0.4 },
      { stop_order_id: STOP_ID, order_ids: ORDER_IDS, qty: "0" },
      { stop_order_id: STOP_ID, order_ids: ORDER_IDS, qty: "-0.4" },
      { stop_order_id: STOP_ID, order_ids: ORDER_IDS, qty: "4E-1" },
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse({
          schema_version: "1",
          orders: broken.map((held_stop, i) => ({
            client_order_id: `hold-${i}`,
            age_seconds: 1,
            last_lookup_result: "none",
            held_stop,
          })),
        }),
      ),
    );
    const rows = await createHttpClient().listUnresolvedOrders!();
    expect(rows.map((row) => row.client_order_id)).toEqual(broken.map((_, i) => `hold-${i}`));
    expect(rows.every((row) => !("held_stop" in row))).toBe(true);
  });
});

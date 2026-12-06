import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { UnresolvedOrdersList } from "./UnresolvedOrdersList";
import {
  createHttpClient,
  type OperationsClient,
  type ResolveOrderResult,
  type UnresolvedOrderRow,
} from "./client";

// A fill held back because it names a stop the operator resolved without fill
// IDs. The earlier answer may already count some or all of it, so Resolve asks
// what part is new, shows which fill it is, and gives no order guidance.

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const HOLD = "3f1c0a9b7e2d4c6a51";
const FILL_ID = "TRADE-7QX2-CANARY";
const STOP_ID = "kb-stop-CANARY";
const FILL_QTY = "0.4";

function heldRow(over: Partial<UnresolvedOrderRow> = {}): UnresolvedOrderRow {
  return {
    client_order_id: HOLD,
    age_seconds: 120,
    last_lookup_result: "none",
    held_fill: { fill_id: FILL_ID, stop_order_id: STOP_ID, qty: FILL_QTY },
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
    outcome: "absent",
    filled_qty: "0",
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

async function openHeld(rows: UnresolvedOrderRow[] = [heldRow()]) {
  const listUnresolvedOrders = vi.fn().mockResolvedValueOnce(rows).mockResolvedValue([]);
  const resolveOrder = vi.fn().mockResolvedValue(resolved());
  const client = makeClient({ listUnresolvedOrders, resolveOrder });
  render(<UnresolvedOrdersList client={client} />);
  fireEvent.click(await screen.findByTestId(`ops-unresolved-resolve-${HOLD}`));
  const form = await screen.findByTestId("ops-unresolved-resolve-form");
  return { client, form, resolveOrder };
}

function choose(form: HTMLElement, label: RegExp): void {
  fireEvent.click(within(form).getByRole("radio", { name: label }));
}

function typeUnaccounted(form: HTMLElement, value: string): void {
  fireEvent.change(within(form).getByTestId("ops-unresolved-unaccounted-qty"), {
    target: { value },
  });
}

function confirmHold(form: HTMLElement): void {
  fireEvent.change(within(form).getByTestId("ops-unresolved-confirm"), {
    target: { value: HOLD },
  });
}

function submit(form: HTMLElement): HTMLButtonElement {
  return within(form).getByTestId("ops-unresolved-submit") as HTMLButtonElement;
}

describe("a held stop fill in Resolve", () => {
  it("names the fill, its stop order and its quantity, and marks the row", async () => {
    const { form } = await openHeld();
    expect(screen.getByTestId("ops-unresolved-held-tag").textContent).toBe("Held stop fill");
    expect(within(form).getByTestId("ops-unresolved-held-fill-id").textContent).toBe(FILL_ID);
    expect(within(form).getByTestId("ops-unresolved-held-stop-id").textContent).toBe(STOP_ID);
    expect(within(form).getByTestId("ops-unresolved-held-qty").textContent).toBe(FILL_QTY);
    expect(within(form).getByText("Did your earlier answer count this fill?")).toBeTruthy();
    expect(within(form).getByRole("radio", { name: /^Already accounted for$/ })).toBeTruthy();
    expect(within(form).getByRole("radio", { name: /^Unaccounted quantity$/ })).toBeTruthy();
    expect(within(form).getByText(/Nothing is sent to the exchange\./)).toBeTruthy();
  });

  it("asks nothing about whether an order executed and gives no order guidance", async () => {
    const { form } = await openHeld();
    const text = form.textContent ?? "";
    expect(text).not.toContain("What happened at the exchange?");
    expect(text).not.toContain("It did not execute");
    expect(text).not.toContain("It executed");
    expect(text).not.toContain("Executed quantity");
    expect(text).not.toMatch(/cancel/i);
    expect(text).not.toContain("may still be working");
    expect(within(form).queryByTestId("ops-unresolved-executed-qty")).toBeNull();
  });

  it("never offers the venue record, even when a lookup is recorded", async () => {
    for (const lookup of ["filled", "absent", "open"]) {
      const { form } = await openHeld([heldRow({ last_lookup_result: lookup })]);
      expect(within(form).queryByTestId("ops-unresolved-accept-evidence")).toBeNull();
      expect(within(form).getByTestId("ops-unresolved-held-fill")).toBeTruthy();
      cleanup();
    }
  });

  it("sends 'Already accounted for' as nothing more executed, with the hold ID typed back", async () => {
    const { client, form, resolveOrder } = await openHeld();
    choose(form, /^Already accounted for$/);
    expect(submit(form).disabled).toBe(true);
    confirmHold(form);
    expect(submit(form).textContent).toBe("Resolve held fill");
    fireEvent.click(submit(form));
    await waitFor(() => expect(resolveOrder).toHaveBeenCalledOnce());
    expect(resolveOrder).toHaveBeenCalledWith({
      client_order_id: HOLD,
      outcome: "not_executed",
      confirmation: HOLD,
    });
    expectNothingElseSent(client);
  });

  it("sends only the unaccounted part of the fill", async () => {
    const { client, form, resolveOrder } = await openHeld();
    choose(form, /^Unaccounted quantity$/);
    typeUnaccounted(form, " 0.15 ");
    confirmHold(form);
    fireEvent.click(submit(form));
    await waitFor(() => expect(resolveOrder).toHaveBeenCalledOnce());
    expect(resolveOrder).toHaveBeenCalledWith({
      client_order_id: HOLD,
      outcome: "executed",
      executed_qty: "0.15",
      confirmation: HOLD,
    });
    expectNothingElseSent(client);
  });

  it("refuses more than the whole fill before anything is sent", async () => {
    const { form, resolveOrder } = await openHeld();
    choose(form, /^Unaccounted quantity$/);
    confirmHold(form);
    for (const value of ["0.400001", "0.41", "1", "10.4"]) {
      typeUnaccounted(form, value);
      expect(within(form).getByTestId("ops-unresolved-unaccounted-problem").textContent).toBe(
        "Enter at most 0.4, the whole fill.",
      );
      expect(submit(form).disabled).toBe(true);
    }
    for (const value of ["0.4", "0.40", "00.4", ".4", "0.0001"]) {
      typeUnaccounted(form, value);
      expect(within(form).queryByTestId("ops-unresolved-unaccounted-problem")).toBeNull();
      expect(submit(form).disabled).toBe(false);
    }
    expect(resolveOrder).not.toHaveBeenCalled();
  });

  it("sends a zero or a malformed quantity nowhere", async () => {
    const { form, resolveOrder } = await openHeld();
    choose(form, /^Unaccounted quantity$/);
    confirmHold(form);
    expect(submit(form).disabled).toBe(true);
    for (const value of ["0", "0.000", "."]) {
      typeUnaccounted(form, value);
      expect(submit(form).disabled).toBe(true);
    }
    typeUnaccounted(form, "0");
    expect(within(form).getByTestId("ops-unresolved-unaccounted-problem").textContent).toMatch(
      /^Enter more than 0, or choose Already accounted for/,
    );
    for (const value of ["-0.1", "1e-2", "0,2", "abc"]) {
      typeUnaccounted(form, value);
      expect(within(form).getByTestId("ops-unresolved-unaccounted-problem").textContent).toBe(
        "Enter a plain number, such as 0.25.",
      );
      expect(submit(form).disabled).toBe(true);
    }
    expect(resolveOrder).not.toHaveBeenCalled();
  });

  it("keeps the order form for every other unresolved order", async () => {
    const other = "coid-stuck-OTHER";
    const listUnresolvedOrders = vi.fn().mockResolvedValue([
      heldRow(),
      { client_order_id: other, age_seconds: 30, last_lookup_result: "none" },
    ]);
    const client = makeClient({ listUnresolvedOrders, resolveOrder: vi.fn() });
    render(<UnresolvedOrdersList client={client} />);
    const row = await screen.findByTestId(`ops-unresolved-row-${other}`);
    expect(within(row).queryByTestId("ops-unresolved-held-tag")).toBeNull();
    fireEvent.click(screen.getByTestId(`ops-unresolved-resolve-${other}`));
    const form = await screen.findByTestId("ops-unresolved-resolve-form");
    expect(within(form).getByText("What happened at the exchange?")).toBeTruthy();
    expect(within(form).queryByTestId("ops-unresolved-held-fill")).toBeNull();
  });
});

describe("listUnresolvedOrders and a held stop fill", () => {
  function jsonResponse(body: unknown): Response {
    return { ok: true, status: 200, json: async () => body } as Response;
  }

  it("keeps the held fill of the hold that has one, and adds none to other rows", async () => {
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
              held_fill: { fill_id: FILL_ID, stop_order_id: STOP_ID, qty: FILL_QTY },
            },
            { client_order_id: "coid-plain", age_seconds: 9, last_lookup_result: "absent" },
          ],
        }),
      ),
    );
    const rows = await createHttpClient().listUnresolvedOrders!();
    expect(rows[0]?.held_fill).toEqual({
      fill_id: FILL_ID,
      stop_order_id: STOP_ID,
      qty: FILL_QTY,
    });
    expect(rows[1] !== undefined && "held_fill" in rows[1]).toBe(false);
  });

  it("keeps the row but drops a held fill it cannot read", async () => {
    const broken = [
      null,
      "held",
      [],
      { fill_id: "", stop_order_id: STOP_ID, qty: FILL_QTY },
      { fill_id: FILL_ID, stop_order_id: 7, qty: FILL_QTY },
      { fill_id: FILL_ID, stop_order_id: STOP_ID, qty: 0.4 },
      { fill_id: FILL_ID, stop_order_id: STOP_ID, qty: "0" },
      { fill_id: FILL_ID, stop_order_id: STOP_ID, qty: "-0.4" },
      { fill_id: FILL_ID, stop_order_id: STOP_ID, qty: "4E-1" },
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse({
          schema_version: "1",
          orders: broken.map((held_fill, i) => ({
            client_order_id: `hold-${i}`,
            age_seconds: 1,
            last_lookup_result: "none",
            held_fill,
          })),
        }),
      ),
    );
    const rows = await createHttpClient().listUnresolvedOrders!();
    expect(rows.map((row) => row.client_order_id)).toEqual(broken.map((_, i) => `hold-${i}`));
    expect(rows.every((row) => !("held_fill" in row))).toBe(true);
  });
});

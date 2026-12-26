/**
 * Guided Run's "What your bot did and why" panel (M41, Run and Home keep the
 * site's promise). Contract: KRELL-SIGNAL-20261010.
 *
 * The panel reads `GET /api/v1/paper/ledger` through the paper client and
 * nothing else, and writes nothing. It lists one run's market checks newest
 * first, one plain sentence each in the forward ledger's own words, with the
 * person's local time and the "Paper · simulated" label once. A reason shows
 * only where the record carries one; the exact record is one click away in a
 * closed Details. Before the first check it says so; a failed or slow read
 * says so with Try again; a check the engine reports that the ledger read
 * doesn't hold, or records it can't match to the run, are said to be unknown,
 * never shown as "no check yet".
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  FleetArmedDeployment,
  ForwardPaperLedger,
  ForwardPaperLedgerEvent,
  PaperStatus,
} from "../paper/client";
import type { PaperHealth } from "../paper/paperHealth";
import type { PolicyRead } from "../settings/userPolicyClient";
import { GuidedRun, type GuidedRunProps } from "./GuidedRun";
import { WhatYourBotDid } from "./WhatYourBotDid";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const MARKET = { venue: "kraken", pair: "SOLUSD" };
const PACK = "my-sol-breakout";
/** 2026-12-21 09:00 UTC. */
const ARMED_AT = Date.UTC(2026, 11, 21, 9, 0, 0) / 1000;
const HOUR = 3600;
const TIME = { timeZone: "UTC", now: Date.UTC(2026, 11, 21, 18, 0, 0) };

const TITLE = "What your bot did and why";
const EMPTY =
  "Your bot hasn't checked the market yet. Each check will show up here with what it did and why.";

function arm(over: Partial<ForwardPaperLedgerEvent> = {}): ForwardPaperLedgerEvent {
  return { ts: ARMED_AT, kind: "arm", venue: "kraken", pack: PACK, pair: "SOLUSD", detail: { mode: "paper" }, ...over };
}

function tick(ts: number, detail: Record<string, unknown>): ForwardPaperLedgerEvent {
  return { ts, kind: "tick", venue: "kraken", pack: PACK, pair: "SOLUSD", detail: { pair: "SOLUSD", mode: "paper", ...detail } };
}

function ledger(events: ForwardPaperLedgerEvent[]): ForwardPaperLedger {
  return {
    schema_version: "1",
    mode: "paper",
    order: "forward",
    presentation: "local_evidence",
    disclaimer: "Paper evidence — not live P&L",
    events,
  };
}

const FLAT = { reason: "flat", entry_qty: "0", exit_qty: "0", stop_qty: "0", owned_qty_after: "0" };
const BOUGHT = { reason: "entry", entry_qty: "0.5", exit_qty: "0", stop_qty: "0", owned_qty_after: "0.5" };
const REFUSED = { reason: "entry", entry_qty: "0", exit_qty: "0", stop_qty: "0", owned_qty_after: "0", intent_refused: "insufficient_cash" };

/** The ledger client, with write methods beside it that the panel must never call. */
function ledgerClient(...reads: Array<ForwardPaperLedger | Error | Promise<ForwardPaperLedger>>) {
  const listForwardLedger = vi.fn(async () => {
    const next = reads.length > 1 ? reads.shift()! : reads[0];
    if (next instanceof Error) throw next;
    return next;
  });
  return {
    listForwardLedger,
    arm: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
  };
}

function panel(): HTMLElement {
  return screen.getByTestId("run-guided-activity");
}

function rows(): HTMLElement[] {
  return within(panel()).queryAllByTestId("run-guided-activity-check");
}

/** Lets any further read the panel would send go out. */
async function settle(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
}

function expectReadOnly(client: ReturnType<typeof ledgerClient>): void {
  expect(client.arm).not.toHaveBeenCalled();
  expect(client.pauseEntries).not.toHaveBeenCalled();
  expect(client.resumeEntries).not.toHaveBeenCalled();
  expect(client.disarm).not.toHaveBeenCalled();
}

describe("the checks the panel lists", () => {
  it("lists the run's checks newest first, one sentence each with the local time, and labels them paper once", async () => {
    const client = ledgerClient(
      ledger([arm(), tick(ARMED_AT + HOUR, FLAT), tick(ARMED_AT + 2 * HOUR, BOUGHT), tick(ARMED_AT + 3 * HOUR, REFUSED)]),
    );
    render(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + 3 * HOUR} timeOptions={TIME} />);

    expect(within(panel()).getByRole("heading", { name: TITLE })).toBeTruthy();
    await waitFor(() => expect(rows()).toHaveLength(3));
    const [newest, middle, oldest] = rows();
    expect(within(newest).getByTestId("run-guided-activity-did").textContent).toBe("Buy refused: insufficient cash.");
    expect(within(middle).getByTestId("run-guided-activity-did").textContent).toBe("Bought 0.5 · holding 0.5.");
    expect(within(oldest).getByTestId("run-guided-activity-did").textContent).toBe("Checked: no signal.");

    const time = newest.querySelector("time");
    expect(time?.textContent).toBe("Dec 21, 12:00 PM");
    expect(time?.getAttribute("dateTime")).toBe("2026-12-21T12:00:00.000Z");
    expect(oldest.querySelector("time")?.textContent).toBe("Dec 21, 10:00 AM");

    const labels = within(panel()).getAllByText("Paper · simulated");
    expect(labels).toHaveLength(1);
    expect(client.listForwardLedger).toHaveBeenCalledTimes(1);
    expectReadOnly(client);
  });

  it("shows a reason only where the record carries one its words leave out", async () => {
    const client = ledgerClient(
      ledger([
        arm(),
        tick(ARMED_AT + HOUR, FLAT),
        tick(ARMED_AT + 2 * HOUR, BOUGHT),
        tick(ARMED_AT + 3 * HOUR, { reason: "entry", entry_qty: "0", entry_skipped: "insufficient_cash" }),
        tick(ARMED_AT + 4 * HOUR, { entry_qty: "0", exit_qty: "0", stop_qty: "0" }),
      ]),
    );
    render(<WhatYourBotDid client={client} market={MARKET} packId={PACK} timeOptions={TIME} />);

    await waitFor(() => expect(rows()).toHaveLength(4));
    const why = (row: HTMLElement) => within(row).queryByTestId("run-guided-activity-why")?.textContent ?? null;
    const [noReason, skipped, bought, flat] = rows();
    expect(within(noReason).getByTestId("run-guided-activity-did").textContent).toBe("Checked.");
    expect(why(noReason)).toBeNull();
    expect(within(skipped).getByTestId("run-guided-activity-did").textContent).toBe("Checked: buy signal.");
    expect(why(skipped)).toBe("Why no buy: insufficient cash.");
    expect(why(bought)).toBe("Why: buy signal.");
    expect(why(flat)).toBeNull();
  });

  it("keeps each check's exact record one click away, in a closed Details", async () => {
    const client = ledgerClient(
      ledger([arm(), tick(ARMED_AT + HOUR, { ...BOUGHT, entry_qty: "0.100000000000000001", owned_qty_after: "0.100000000000000001" })]),
    );
    render(<WhatYourBotDid client={client} market={MARKET} packId={PACK} timeOptions={TIME} />);

    await waitFor(() => expect(rows()).toHaveLength(1));
    const row = rows()[0];
    expect(within(row).getByTestId("run-guided-activity-did").textContent).toBe("Bought 0.1 · holding 0.1.");
    const details = within(row).getByTestId("run-guided-activity-details");
    expect(details.tagName).toBe("DETAILS");
    expect(details.hasAttribute("open")).toBe(false);
    expect(within(details).getByText("Details")).toBeTruthy();
    expect(details.textContent).toContain('"entry_qty": "0.100000000000000001"');
    expect(details.textContent).toContain('"reason": "entry"');
  });

  it("shows the ten newest checks and says where the rest are", async () => {
    const events = [arm(), ...Array.from({ length: 12 }, (_, index) => tick(ARMED_AT + (index + 1) * HOUR, FLAT))];
    render(<WhatYourBotDid client={ledgerClient(ledger(events))} market={MARKET} packId={PACK} timeOptions={TIME} />);

    await waitFor(() => expect(rows()).toHaveLength(10));
    expect(rows()[0].querySelector("time")?.getAttribute("dateTime")).toBe(
      new Date((ARMED_AT + 12 * HOUR) * 1000).toISOString(),
    );
    expect(within(panel()).getByTestId("run-guided-activity-more").textContent).toBe(
      "Showing the 10 newest of 12 checks. The rest are in Advanced, under Forward paper ledger.",
    );
  });

  it("says how many checks didn't record their market, instead of listing them", async () => {
    const pairless: ForwardPaperLedgerEvent = { ...tick(ARMED_AT + HOUR, FLAT), pair: null, detail: { reason: "flat", mode: "paper" } };
    render(<WhatYourBotDid client={ledgerClient(ledger([arm(), pairless]))} market={MARKET} packId={PACK} timeOptions={TIME} />);

    expect(await within(panel()).findByTestId("run-guided-activity-unplaced")).toBeTruthy();
    expect(within(panel()).getByTestId("run-guided-activity-unplaced").textContent).toBe(
      "1 check on this exchange didn't record which market it was for, so it isn't listed.",
    );
    expect(rows()).toHaveLength(0);
    // Not "hasn't checked yet": a check happened, it just can't be placed.
    expect(within(panel()).queryByTestId("run-guided-activity-empty")).toBeNull();
  });
});

describe("before the first check, and when the records can't say", () => {
  it("says the bot hasn't checked the market yet when the run has no check", async () => {
    render(<WhatYourBotDid client={ledgerClient(ledger([arm()]))} market={MARKET} packId={PACK} lastCheck={null} timeOptions={TIME} />);

    expect((await within(panel()).findByTestId("run-guided-activity-empty")).textContent).toBe(EMPTY);
    expect(rows()).toHaveLength(0);
    expect(within(panel()).getAllByText("Paper · simulated")).toHaveLength(1);
  });

  it("never says no check yet when the engine reports a check the ledger read doesn't hold, and reads for it once", async () => {
    const client = ledgerClient(ledger([arm()]));
    render(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + HOUR} timeOptions={TIME} />);

    expect((await within(panel()).findByTestId("run-guided-activity-missing")).textContent).toBe(
      "Your bot checked the market at Dec 21, 10:00 AM, but that check's record couldn't be read here, so what your bot did can't be listed.",
    );
    expect(within(panel()).queryByTestId("run-guided-activity-empty")).toBeNull();
    await settle();
    // The read was sent after the check was reported: no loop of reads for it.
    expect(client.listForwardLedger).toHaveBeenCalledTimes(1);
  });

  it("lists no check when a read sent after the engine's last check still doesn't hold it, and reads for it once", async () => {
    const client = ledgerClient(ledger([arm(), tick(ARMED_AT + HOUR, FLAT)]));
    render(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + 2 * HOUR} timeOptions={TIME} />);

    expect((await within(panel()).findByTestId("run-guided-activity-missing")).textContent).toBe(
      "Your bot checked the market at Dec 21, 11:00 AM, but that check's record couldn't be read here, so what your bot did can't be listed.",
    );
    expect(rows()).toHaveLength(0);
    expect(within(panel()).queryByTestId("run-guided-activity-empty")).toBeNull();
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(1);
  });

  it("never passes an earlier run's checks off as this run's when the ledger read stops before this run's records", async () => {
    // The ledger keeps its oldest 5,000 events and drops the newest: once an
    // earlier run of the same strategy on this market fills it, this run's
    // arm and checks are cut off, and the newest arm served is the earlier one.
    const EARLIER = ARMED_AT - 60 * 24 * HOUR;
    const served = ledger([
      arm({ ts: EARLIER }),
      tick(EARLIER + HOUR, BOUGHT),
      tick(EARLIER + 2 * HOUR, FLAT),
    ]);
    const client = ledgerClient(served);
    render(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + HOUR} timeOptions={TIME} />);

    expect((await within(panel()).findByTestId("run-guided-activity-missing")).textContent).toBe(
      "Your bot checked the market at Dec 21, 10:00 AM, but that check's record couldn't be read here, so what your bot did can't be listed.",
    );
    expect(rows()).toHaveLength(0);
    expect(within(panel()).queryByTestId("run-guided-activity-why")).toBeNull();
    expect(within(panel()).queryByTestId("run-guided-activity-empty")).toBeNull();
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(1);
  });

  it("says the records can't be matched to the run, and lists nothing as its checks", async () => {
    const client = ledgerClient(ledger([arm({ pack: "another-pack" }), tick(ARMED_AT + HOUR, FLAT)]));
    render(<WhatYourBotDid client={client} market={MARKET} packId={PACK} timeOptions={TIME} />);

    expect((await within(panel()).findByTestId("run-guided-activity-unmatched")).textContent).toBe(
      "Krellbot couldn't match its records to this run, so what your bot did can't be listed here.",
    );
    expect(rows()).toHaveLength(0);
    expect(within(panel()).queryByTestId("run-guided-activity-empty")).toBeNull();
  });
});

describe("a ledger read that fails, is slow, or is out of date", () => {
  it("says a failed read plainly and reads again on Try again", async () => {
    const client = ledgerClient(new Error("paper ledger refused: 503"), ledger([arm(), tick(ARMED_AT + HOUR, FLAT)]));
    render(<WhatYourBotDid client={client} market={MARKET} packId={PACK} timeOptions={TIME} />);

    const failed = await within(panel()).findByTestId("run-guided-activity-failed");
    expect(failed.textContent).toContain("Krellbot couldn't read what your bot did: paper ledger refused: 503.");
    expect(within(panel()).queryByTestId("run-guided-activity-empty")).toBeNull();
    fireEvent.click(within(failed).getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(rows()).toHaveLength(1));
    expect(within(panel()).queryByTestId("run-guided-activity-failed")).toBeNull();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(2);
    expectReadOnly(client);
  });

  it("keeps the checks it has when a later read fails, and says the later read failed", async () => {
    const client = ledgerClient(ledger([arm(), tick(ARMED_AT + HOUR, FLAT)]), new Error("offline"));
    const { rerender } = render(
      <WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + HOUR} timeOptions={TIME} />,
    );
    await waitFor(() => expect(rows()).toHaveLength(1));

    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + 2 * HOUR} timeOptions={TIME} />);

    expect((await within(panel()).findByTestId("run-guided-activity-failed")).textContent).toContain(
      "Krellbot couldn't read what your bot did: offline.",
    );
    expect(rows()).toHaveLength(1);
  });

  it("says a slow read is taking longer than usual, with Try again, instead of loading forever", async () => {
    vi.useFakeTimers();
    const never = new Promise<ForwardPaperLedger>(() => {});
    const client = ledgerClient(never, ledger([arm(), tick(ARMED_AT + HOUR, FLAT)]));
    render(<WhatYourBotDid client={client} market={MARKET} packId={PACK} timeOptions={TIME} />);

    expect(within(panel()).getByTestId("run-guided-activity-loading").textContent).toBe("Reading what your bot did…");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    const slow = within(panel()).getByTestId("run-guided-activity-slow");
    expect(slow.textContent).toContain("Reading what your bot did is taking longer than usual.");
    vi.useRealTimers();

    fireEvent.click(within(slow).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(rows()).toHaveLength(1));
    expect(within(panel()).queryByTestId("run-guided-activity-slow")).toBeNull();
  });

  it("reads again when the engine reports a newer market check, and not for one it already has", async () => {
    const client = ledgerClient(
      ledger([arm(), tick(ARMED_AT + HOUR, FLAT)]),
      ledger([arm(), tick(ARMED_AT + HOUR, FLAT), tick(ARMED_AT + 2 * HOUR, BOUGHT)]),
    );
    const { rerender } = render(<WhatYourBotDid client={client} market={MARKET} packId={PACK} timeOptions={TIME} />);
    await waitFor(() => expect(rows()).toHaveLength(1));

    // The health read answers with the check the ledger already holds.
    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + HOUR} timeOptions={TIME} />);
    await act(async () => {
      await Promise.resolve();
    });
    expect(client.listForwardLedger).toHaveBeenCalledTimes(1);

    // A new market check.
    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + 2 * HOUR} timeOptions={TIME} />);
    await waitFor(() => expect(rows()).toHaveLength(2));
    expect(within(rows()[0]).getByTestId("run-guided-activity-did").textContent).toBe("Bought 0.5 · holding 0.5.");
    expect(client.listForwardLedger).toHaveBeenCalledTimes(2);
    expectReadOnly(client);
  });

  it("never says the bot hasn't checked yet once the engine reports a check, even when the read for it fails", async () => {
    const client = ledgerClient(ledger([arm()]), new Error("paper ledger refused: 500"));
    const { rerender } = render(
      <WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={null} timeOptions={TIME} />,
    );
    expect((await within(panel()).findByTestId("run-guided-activity-empty")).textContent).toBe(EMPTY);

    // The first hourly check lands, and the watch step's health read reports it.
    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + HOUR} timeOptions={TIME} />);

    expect((await within(panel()).findByTestId("run-guided-activity-failed")).textContent).toContain(
      "Krellbot couldn't read what your bot did: paper ledger refused: 500.",
    );
    expect(within(panel()).queryByTestId("run-guided-activity-empty")).toBeNull();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(2);
  });

  it("says it is reading, not that the bot hasn't checked yet, while the read for a reported check is out", async () => {
    let release: (value: ForwardPaperLedger) => void = () => {};
    const pending = new Promise<ForwardPaperLedger>((resolve) => {
      release = resolve;
    });
    const client = ledgerClient(ledger([arm()]), pending);
    const { rerender } = render(
      <WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={null} timeOptions={TIME} />,
    );
    await within(panel()).findByTestId("run-guided-activity-empty");

    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + HOUR} timeOptions={TIME} />);
    await waitFor(() => expect(client.listForwardLedger).toHaveBeenCalledTimes(2));
    expect(within(panel()).queryByTestId("run-guided-activity-empty")).toBeNull();
    expect(within(panel()).getByTestId("run-guided-activity-loading").textContent).toBe("Reading what your bot did…");

    await act(async () => {
      release(ledger([arm(), tick(ARMED_AT + HOUR, FLAT)]));
    });
    await waitFor(() => expect(rows()).toHaveLength(1));
    expect(within(panel()).queryByTestId("run-guided-activity-loading")).toBeNull();
  });

  it("reads again when the engine's last check goes back to none, as after a stop and a new arm on the market", async () => {
    const NEW_ARM = ARMED_AT + 5 * HOUR;
    const client = ledgerClient(
      ledger([arm(), tick(ARMED_AT + HOUR, BOUGHT)]),
      ledger([arm(), tick(ARMED_AT + HOUR, BOUGHT), arm({ ts: NEW_ARM })]),
    );
    const { rerender } = render(
      <WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + HOUR} timeOptions={TIME} />,
    );
    await waitFor(() => expect(rows()).toHaveLength(1));

    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={null} timeOptions={TIME} />);

    expect((await within(panel()).findByTestId("run-guided-activity-empty")).textContent).toBe(EMPTY);
    expect(rows()).toHaveLength(0);
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(2);
  });

  it("reads again when the run's reads name another strategy on the market", async () => {
    const NEW_ARM = ARMED_AT + 5 * HOUR;
    const client = ledgerClient(
      ledger([arm()]),
      ledger([arm(), arm({ ts: NEW_ARM, pack: "another-pack" })]),
    );
    const { rerender } = render(
      <WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={null} timeOptions={TIME} />,
    );
    await within(panel()).findByTestId("run-guided-activity-empty");

    rerender(<WhatYourBotDid client={client} market={MARKET} packId="another-pack" lastCheck={null} timeOptions={TIME} />);

    await waitFor(() => expect(client.listForwardLedger).toHaveBeenCalledTimes(2));
    expect((await within(panel()).findByTestId("run-guided-activity-empty")).textContent).toBe(EMPTY);
    expect(within(panel()).queryByTestId("run-guided-activity-unmatched")).toBeNull();
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(2);
  });

  it("keeps the newer read's answer when a read it replaced answers late", async () => {
    vi.useFakeTimers();
    let releaseFirst: (value: ForwardPaperLedger) => void = () => {};
    const first = new Promise<ForwardPaperLedger>((resolve) => {
      releaseFirst = resolve;
    });
    const client = ledgerClient(first, ledger([arm(), tick(ARMED_AT + HOUR, FLAT), tick(ARMED_AT + 2 * HOUR, BOUGHT)]));
    render(<WhatYourBotDid client={client} market={MARKET} packId={PACK} timeOptions={TIME} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    vi.useRealTimers();
    fireEvent.click(within(within(panel()).getByTestId("run-guided-activity-slow")).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(rows()).toHaveLength(2));

    await act(async () => {
      releaseFirst(ledger([arm(), tick(ARMED_AT + HOUR, FLAT)]));
    });
    await settle();
    expect(rows()).toHaveLength(2);
  });
});

describe("an answer the run's reads no longer back", () => {
  /** A ledger read that answers when the test says so. */
  function heldRead(): { read: Promise<ForwardPaperLedger>; release(value: ForwardPaperLedger): void } {
    let release: (value: ForwardPaperLedger) => void = () => {};
    const read = new Promise<ForwardPaperLedger>((resolve) => {
      release = resolve;
    });
    return { read, release };
  }

  it("stops listing checks, and reads again once, when the engine's checks go back to none after a first read sent before its reads answered", async () => {
    const NEW_ARM = ARMED_AT + 5 * HOUR;
    const reread = heldRead();
    const client = ledgerClient(ledger([arm(), tick(ARMED_AT + HOUR, BOUGHT)]), reread.read);
    // As Guided Run mounts it: the first read goes out before the watch step's reads answer.
    const { rerender } = render(<WhatYourBotDid client={client} market={MARKET} timeOptions={TIME} />);
    await waitFor(() => expect(rows()).toHaveLength(1));
    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} timeOptions={TIME} />);
    // The health read answers with the check the first read already holds.
    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + HOUR} timeOptions={TIME} />);
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(1);

    // Stopped and armed again from elsewhere: the engine counts no check for the new arm.
    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={null} timeOptions={TIME} />);
    expect(rows()).toHaveLength(0);
    expect(within(panel()).queryByTestId("run-guided-activity-why")).toBeNull();
    await waitFor(() => expect(client.listForwardLedger).toHaveBeenCalledTimes(2));
    expect(within(panel()).getByTestId("run-guided-activity-loading").textContent).toBe("Reading what your bot did…");
    expect(within(panel()).queryByTestId("run-guided-activity-empty")).toBeNull();
    expect(rows()).toHaveLength(0);

    await act(async () => {
      reread.release(ledger([arm(), tick(ARMED_AT + HOUR, BOUGHT), arm({ ts: NEW_ARM })]));
    });
    expect((await within(panel()).findByTestId("run-guided-activity-empty")).textContent).toBe(EMPTY);
    expect(rows()).toHaveLength(0);
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(2);
  });

  it("lists nothing as the run's checks when a read sent after the engine counted none still lists checks", async () => {
    // The ledger dropped this run's arm: the newest arm it serves is an earlier run's.
    const EARLIER = ARMED_AT - 60 * 24 * HOUR;
    const client = ledgerClient(ledger([arm({ ts: EARLIER }), tick(EARLIER + HOUR, BOUGHT), tick(EARLIER + 2 * HOUR, FLAT)]));
    render(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={null} timeOptions={TIME} />);

    expect((await within(panel()).findByTestId("run-guided-activity-unmatched")).textContent).toBe(
      "Krellbot couldn't match its records to this run, so what your bot did can't be listed here.",
    );
    expect(rows()).toHaveLength(0);
    expect(within(panel()).queryByTestId("run-guided-activity-why")).toBeNull();
    expect(within(panel()).queryByTestId("run-guided-activity-empty")).toBeNull();
    expect(within(panel()).queryByTestId("run-guided-activity-loading")).toBeNull();
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(1);
  });

  it("keeps the checks of a read that lacks the engine's last check hidden while the health read can't say", async () => {
    const EARLIER = ARMED_AT - 60 * 24 * HOUR;
    const client = ledgerClient(ledger([arm({ ts: EARLIER }), tick(EARLIER + HOUR, BOUGHT), tick(EARLIER + 2 * HOUR, FLAT)]));
    const { rerender } = render(
      <WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + HOUR} timeOptions={TIME} />,
    );
    await within(panel()).findByTestId("run-guided-activity-missing");
    expect(rows()).toHaveLength(0);

    // A health poll fails: the watch step's reads can't say what the last check was.
    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} timeOptions={TIME} />);
    await settle();

    expect(rows()).toHaveLength(0);
    expect(within(panel()).queryByTestId("run-guided-activity-why")).toBeNull();
    expect(within(panel()).getByTestId("run-guided-activity-missing").textContent).toBe(
      "Your bot checked the market at Dec 21, 10:00 AM, but that check's record couldn't be read here, so what your bot did can't be listed.",
    );
    expect(within(panel()).queryByTestId("run-guided-activity-empty")).toBeNull();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(1);
  });

  it("says the bot hasn't checked yet once the engine counts no check for a new arm, though the read before lacked the old arm's last check", async () => {
    const EARLIER = ARMED_AT - 60 * 24 * HOUR;
    const client = ledgerClient(ledger([arm({ ts: EARLIER })]));
    const { rerender } = render(
      <WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + HOUR} timeOptions={TIME} />,
    );
    await within(panel()).findByTestId("run-guided-activity-missing");

    // Stopped and armed again: the engine counts no check for the new arm.
    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={null} timeOptions={TIME} />);

    expect((await within(panel()).findByTestId("run-guided-activity-empty")).textContent).toBe(EMPTY);
    expect(within(panel()).queryByTestId("run-guided-activity-missing")).toBeNull();
    await settle();
    // The answer lists no check to doubt, so there is nothing to read again for.
    expect(client.listForwardLedger).toHaveBeenCalledTimes(1);
  });

  it("reads again when the run's reads name another strategy than the answer's, though the first read went out before they named one", async () => {
    const NEW_ARM = ARMED_AT + 5 * HOUR;
    const reread = heldRead();
    const client = ledgerClient(ledger([arm()]), reread.read);
    const { rerender } = render(<WhatYourBotDid client={client} market={MARKET} timeOptions={TIME} />);
    await within(panel()).findByTestId("run-guided-activity-empty");
    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={null} timeOptions={TIME} />);
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(1);

    // Stopped and armed again from elsewhere, with another strategy on the market.
    rerender(<WhatYourBotDid client={client} market={MARKET} packId="another-pack" lastCheck={null} timeOptions={TIME} />);
    await waitFor(() => expect(client.listForwardLedger).toHaveBeenCalledTimes(2));
    expect(within(panel()).getByTestId("run-guided-activity-loading").textContent).toBe("Reading what your bot did…");
    expect(within(panel()).queryByTestId("run-guided-activity-unmatched")).toBeNull();

    await act(async () => {
      reread.release(ledger([arm(), arm({ ts: NEW_ARM, pack: "another-pack" })]));
    });
    expect((await within(panel()).findByTestId("run-guided-activity-empty")).textContent).toBe(EMPTY);
    expect(within(panel()).queryByTestId("run-guided-activity-unmatched")).toBeNull();
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(2);
  });

  it("reads once for a strategy the answer doesn't name, and never for the one it names or one already read for", async () => {
    const client = ledgerClient(ledger([arm()]));
    const { rerender } = render(
      <WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={null} timeOptions={TIME} />,
    );
    await within(panel()).findByTestId("run-guided-activity-empty");

    for (const name of ["another-pack", PACK, "another-pack", PACK]) {
      rerender(<WhatYourBotDid client={client} market={MARKET} packId={name} lastCheck={null} timeOptions={TIME} />);
      await settle();
    }

    // One read on open, and one for the first switch to a strategy the answer doesn't name.
    expect(client.listForwardLedger).toHaveBeenCalledTimes(2);
    expect((await within(panel()).findByTestId("run-guided-activity-empty")).textContent).toBe(EMPTY);
  });

  it("never gets stuck reading, nor reads in a loop, when every read after the checks go back to none fails", async () => {
    const client = ledgerClient(ledger([arm(), tick(ARMED_AT + HOUR, BOUGHT)]), new Error("paper ledger refused: 500"));
    const { rerender } = render(
      <WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + HOUR} timeOptions={TIME} />,
    );
    await waitFor(() => expect(rows()).toHaveLength(1));

    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={null} timeOptions={TIME} />);
    const failed = await within(panel()).findByTestId("run-guided-activity-failed");
    expect(failed.textContent).toContain("Krellbot couldn't read what your bot did: paper ledger refused: 500.");
    expect(rows()).toHaveLength(0);
    expect(within(panel()).queryByTestId("run-guided-activity-loading")).toBeNull();
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(2);

    fireEvent.click(within(failed).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(client.listForwardLedger).toHaveBeenCalledTimes(3));
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(3);
    expect(within(panel()).getByTestId("run-guided-activity-failed")).toBeTruthy();
    expect(within(panel()).queryByTestId("run-guided-activity-loading")).toBeNull();
    expect(within(panel()).queryByTestId("run-guided-activity-empty")).toBeNull();
    expect(rows()).toHaveLength(0);
  });
});

describe("rows that stay put", () => {
  it("shows each check in the person's own time zone, with the exact stamp behind it", async () => {
    const client = ledgerClient(ledger([arm(), tick(ARMED_AT + 3 * HOUR, FLAT)]));
    render(
      <WhatYourBotDid
        client={client}
        market={MARKET}
        packId={PACK}
        timeOptions={{ timeZone: "Asia/Tokyo", now: TIME.now }}
      />,
    );

    await waitFor(() => expect(rows()).toHaveLength(1));
    const time = rows()[0].querySelector("time");
    // 12:00 UTC is 9:00 PM in Tokyo.
    expect(time?.textContent).toBe("Dec 21, 9:00 PM");
    expect(time?.getAttribute("dateTime")).toBe("2026-12-21T12:00:00.000Z");
  });

  it("keeps an opened Details open when a newer check arrives above it", async () => {
    const client = ledgerClient(
      ledger([arm(), tick(ARMED_AT + HOUR, FLAT)]),
      ledger([arm(), tick(ARMED_AT + HOUR, FLAT), tick(ARMED_AT + 2 * HOUR, BOUGHT)]),
    );
    const { rerender } = render(
      <WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + HOUR} timeOptions={TIME} />,
    );
    await waitFor(() => expect(rows()).toHaveLength(1));
    const details = within(rows()[0]).getByTestId("run-guided-activity-details") as HTMLDetailsElement;
    details.open = true;

    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + 2 * HOUR} timeOptions={TIME} />);

    await waitFor(() => expect(rows()).toHaveLength(2));
    expect(within(rows()[1]).getByTestId("run-guided-activity-details")).toBe(details);
    expect(details.open).toBe(true);
  });

  it("keeps an opened Details open on one of two checks from the same second when later records arrive", async () => {
    const SAME = ARMED_AT + HOUR;
    const did = (row: HTMLElement) => within(row).getByTestId("run-guided-activity-did").textContent;
    const client = ledgerClient(
      ledger([arm(), tick(SAME, FLAT), tick(SAME, BOUGHT)]),
      // A later record from the same second, and a newer check.
      ledger([arm(), tick(SAME, FLAT), tick(SAME, BOUGHT), tick(SAME, FLAT), tick(ARMED_AT + 2 * HOUR, FLAT)]),
    );
    const { rerender } = render(
      <WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={SAME} timeOptions={TIME} />,
    );
    await waitFor(() => expect(rows()).toHaveLength(2));
    // On a tie, the later record first.
    expect(did(rows()[0])).toBe("Bought 0.5 · holding 0.5.");
    const details = within(rows()[0]).getByTestId("run-guided-activity-details") as HTMLDetailsElement;
    details.open = true;

    rerender(<WhatYourBotDid client={client} market={MARKET} packId={PACK} lastCheck={ARMED_AT + 2 * HOUR} timeOptions={TIME} />);

    await waitFor(() => expect(rows()).toHaveLength(4));
    expect(did(rows()[2])).toBe("Bought 0.5 · holding 0.5.");
    expect(within(rows()[2]).getByTestId("run-guided-activity-details")).toBe(details);
    expect(details.open).toBe(true);
  });
});

// ---- the panel on Guided Run's watch step ------------------------------------

function row(over: Partial<FleetArmedDeployment> = {}): FleetArmedDeployment {
  return {
    venue: "kraken",
    pair: "SOLUSD",
    mode: "paper",
    pack_id: PACK,
    entries_paused: false,
    last_tick_ts_ms: null,
    last_tick_result: "no tick yet",
    last_refusal_code: null,
    detail_href: "/?view=workstation&venue=kraken&pair=SOLUSD",
    ...over,
  };
}

function status(): PaperStatus {
  return { schema_version: "1", armed: true, venue: "kraken", pair: "SOLUSD", entries_paused: false, mode: "paper", pack_id: PACK };
}

function health(over: Partial<PaperHealth> = {}): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    pack_id: PACK,
    state: "waiting",
    last_check: null,
    last_success: null,
    scheduler_installed: true,
    scheduler_enabled: true,
    ...over,
  };
}

const ALLOWED: PolicyRead = {
  ok: true,
  invalid: null,
  digest: "d1",
  policy: {
    schema_version: "2",
    allow_paper_arm: true,
    allow_live: false,
    allow_key_export: false,
    agents: {
      allowed_venues: null,
      allowed_pairs: null,
      max_paper_balance: "5000",
      max_risk_cap_pct: "100",
      require_daily_loss_limit: false,
      max_agent_arms: 3,
      krell_allow_pause_resume: true,
      krell_allow_disarm: true,
      mcp_allow_pause_resume: false,
      mcp_allow_disarm: false,
      token_budget_per_conversation: 250000,
      token_budget_per_month: 2500000,
    },
  },
};

function watchClient(runs: FleetArmedDeployment[], over: Record<string, unknown> = {}) {
  return {
    listOwnedDrafts: vi.fn().mockResolvedValue([]),
    listFleet: vi.fn(async () => ({ schema_version: "1", armed: runs.length > 0, armed_count: runs.length, deployments: runs })),
    getStatus: vi.fn(async () => status()),
    getHealth: vi.fn(async () => health()),
    arm: vi.fn(),
    pauseEntries: vi.fn(),
    ...over,
  };
}

function guidedProps(paperClient: GuidedRunProps["paperClient"]): GuidedRunProps {
  return {
    paperClient,
    packsClient: { listInstalled: vi.fn().mockResolvedValue([]) },
    libraryClient: { getJson: vi.fn() },
    loadPolicy: vi.fn().mockResolvedValue(ALLOWED),
    loadTimeframe: vi.fn().mockResolvedValue("1h"),
    setDailyLossLimit: vi.fn(),
    onOpenStrategies: vi.fn(),
    onAskKrell: vi.fn(),
    onOpenAgentLimits: vi.fn(),
    onWatchInAdvanced: vi.fn(),
    onOpenRehearsal: vi.fn(),
  };
}

describe("the panel on Guided Run", () => {
  it("sits beside one run's watch step, after the run and its actions, and starts empty before the first check", async () => {
    const listForwardLedger = vi.fn(async () => ledger([arm()]));
    const client = watchClient([row()], { listForwardLedger });
    render(<GuidedRun {...guidedProps(client)} />);

    const running = await screen.findByTestId("run-guided-running");
    const activity = await within(running).findByTestId("run-guided-activity");
    expect((await within(activity).findByTestId("run-guided-activity-empty")).textContent).toBe(EMPTY);
    // Reading order: the run, its actions, then what it did.
    const link = within(running).getByTestId("run-guided-advanced-link");
    expect(link.compareDocumentPosition(activity) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(running.className).toContain("kbot-guided-run__watch--with-activity");
    expect(client.arm).not.toHaveBeenCalled();
    expect(client.pauseEntries).not.toHaveBeenCalled();
  });

  it("reads the ledger again when the run's health read reports a new market check", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let lastCheck: number | null = null;
    const listForwardLedger = vi.fn(async () =>
      ledger(lastCheck === null ? [arm()] : [arm(), tick(lastCheck, BOUGHT)]),
    );
    const client = watchClient([row()], {
      listForwardLedger,
      getHealth: vi.fn(async () => health(lastCheck === null ? {} : { state: "filled", last_check: lastCheck })),
    });
    render(<GuidedRun {...guidedProps(client)} />);
    await screen.findByTestId("run-guided-activity-empty");
    const readsBefore = listForwardLedger.mock.calls.length;

    lastCheck = ARMED_AT + HOUR;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });

    const activity = screen.getByTestId("run-guided-activity");
    await waitFor(() => expect(within(activity).getAllByTestId("run-guided-activity-check")).toHaveLength(1));
    expect(within(activity).getByTestId("run-guided-activity-why").textContent).toBe("Why: buy signal.");
    expect(listForwardLedger.mock.calls.length).toBe(readsBefore + 1);
  });

  it("stops listing the run's checks when its health read goes back to none, as after a stop and a new arm elsewhere, and reads again once", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const NEW_ARM = ARMED_AT + 5 * HOUR;
    let rearmed = false;
    let release: (value: ForwardPaperLedger) => void = () => {};
    const reread = new Promise<ForwardPaperLedger>((resolve) => {
      release = resolve;
    });
    const listForwardLedger = vi.fn(async () => (rearmed ? reread : ledger([arm(), tick(ARMED_AT + HOUR, BOUGHT)])));
    const client = watchClient([row()], {
      listForwardLedger,
      getHealth: vi.fn(async () => health(rearmed ? {} : { state: "filled", last_check: ARMED_AT + HOUR })),
    });
    render(<GuidedRun {...guidedProps(client)} />);
    const activity = await screen.findByTestId("run-guided-activity");
    await waitFor(() => expect(within(activity).getAllByTestId("run-guided-activity-check")).toHaveLength(1));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(listForwardLedger).toHaveBeenCalledTimes(1);

    // Krell or another tab stops the run and arms the same strategy again.
    rearmed = true;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    await waitFor(() => expect(listForwardLedger).toHaveBeenCalledTimes(2));
    expect(within(activity).queryAllByTestId("run-guided-activity-check")).toHaveLength(0);
    expect(within(activity).queryByTestId("run-guided-activity-why")).toBeNull();
    expect(within(activity).getByTestId("run-guided-activity-loading").textContent).toBe("Reading what your bot did…");

    await act(async () => {
      release(ledger([arm(), tick(ARMED_AT + HOUR, BOUGHT), arm({ ts: NEW_ARM })]));
    });
    expect((await within(activity).findByTestId("run-guided-activity-empty")).textContent).toBe(EMPTY);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(listForwardLedger).toHaveBeenCalledTimes(2);
    expect(within(activity).queryAllByTestId("run-guided-activity-check")).toHaveLength(0);
  });

  it("isn't shown while setting up a run, for several runs, or without a ledger read", async () => {
    const listForwardLedger = vi.fn(async () => ledger([arm()]));
    const setup = render(<GuidedRun {...guidedProps(watchClient([], { listForwardLedger }))} />);
    await screen.findByTestId("run-guided-strategies-empty");
    expect(screen.queryByTestId("run-guided-activity")).toBeNull();
    setup.unmount();

    const many = render(
      <GuidedRun {...guidedProps(watchClient([row(), row({ pair: "ETHUSD", detail_href: "/?view=workstation&venue=kraken&pair=ETHUSD" })], { listForwardLedger }))} />,
    );
    await screen.findByTestId("run-guided-runs");
    expect(screen.queryByTestId("run-guided-activity")).toBeNull();
    many.unmount();

    render(<GuidedRun {...guidedProps(watchClient([row()]))} />);
    const running = await screen.findByTestId("run-guided-running");
    await screen.findByTestId("run-guided-watch-strategy");
    expect(within(running).queryByTestId("run-guided-activity")).toBeNull();
    expect(running.className).not.toContain("kbot-guided-run__watch--with-activity");
    expect(listForwardLedger).not.toHaveBeenCalled();
  });
});

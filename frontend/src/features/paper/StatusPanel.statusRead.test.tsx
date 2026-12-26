/**
 * Paper status says when this panel last read the run's status: "Status
 * read, as of" a local date and time with seconds, with the exact time in
 * `dateTime`. Only a status read the panel accepts sets it, dated from when
 * that read was asked, whichever read it is. A failed refresh, a command
 * whose outcome is not known, a refusal that may still have changed
 * something, or one that says the run shown is gone keeps the earlier status
 * and time and marks them out of date, with that reason, until a read
 * succeeds. Other refusals and age alone do not, and the line is no live
 * region: the alerts beside it say what failed.
 *
 * Every client and `fetch` here is an in-memory vi.fn() fake; `Date.now` is pinned.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi, type MockInstance } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperCommandResult, PaperDetails, PaperPosition, PaperStatus } from "./client";

const T0 = Date.parse("2026-12-13T05:10:00.000Z");
const T1 = Date.parse("2026-12-13T05:20:00.000Z");
const T2 = Date.parse("2026-12-13T11:40:00.000Z");
const T3 = Date.parse("2026-12-13T12:05:00.000Z");

let now: MockInstance<() => number>;
beforeEach(() => {
  now = vi.spyOn(Date, "now").mockReturnValue(T0);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function armed(extra: Partial<PaperStatus> = {}): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    pack_id: "trend-follow",
    entries_paused: false,
    ...extra,
  };
}

function held<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

function client(overrides: Partial<PaperClient>): PaperClient {
  return { pauseEntries: vi.fn(), resumeEntries: vi.fn(), disarm: vi.fn(), ...overrides } as PaperClient;
}

function answer(body: PaperCommandResult): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

const line = () => screen.getByTestId("paper-status-read");
const shownAt = () => line().querySelector("time")?.dateTime;
const iso = (ms: number) => new Date(ms).toISOString();
/** The line marked out of date for this reason. */
const because = (reason: string) => new RegExp(`^Out of date: ${reason}\\. Status read, as of \\S`);
const CURRENT = /^Status read, as of \S/;

function confirmClose(): void {
  fireEvent.click(screen.getByRole("radio", { name: "Close position now" }));
  fireEvent.change(screen.getByTestId("paper-close-position-confirm"), { target: { value: "SUIUSD" } });
  fireEvent.click(screen.getByRole("button", { name: "Close position" }));
}

it("dates the status from when its read was asked, and a position or stop read never moves it", async () => {
  const read = held<PaperStatus>();
  const stop = held<PaperDetails>();
  const position = held<PaperPosition>();
  const getDetails = vi.fn().mockReturnValue(stop.promise);
  const getPosition = vi.fn().mockReturnValue(position.promise);
  render(<StatusPanel client={client({ getStatus: vi.fn().mockReturnValueOnce(read.promise), getDetails, getPosition })} />);
  now.mockReturnValue(T1); // the answer is slow
  await act(async () => {
    read.resolve(armed());
  });

  expect(line().textContent).toBe(`Status read, as of ${plainTime(T0, { seconds: true }).text}`);
  expect(line().lastElementChild?.tagName).toBe("TIME");
  expect(shownAt()).toBe(iso(T0));
  await waitFor(() => expect(getDetails).toHaveBeenCalled());
  now.mockReturnValue(T2);
  await act(async () => {
    stop.resolve({ schema_version: "1", armed: true, venue: "kraken", pair: "SUIUSD", resting_stop: "1.2" });
    position.resolve({ schema_version: "1", armed: true, venue: "kraken", pair: "SUIUSD", mode: "paper", free_cash: "980", holdings: [] });
  });
  expect(screen.getByTestId("paper-resting-stop").textContent).toMatch(/^Resting stop 1\.2 USD, as of /);
  expect(screen.getByTestId("paper-position").textContent).toMatch(/^Owned position/);
  expect(shownAt()).toBe(iso(T0));
});

it("keeps the earlier status and time, marked out of date, after a failed refresh until a read succeeds", async () => {
  const getStatus = vi.fn()
    .mockResolvedValueOnce(armed())
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce(armed({ entries_paused: true }));
  render(<StatusPanel client={client({ getStatus })} />);
  await screen.findByTestId("paper-status-read");
  expect(line().textContent).not.toMatch(/out of date/i);

  now.mockReturnValue(T1);
  fireEvent.click(screen.getByRole("button", { name: "Refresh status" }));
  expect((await screen.findByTestId("paper-status-unknown")).textContent).toMatch(/last confirmed state/i);
  expect(line().textContent).toMatch(because("the last status read failed"));
  expect(shownAt()).toBe(iso(T0));
  expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries active");

  now.mockReturnValue(T2);
  fireEvent.click(screen.getByRole("button", { name: "Refresh status" }));
  await waitFor(() => expect(shownAt()).toBe(iso(T2)));
  expect(line().textContent).toMatch(CURRENT);
  expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries paused");
  expect(getStatus).toHaveBeenCalledTimes(3);
});

it("shows no time while the first read has failed, and dates the first read that succeeds", async () => {
  const getStatus = vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce(armed());
  render(<StatusPanel client={client({ getStatus })} />);
  await screen.findByTestId("paper-status-unavailable");
  expect(screen.queryByTestId("paper-status-read")).toBeNull();
  expect(screen.queryByText(/status read/i)).toBeNull();

  now.mockReturnValue(T1);
  fireEvent.click(screen.getByRole("button", { name: "Retry status" }));
  await waitFor(() => expect(shownAt()).toBe(iso(T1)));
  expect(line().textContent).not.toMatch(/out of date/i);
});

it("marks it out of date when a command's outcome is not known, and neither sends it again nor reads on its own", async () => {
  const getStatus = vi.fn().mockResolvedValue(armed());
  const pauseEntries = vi.fn().mockRejectedValue(new Error("connection reset"));
  render(<StatusPanel client={client({ getStatus, pauseEntries })} />);
  await screen.findByTestId("paper-status-read");

  now.mockReturnValue(T1);
  fireEvent.click(screen.getByRole("button", { name: /^Pause new buys/ }));
  expect((await screen.findByTestId("paper-status-unknown")).textContent).toMatch(/outcome unknown/i);
  expect(line().textContent).toMatch(because("a command's outcome is not known"));
  expect(shownAt()).toBe(iso(T0));
  expect(pauseEntries).toHaveBeenCalledTimes(1);
  expect(getStatus).toHaveBeenCalledTimes(1);
});

const CLOSE_CHANGED: PaperCommandResult = {
  schema_version: "1",
  ok: false,
  code: "outcome_unknown",
  effect: "changed",
  message: "The stop was cancelled. The sale outcome is unknown.",
};

it("marks it out of date after a refusal that still changed something, even when the read after it fails, and not after a plain refusal", async () => {
  const changed = CLOSE_CHANGED;
  const close = vi.fn().mockResolvedValue(answer(changed));
  vi.stubGlobal("fetch", close);
  const reread = held<PaperStatus>();
  const getStatus = vi.fn().mockResolvedValueOnce(armed()).mockReturnValueOnce(reread.promise);
  const pauseEntries = vi.fn().mockResolvedValue({
    schema_version: "1",
    ok: false,
    code: "entry_frozen",
    effect: "refused",
    message: "New buys are frozen.",
  });
  render(<StatusPanel client={client({ getStatus, pauseEntries })} />);
  await screen.findByTestId("paper-status-read");

  fireEvent.click(screen.getByRole("button", { name: /^Pause new buys/ }));
  expect((await screen.findByTestId("paper-status-error")).textContent).toBe("New buys are frozen.");
  expect(line().textContent).not.toMatch(/out of date/i);

  now.mockReturnValue(T1);
  confirmClose();
  await waitFor(() => expect(screen.getByTestId("paper-status-error").textContent).toBe(changed.message));
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
  expect(line().textContent).toMatch(because("a refused command may have changed it"));
  await act(async () => {
    reread.reject(new Error("offline"));
  });
  expect(line().textContent).toMatch(because("a refused command may have changed it"));
  expect(shownAt()).toBe(iso(T0));
  expect(screen.getByTestId("paper-status-error").textContent).toBe(changed.message);
  expect(close).toHaveBeenCalledTimes(1);
});

it("marks it out of date after a refusal that does not say whether it changed anything", async () => {
  const getStatus = vi.fn().mockResolvedValue(armed());
  const pauseEntries = vi.fn().mockResolvedValue({ schema_version: "1", ok: false, code: "pause_failed", message: "Pause could not finish." });
  render(<StatusPanel client={client({ getStatus, pauseEntries })} />);
  await screen.findByTestId("paper-status-read");

  fireEvent.click(screen.getByRole("button", { name: /^Pause new buys/ }));
  expect((await screen.findByTestId("paper-status-error")).textContent).toBe("Pause could not finish.");
  expect(line().textContent).toMatch(because("a refused command may have changed it"));
  expect(shownAt()).toBe(iso(T0));
  expect(pauseEntries).toHaveBeenCalledTimes(1);
  expect(getStatus).toHaveBeenCalledTimes(1);
});

it("keeps the last read's time, not out of date, beside a confirmed pause until the read after it lands", async () => {
  const reconcile = held<PaperStatus>();
  const getStatus = vi.fn().mockResolvedValueOnce(armed()).mockReturnValueOnce(reconcile.promise);
  const pauseEntries = vi.fn().mockResolvedValue({ schema_version: "1", ok: true, code: "entries_paused", effect: "changed", message: "paused" });
  render(<StatusPanel client={client({ getStatus, pauseEntries })} />);
  await screen.findByTestId("paper-status-read");

  now.mockReturnValue(T1);
  fireEvent.click(screen.getByRole("button", { name: /^Pause new buys/ }));
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
  expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries paused");
  expect(shownAt()).toBe(iso(T0));
  expect(line().textContent).not.toMatch(/out of date/i);

  now.mockReturnValue(T2);
  await act(async () => {
    reconcile.resolve(armed({ entries_paused: true }));
  });
  expect(shownAt()).toBe(iso(T1));
  expect(pauseEntries).toHaveBeenCalledTimes(1);
});

const CHANGED_RUN: PaperCommandResult = {
  schema_version: "1",
  ok: false,
  code: "paper_run_changed",
  effect: "refused",
  message: "The paper run you reviewed was stopped or armed again, so nothing was cancelled or sold. Review the new run, then confirm the close again.",
};

it("after a close refused because the run changed, is out of date until the read again shows the run there now", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(CHANGED_RUN)));
  const reread = held<PaperStatus>();
  const getStatus = vi.fn().mockResolvedValueOnce(armed({ paperArmId: "7" })).mockReturnValueOnce(reread.promise);
  render(<StatusPanel client={client({ getStatus })} />);
  await screen.findByTestId("paper-status-read");

  now.mockReturnValue(T1);
  confirmClose();
  expect((await screen.findByTestId("paper-status-error")).textContent).toBe(CHANGED_RUN.message);
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
  // The reviewed run's own market is read, whatever is selected.
  expect(getStatus).toHaveBeenLastCalledWith({ venue: "kraken", pair: "SUIUSD" });
  expect(line().textContent).toMatch(because("the run shown has changed"));
  expect(shownAt()).toBe(iso(T0));

  now.mockReturnValue(T2); // the answer is slow
  await act(async () => {
    reread.resolve(armed({ paperArmId: "8" }));
  });
  expect(shownAt()).toBe(iso(T1));
  expect(line().textContent).toMatch(CURRENT);
  expect(screen.getByTestId("paper-status-stopped-note").textContent).toBe(
    "The run you reviewed was replaced, so the close sent nothing. Showing trend-follow on kraken SUIUSD, armed there now.",
  );
  expect(screen.getByTestId("paper-status-error").textContent).toBe(CHANGED_RUN.message);
  // The panel now follows that market without reading it again, so that read's time stands.
  expect(getStatus).toHaveBeenCalledTimes(2);
});

it("shows the stopped note and no status time when the read after that refusal finds the run stopped", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(CHANGED_RUN)));
  const getStatus = vi.fn().mockResolvedValueOnce(armed({ paperArmId: "7" })).mockResolvedValue({ schema_version: "1", armed: false });
  render(<StatusPanel client={client({ getStatus })} />);
  await screen.findByTestId("paper-status-read");

  confirmClose();
  expect((await screen.findByTestId("paper-status-stopped-note")).textContent).toBe("Stopped trend-follow on kraken SUIUSD.");
  expect(screen.getByTestId("paper-status-stopped-note-beside").textContent).toBe("The close sent nothing.");
  expect(screen.queryByTestId("paper-status-read")).toBeNull();
});

it("never dates the status from an answer that arrives after a newer one, for another market", async () => {
  const first = held<PaperStatus>();
  const getStatus = vi.fn().mockReturnValueOnce(first.promise).mockResolvedValueOnce(armed({ pair: "ETHUSD" }));
  const paper = client({ getStatus });
  const view = render(<StatusPanel client={paper} select={{ venue: "kraken", pair: "SUIUSD" }} />);
  now.mockReturnValue(T1);
  view.rerender(<StatusPanel client={paper} select={{ venue: "kraken", pair: "ETHUSD" }} />);
  await waitFor(() => expect(shownAt()).toBe(iso(T1)));

  now.mockReturnValue(T2);
  await act(async () => {
    first.resolve(armed());
  });
  expect(shownAt()).toBe(iso(T1));
  expect(screen.getByTestId("paper-status-pack").textContent).toContain("ETHUSD");
});

it("does not mark a status out of date by age alone, and is not announced to a screen reader", async () => {
  const getStatus = vi.fn().mockResolvedValue(armed());
  const paper = client({ getStatus });
  const view = render(<StatusPanel client={paper} />);
  const shown = await screen.findByTestId("paper-status-read");

  now.mockReturnValue(T0 + 7 * 24 * 3_600_000);
  view.rerender(<StatusPanel client={paper} />);
  expect(shown.textContent).toMatch(CURRENT);
  expect(shown.querySelector("time")?.dateTime).toBe(iso(T0));
  expect(shown.closest("[aria-live], [role='status'], [role='alert'], [role='log']")).toBeNull();
  expect(getStatus).toHaveBeenCalledTimes(1);
});

/** The run's controls, each sending one command; Raise stop and Close go through `fetch`. */
const PRESS: Record<string, () => void> = {
  "Pause new buys": () => fireEvent.click(screen.getByRole("button", { name: /^Pause new buys/ })),
  "Resume new buys": () => fireEvent.click(screen.getByRole("button", { name: "Resume new buys" })),
  "Stop paper run": () => fireEvent.click(screen.getByRole("button", { name: "Stop paper run" })),
  "Raise stop": () => {
    fireEvent.change(screen.getByTestId("paper-raise-stop-input"), { target: { value: "1.5" } });
    fireEvent.click(screen.getByTestId("paper-raise-stop-apply"));
  },
  Close: confirmClose,
};

/** Every command is refused the same way; only the one pressed is sent. */
function refusingWith(refusal: PaperCommandResult) {
  const sent = vi.fn().mockResolvedValue(answer(refusal));
  vi.stubGlobal("fetch", sent);
  return {
    sent,
    commands: {
      pauseEntries: vi.fn().mockResolvedValue(refusal),
      resumeEntries: vi.fn().mockResolvedValue(refusal),
      disarm: vi.fn().mockResolvedValue(refusal),
    },
  };
}

it.each([
  ["Pause new buys", "not_armed"],
  ["Resume new buys", "not_armed"],
  ["Stop paper run", "not_armed"],
  ["Raise stop", "not_armed"],
  ["Close", "not_armed"],
  ["Resume new buys", "stored_mode_not_paper"],
  ["Stop paper run", "stored_mode_not_paper"],
])("marks it out of date when %s is refused with %s, which says the run shown is gone", async (press, code) => {
  const refusal: PaperCommandResult = { schema_version: "1", ok: false, code, effect: "refused", message: `${code}: kraken SUIUSD` };
  const { sent, commands } = refusingWith(refusal);
  // Only a refused Close reads the market again; that read is still on its way here.
  const getStatus = vi.fn().mockResolvedValueOnce(armed()).mockReturnValue(new Promise<PaperStatus>(() => {}));
  render(<StatusPanel client={client({ getStatus, ...commands })} />);
  await screen.findByTestId("paper-status-read");

  now.mockReturnValue(T1);
  PRESS[press]();
  await screen.findByTestId("paper-status-error");
  expect(line().textContent).toMatch(because("the run shown has changed"));
  expect(shownAt()).toBe(iso(T0));
  expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries active");
  const calls = [...Object.values(commands), sent].reduce((total, fake) => total + fake.mock.calls.length, 0);
  expect(calls).toBe(1);
  expect(getStatus).toHaveBeenCalledTimes(press === "Close" ? 2 : 1);
});

it.each([
  ["Pause new buys", "invalid_request", "another paper command is updating config"],
  ["Resume new buys", "kill_switch_engaged", "new entries are frozen"],
  ["Stop paper run", "invalid_request", "another paper command is updating config"],
  ["Raise stop", "no_resting_stop", "No resting stop to raise: this run holds nothing."],
  ["Raise stop", "tick_running", "A check is running for this market right now. Try again in a moment."],
  ["Close", "nothing_to_close", "This strategy owns nothing on this pair. Nothing was sent."],
])("leaves it as it was when %s is refused with %s, which says nothing the status shows", async (press, code, message) => {
  const { commands } = refusingWith({ schema_version: "1", ok: false, code, effect: "refused", message });
  const getStatus = vi.fn().mockResolvedValue(armed());
  render(<StatusPanel client={client({ getStatus, ...commands })} />);
  await screen.findByTestId("paper-status-read");

  now.mockReturnValue(T1);
  PRESS[press]();
  await screen.findByTestId("paper-status-error");
  expect(line().textContent).toMatch(CURRENT);
  expect(shownAt()).toBe(iso(T0));
  expect(getStatus).toHaveBeenCalledTimes(1);
});

it("dates the run found after a stop from when that read was asked, then the followed market's own read from when it was asked", async () => {
  const follow = held<PaperStatus>();
  const followed = held<PaperStatus>();
  const other = { pair: "ETHUSD", pack_id: "mean-revert", paperArmId: "3" };
  const getStatus = vi.fn()
    .mockResolvedValueOnce(armed({ paperArmId: "7" }))
    .mockReturnValueOnce(follow.promise)
    .mockReturnValueOnce(followed.promise);
  const disarm = vi.fn().mockResolvedValue({ schema_version: "1", ok: true, code: "disarmed", effect: "changed", message: "disarmed kraken SUIUSD" });
  render(<StatusPanel client={client({ getStatus, disarm })} />);
  await screen.findByTestId("paper-status-read");

  now.mockReturnValue(T1);
  fireEvent.click(screen.getByRole("button", { name: "Stop paper run" }));
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
  expect(getStatus).toHaveBeenLastCalledWith(undefined);
  now.mockReturnValue(T2); // the answer is slow
  await act(async () => {
    follow.resolve(armed(other));
  });
  expect(screen.getByTestId("paper-status-stopped-note").textContent).toBe(
    "Stopped trend-follow on kraken SUIUSD. Showing mean-revert on kraken ETHUSD, still running.",
  );
  expect(screen.getByTestId("paper-status-pack").textContent).toContain("ETHUSD");
  expect(shownAt()).toBe(iso(T1));

  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(3));
  expect(getStatus).toHaveBeenLastCalledWith({ venue: "kraken", pair: "ETHUSD" });
  now.mockReturnValue(T3);
  await act(async () => {
    followed.resolve(armed(other));
  });
  expect(shownAt()).toBe(iso(T2));
  expect(disarm).toHaveBeenCalledTimes(1);
});

it("dates the run an arm started from when the read after that arm was asked", async () => {
  const afterArm = held<PaperStatus>();
  const getStatus = vi.fn().mockResolvedValueOnce({ schema_version: "1", armed: false }).mockReturnValueOnce(afterArm.promise);
  const arm = vi.fn().mockResolvedValue({ schema_version: "1", ok: true, code: "armed", effect: "changed", message: "armed kraken SUIUSD" });
  const listOwnedDrafts = vi.fn().mockResolvedValue([
    {
      schema_version: "1",
      strategy_id: "strat-1",
      revision_id: "rev-2",
      parent_revision_id: null,
      state: "validated",
      runnable: true,
      created_at: "2026-12-01T00:00:00Z",
      id: "trend-follow",
      label: "Trend follow",
      pair: "SUIUSD",
      timeframe: "1h",
    },
  ]);
  render(<StatusPanel client={client({ getStatus, arm, listOwnedDrafts })} />);
  fireEvent.change(await screen.findByTestId("paper-arm-revision"), { target: { value: "rev-2" } });
  fireEvent.change(screen.getByTestId("paper-arm-balance"), { target: { value: "250" } });

  now.mockReturnValue(T1);
  fireEvent.click(screen.getByRole("button", { name: /start paper run/i }));
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
  expect(arm).toHaveBeenCalledTimes(1);
  now.mockReturnValue(T2); // the answer is slow
  await act(async () => {
    afterArm.resolve(armed());
  });
  expect(shownAt()).toBe(iso(T1));
  expect(line().textContent).toMatch(CURRENT);
});

it("dates the read after a close that changed something from when it was asked", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(CLOSE_CHANGED)));
  const reread = held<PaperStatus>();
  const getStatus = vi.fn().mockResolvedValueOnce(armed()).mockReturnValueOnce(reread.promise);
  render(<StatusPanel client={client({ getStatus })} />);
  await screen.findByTestId("paper-status-read");

  now.mockReturnValue(T1);
  confirmClose();
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
  expect(line().textContent).toMatch(because("a refused command may have changed it"));
  now.mockReturnValue(T2); // the answer is slow
  await act(async () => {
    reread.resolve(armed({ entries_paused: true }));
  });
  expect(shownAt()).toBe(iso(T1));
  expect(line().textContent).toMatch(CURRENT);
  expect(screen.getByTestId("paper-status-error").textContent).toBe(CLOSE_CHANGED.message);
});

it("keeps saying why it is out of date when a later command clears the alert that said so", async () => {
  const getStatus = vi.fn().mockResolvedValueOnce(armed()).mockRejectedValueOnce(new Error("offline"));
  const pauseEntries = vi.fn().mockResolvedValue({
    schema_version: "1",
    ok: false,
    code: "invalid_request",
    effect: "refused",
    message: "another paper command is updating config",
  });
  render(<StatusPanel client={client({ getStatus, pauseEntries })} />);
  await screen.findByTestId("paper-status-read");
  fireEvent.click(screen.getByRole("button", { name: "Refresh status" }));
  await screen.findByTestId("paper-status-unknown");

  fireEvent.click(screen.getByRole("button", { name: /^Pause new buys/ }));
  expect((await screen.findByTestId("paper-status-error")).textContent).toBe("another paper command is updating config");
  expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
  expect(line().textContent).toMatch(because("the last status read failed"));
  expect(shownAt()).toBe(iso(T0));
  expect(getStatus).toHaveBeenCalledTimes(2);
});

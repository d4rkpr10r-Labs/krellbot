/**
 * A reply to one of Paper status's commands (Pause, Resume, Stop, Apply new
 * stop, Close position) that lands after the panel was asked for another
 * market: the Armed fleet table's Open detail, a link, Back or Forward. The
 * reply is not news there. It never brings the old market back, never reads
 * with the old selection, and never throws away the new market's own read:
 * the panel reads the market it now shows, after that read, and offers the
 * commands again only once a read that started after the reply (or after the
 * outcome went unknown) has landed. In time or late, confirmed or refused.
 *
 * Every client and `fetch` here is an in-memory fake whose answers the test
 * hands out. No engine state is touched and nothing leaves the process.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PAPER_COMMAND_REPLY_BOUND_MS, StatusPanel } from "./StatusPanel";
import { summarizePaperCommandRefusal } from "./paperCommandRefusalSummary";
import type { PaperClient, PaperCommandResult, PaperStatus, PaperStatusSelect } from "./client";

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const SUI: PaperStatusSelect = { venue: "kraken", pair: "SUIUSD" };
const ETH: PaperStatusSelect = { venue: "kraken", pair: "ETHUSD" };
const ARMED_SUI: PaperStatus = {
  schema_version: "1",
  armed: true,
  ...SUI,
  entries_paused: false,
  mode: "paper",
  pack_id: "trend-follow",
};
const ARMED_ETH: PaperStatus = {
  schema_version: "1",
  armed: true,
  ...ETH,
  entries_paused: false,
  mode: "paper",
  pack_id: "mean-revert",
};

const PAUSE = "Pause new buys (doesn't sell)";
const RESUME = "Resume new buys";
const STOP = "Stop paper run";

type Deferred<T> = { promise: Promise<T>; resolve: (value: T) => void };

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function ok(code: string): PaperCommandResult {
  return {
    schema_version: "1",
    code,
    ok: true,
    message: code,
    effect: "changed",
    revision_before: "a",
    revision_after: "b",
  };
}

const REFUSED: PaperCommandResult = {
  schema_version: "1",
  code: "not_armed",
  ok: false,
  message: "not armed: kraken SUIUSD",
};

/**
 * Two paper runs behind a wire the test controls. A status read answers with
 * the run it asks for (the first run for no market in particular), unless
 * the test holds reads for that market; every command, sent through the
 * client or through `fetch`, waits until the test answers it.
 */
function twoRuns() {
  const server: Record<string, PaperStatus> = { SUIUSD: ARMED_SUI, ETHUSD: ARMED_ETH };
  let hold: ((pair: string) => boolean) | null = null;
  const reads: string[] = [];
  const heldReads: Array<Deferred<PaperStatus>> = [];
  const commands: Array<{ name: string; answer: (result: PaperCommandResult) => void }> = [];
  const getStatus = vi.fn((select?: PaperStatusSelect): Promise<PaperStatus> => {
    const asked = select?.pair ?? "first";
    reads.push(asked);
    if (hold !== null && hold(asked)) {
      const read = deferred<PaperStatus>();
      heldReads.push(read);
      return read.promise;
    }
    return Promise.resolve(select === undefined ? ARMED_SUI : server[select.pair]);
  });
  const command = (name: string) =>
    vi.fn((): Promise<PaperCommandResult> => {
      const reply = deferred<PaperCommandResult>();
      commands.push({ name, answer: reply.resolve });
      return reply.promise;
    });
  // Apply new stop and Close position post through `fetch` themselves.
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit): Promise<Response> => {
      if (url !== "/api/v1/commands") {
        return new Promise<Response>(() => undefined);
      }
      const name = (JSON.parse(String(init?.body)) as { command: string }).command;
      const reply = deferred<Response>();
      commands.push({
        name,
        answer: (result) =>
          reply.resolve({ ok: true, status: 200, json: async () => result } as Response),
      });
      return reply.promise;
    }),
  );
  const getLeftInPlace = vi.fn(async () => []);
  const client = {
    getStatus,
    getLeftInPlace,
    pauseEntries: command("paper.pause_entries"),
    resumeEntries: command("paper.resume_entries"),
    disarm: command("paper.disarm"),
  };
  return {
    client: client as typeof client & PaperClient,
    reads,
    heldReads,
    commands,
    holdReads(which: ((pair: string) => boolean) | null): void {
      hold = which;
    },
  };
}

/** Let every promise chain that is ready run, without moving the clock. */
async function settle(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 20; i += 1) {
      await vi.advanceTimersByTimeAsync(0);
    }
  });
}

async function wait(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
  await settle();
}

function button(name: string): HTMLButtonElement {
  return screen.getByRole("button", { name }) as HTMLButtonElement;
}

/** Focus, then click: what a browser does when a button is pressed. */
function press(target: HTMLElement): void {
  target.focus();
  fireEvent.click(target);
}

function shownRun(): string {
  return screen.getByTestId("paper-status-pack").textContent ?? "";
}

function entries(): string {
  return screen.getByTestId("paper-status-entries").textContent ?? "";
}

/** Every command button the panel sends from, with what it needs typed first. */
function commandButtons(): HTMLButtonElement[] {
  return [
    button(PAUSE),
    button(RESUME),
    button(STOP),
    screen.getByTestId("paper-raise-stop-apply") as HTMLButtonElement,
    screen.getByTestId("paper-close-position-apply") as HTMLButtonElement,
  ];
}

/**
 * Every command is unavailable. Apply new stop and Close position also wait
 * for what they need typed, so it is typed first: only the wait may hold
 * them. The pair typed for Close is then put back as it was.
 */
function expectCommandsUnavailable(): void {
  const stop = screen.getByTestId("paper-raise-stop-input") as HTMLInputElement;
  const confirm = screen.getByTestId("paper-close-position-confirm") as HTMLInputElement;
  const typedPair = confirm.value;
  fireEvent.change(stop, { target: { value: "5" } });
  fireEvent.change(confirm, { target: { value: shownRun().split(" ").pop() ?? "" } });
  for (const control of commandButtons()) {
    expect(control.disabled).toBe(true);
  }
  fireEvent.change(confirm, { target: { value: typedPair } });
}

function expectRunControlsOffered(): void {
  for (const name of [PAUSE, RESUME, STOP]) {
    expect(button(name).disabled).toBe(false);
  }
}

function expectNothingSaidAboutTheReply(): void {
  expect(screen.queryByTestId("paper-status-confirmed-late")).toBeNull();
  expect(screen.queryByTestId("paper-status-error")).toBeNull();
  expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
  expect(screen.queryByTestId("paper-status-stopped-note")).toBeNull();
  expect(screen.queryByTestId("paper-raise-stop-ok")).toBeNull();
  expect(screen.queryByTestId("paper-close-position-ok")).toBeNull();
}

type Command = {
  label: string;
  sent: string;
  press: () => void;
  answer: PaperCommandResult;
};

const COMMANDS: Command[] = [
  { label: "Pause", sent: "paper.pause_entries", press: () => press(button(PAUSE)), answer: ok("entries_paused") },
  { label: "Resume", sent: "paper.resume_entries", press: () => press(button(RESUME)), answer: ok("entries_resumed") },
  { label: "Stop", sent: "paper.disarm", press: () => press(button(STOP)), answer: ok("disarmed") },
  {
    label: "Apply new stop",
    sent: "paper.raise_stop",
    press: () => {
      fireEvent.change(screen.getByTestId("paper-raise-stop-input"), { target: { value: "5" } });
      press(screen.getByTestId("paper-raise-stop-apply"));
    },
    answer: ok("stop_raised"),
  },
  {
    label: "Close position",
    sent: "positions.close",
    press: () => {
      fireEvent.change(screen.getByTestId("paper-close-position-confirm"), { target: { value: "SUIUSD" } });
      press(screen.getByTestId("paper-close-position-apply"));
    },
    answer: ok("position_closed"),
  },
];

const CASES = COMMANDS.flatMap((command) =>
  (["in time", "late"] as const).map((timing) => [command.label, timing, command] as const),
);

describe("a reply that lands after Paper status was asked for another market", () => {
  it.each(CASES)(
    "%s answered %s: the new market stays shown, is read after its own read, and nothing reads the old one",
    async (_label, timing, command) => {
      const wire = twoRuns();
      const view = render(<StatusPanel client={wire.client} select={SUI} />);
      await settle();
      expect(shownRun()).toBe("trend-follow on kraken SUIUSD");

      command.press();
      expect(wire.commands.map((sent) => sent.name)).toEqual([command.sent]);
      if (timing === "late") {
        await wait(PAPER_COMMAND_REPLY_BOUND_MS);
        expect(screen.getByTestId("paper-status-unknown")).toBeDefined();
      }

      // The person opens ETHUSD from the Armed fleet table; its read is slow.
      wire.holdReads((pair) => pair === "ETHUSD");
      view.rerender(<StatusPanel client={wire.client} select={ETH} />);
      await settle();
      expect(wire.reads).toEqual(["SUIUSD", "ETHUSD"]);

      // The reply lands before ETHUSD's read.
      wire.commands[0].answer(command.answer);
      await settle();
      // Nothing read the old market, and ETHUSD's own read is still the one awaited.
      expect(wire.reads).toEqual(["SUIUSD", "ETHUSD"]);
      expect(wire.client.getLeftInPlace).not.toHaveBeenCalled();
      expect(screen.queryByTestId("paper-status-confirmed-late")).toBeNull();
      expect(screen.queryByTestId("paper-status-stopped-note")).toBeNull();
      // The reply was not shown here: nothing is offered again before a read.
      expectCommandsUnavailable();

      // ETHUSD's read lands and is shown; only then does the panel read again.
      wire.heldReads[0].resolve({ ...ARMED_ETH, entries_paused: true });
      await settle();
      expect(shownRun()).toBe("mean-revert on kraken ETHUSD");
      expect(entries()).toBe("Entries paused");
      expect(wire.reads).toEqual(["SUIUSD", "ETHUSD", "ETHUSD"]);
      if (timing === "in time") {
        // That read began before the reply: the reply's own read reopens.
        expectCommandsUnavailable();
      } else {
        // That read began after the outcome went unknown.
        expectRunControlsOffered();
      }

      wire.heldReads[1].resolve(ARMED_ETH);
      await settle();
      expect(shownRun()).toBe("mean-revert on kraken ETHUSD");
      expect(entries()).toBe("Entries active");
      expectNothingSaidAboutTheReply();
      expectRunControlsOffered();
      expect(wire.reads).toEqual(["SUIUSD", "ETHUSD", "ETHUSD"]);
      expect(wire.commands).toHaveLength(1);
    },
  );

  it.each([
    ["a refusal", REFUSED],
    [
      "a close that changed state without selling",
      {
        schema_version: "1",
        code: "outcome_unknown",
        ok: false,
        effect: "changed",
        message: "The close's outcome is not known yet. It is never sent again.",
      } satisfies PaperCommandResult,
    ],
  ] as const)(
    "%s for the old market is not shown over the new one and reads only the new one",
    async (_answer, result) => {
      const wire = twoRuns();
      const view = render(<StatusPanel client={wire.client} select={SUI} />);
      await settle();
      COMMANDS[4].press();

      wire.holdReads((pair) => pair === "ETHUSD");
      view.rerender(<StatusPanel client={wire.client} select={ETH} />);
      await settle();
      wire.commands[0].answer(result);
      await settle();
      expect(wire.reads).toEqual(["SUIUSD", "ETHUSD"]);
      expect(screen.queryByTestId("paper-status-error")).toBeNull();
      expectCommandsUnavailable();

      wire.holdReads(null);
      wire.heldReads[0].resolve(ARMED_ETH);
      await settle();
      expect(shownRun()).toBe("mean-revert on kraken ETHUSD");
      expect(wire.reads).toEqual(["SUIUSD", "ETHUSD", "ETHUSD"]);
      expectNothingSaidAboutTheReply();
      expectRunControlsOffered();
      // The pair typed for the old market's close is not kept for another try.
      expect((screen.getByTestId("paper-close-position-confirm") as HTMLInputElement).value).toBe("");
    },
  );

  it("says an outcome that went unknown after the switch is about the run it was sent for", async () => {
    const wire = twoRuns();
    const view = render(<StatusPanel client={wire.client} select={SUI} />);
    await settle();
    press(button(PAUSE));
    view.rerender(<StatusPanel client={wire.client} select={ETH} />);
    await settle();
    expect(shownRun()).toBe("mean-revert on kraken ETHUSD");

    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    expect(screen.getByTestId("paper-status-unknown").textContent).toBe(
      "Pause new buys outcome unknown for trend-follow on kraken SUIUSD: no reply after 10 seconds. " +
        "Refresh status to see the server state before retrying.",
    );
    expectCommandsUnavailable();

    fireEvent.click(button("Refresh status"));
    await settle();
    expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
    expectRunControlsOffered();
    expect(wire.reads).toEqual(["SUIUSD", "ETHUSD", "ETHUSD"]);
    expect(wire.commands).toHaveLength(1);
  });

  it.each(COMMANDS.map((command) => [command.label, command] as const))(
    "%s confirmed after its outcome went unknown, for a run no longer shown, tells the rest of the workstation once",
    async (_label, command) => {
      const wire = twoRuns();
      const mutated = vi.fn();
      const view = render(<StatusPanel client={wire.client} select={SUI} onStatusMutated={mutated} />);
      await settle();
      command.press();
      await wait(PAPER_COMMAND_REPLY_BOUND_MS);
      expect(screen.getByTestId("paper-status-unknown")).toBeDefined();

      // The person opens ETHUSD from the Armed fleet table; its read is slow.
      wire.holdReads((pair) => pair === "ETHUSD");
      view.rerender(<StatusPanel client={wire.client} select={ETH} onStatusMutated={mutated} />);
      await settle();

      // The confirmation lands first: the Armed fleet table and the armed
      // records read again at once.
      wire.commands[0].answer(command.answer);
      await settle();
      expect(mutated).toHaveBeenCalledTimes(1);

      // ETHUSD's read offers the commands again, with nothing more to tell.
      wire.holdReads(null);
      wire.heldReads[0].resolve(ARMED_ETH);
      await settle();
      expectRunControlsOffered();
      expect(mutated).toHaveBeenCalledTimes(1);
      expect(wire.commands).toHaveLength(1);
    },
  );
});

describe("Paper status while a command for one run waits and the panel shows another", () => {
  it.each([
    ["Pause", PAUSE, "Pausing…"],
    ["Resume", RESUME, "Resuming…"],
    ["Stop", STOP, "Stopping…"],
  ] as const)("shows %s's busy label only on the run it was sent for", async (_label, name, busy) => {
    const wire = twoRuns();
    const view = render(<StatusPanel client={wire.client} select={SUI} />);
    await settle();
    press(button(name));
    expect(button(busy).disabled).toBe(true);

    // The person opens ETHUSD from the Armed fleet table while the command waits.
    view.rerender(<StatusPanel client={wire.client} select={ETH} />);
    await settle();
    expect(shownRun()).toBe("mean-revert on kraken ETHUSD");
    expect(screen.queryByRole("button", { name: busy })).toBeNull();
    // Its commands stay unavailable while that command waits.
    expect(button(name).disabled).toBe(true);

    // Back on the run it was sent for, the label shows again.
    view.rerender(<StatusPanel client={wire.client} select={SUI} />);
    await settle();
    expect(shownRun()).toBe("trend-follow on kraken SUIUSD");
    expect(button(busy).disabled).toBe(true);
    expect(wire.commands).toHaveLength(1);
  });

  it("says a status read is in progress while the commands wait for one after a reply", async () => {
    const wire = twoRuns();
    const view = render(<StatusPanel client={wire.client} select={SUI} />);
    await settle();
    press(button(PAUSE));
    wire.holdReads((pair) => pair === "ETHUSD");
    view.rerender(<StatusPanel client={wire.client} select={ETH} />);
    await settle();

    // The reply lands while ETHUSD's read is out: its own read waits for that one.
    wire.commands[0].answer(ok("entries_paused"));
    await settle();
    const controls = screen.getByRole("group", { name: "Control the run" });
    let reading = screen.getByTestId("paper-status-reading");
    expect(reading.textContent).toBe("Reading status after the reply to Pause new buys…");
    expect(reading.getAttribute("role")).toBe("status");
    expect(reading.textContent).not.toMatch(/fail|refus/i);
    expect(controls.contains(reading)).toBe(true);
    expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
    expectCommandsUnavailable();

    // ETHUSD is shown now, so the run the reply was for is named.
    wire.heldReads[0].resolve(ARMED_ETH);
    await settle();
    expect(shownRun()).toBe("mean-revert on kraken ETHUSD");
    reading = screen.getByTestId("paper-status-reading");
    expect(reading.textContent).toBe("Reading status after the reply to Pause new buys for trend-follow on kraken SUIUSD…");
    expectCommandsUnavailable();

    // The read that started after the reply lands: nothing is waited for.
    wire.heldReads[1].resolve(ARMED_ETH);
    await settle();
    expect(screen.queryByTestId("paper-status-reading")).toBeNull();
    expectRunControlsOffered();
    expect(wire.commands).toHaveLength(1);
  });

  it("reads again after a reply's read when the shell asks for current state while that read is out", async () => {
    const wire = twoRuns();
    const view = render(<StatusPanel client={wire.client} select={SUI} refreshKey={0} />);
    await settle();
    press(button(PAUSE));
    view.rerender(<StatusPanel client={wire.client} select={ETH} refreshKey={0} />);
    await settle();
    expect(shownRun()).toBe("mean-revert on kraken ETHUSD");

    // The Pause reply (for SUIUSD) lands; its read of ETHUSD is slow.
    wire.holdReads((pair) => pair === "ETHUSD");
    wire.commands[0].answer(ok("entries_paused"));
    await settle();
    expect(wire.reads).toEqual(["SUIUSD", "ETHUSD", "ETHUSD"]);

    // Meanwhile the Armed fleet table's row Pause on ETHUSD is confirmed,
    // and the shell asks every Run panel to read again.
    view.rerender(<StatusPanel client={wire.client} select={ETH} refreshKey={1} />);
    await settle();
    expect(wire.reads).toEqual(["SUIUSD", "ETHUSD", "ETHUSD"]);

    // The reply's read lands with what it read before that pause; the
    // shell's read follows it.
    wire.heldReads[0].resolve(ARMED_ETH);
    await settle();
    expect(wire.reads).toEqual(["SUIUSD", "ETHUSD", "ETHUSD", "ETHUSD"]);
    wire.heldReads[1].resolve({ ...ARMED_ETH, entries_paused: true });
    await settle();
    expect(shownRun()).toBe("mean-revert on kraken ETHUSD");
    expect(entries()).toBe("Entries paused");
    expectRunControlsOffered();
    expect(wire.commands).toHaveLength(1);
  });

  it("says a refusal for the run still shown after that same run was opened", async () => {
    const wire = twoRuns();
    const view = render(<StatusPanel client={wire.client} />);
    await settle();
    expect(shownRun()).toBe("trend-follow on kraken SUIUSD");
    press(button(PAUSE));

    // The person opens the same run from the Armed fleet table.
    view.rerender(<StatusPanel client={wire.client} select={SUI} />);
    await settle();
    expect(shownRun()).toBe("trend-follow on kraken SUIUSD");

    wire.commands[0].answer(REFUSED);
    await settle();
    expect(screen.getByTestId("paper-status-error").textContent).toBe(
      summarizePaperCommandRefusal("Pause new buys", REFUSED).label,
    );
    expectRunControlsOffered();
    expect(wire.commands).toHaveLength(1);
  });
});

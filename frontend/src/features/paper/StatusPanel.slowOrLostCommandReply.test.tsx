/**
 * A slow or lost reply to Pause, Resume or Stop (Run → Advanced → Paper
 * status). About 10 seconds after the press with no reply, the panel says
 * the outcome is unknown, right under the "Control the run" buttons, while
 * the request is left alone: sent once, never aborted, never sent again.
 * Refresh status reads on its own throughout, and only a read that started
 * after the outcome went unknown, and succeeded, offers the commands again.
 * A late reply shows its result while it is still the newest word on the
 * command; otherwise it only reads status again. Keyboard focus never drops
 * to the page: it stays with the press, on Refresh status, unless the person
 * moved it.
 *
 * Every client here is an in-memory fake whose replies the test hands out.
 * No engine state is touched and nothing leaves the process.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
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

const ARMED: PaperStatus = {
  schema_version: "1",
  armed: true,
  venue: "kraken",
  pair: "SUIUSD",
  entries_paused: false,
  mode: "paper",
  pack_id: "trend-follow",
};
const STOPPED: PaperStatus = { schema_version: "1", armed: false };
/** Another paper run, still going. */
const OTHER: PaperStatus = {
  schema_version: "1",
  armed: true,
  venue: "kraken",
  pair: "ETHUSD",
  entries_paused: false,
  mode: "paper",
  pack_id: "mean-revert",
};

const PAUSE = "Pause new buys (doesn't sell)";
const RESUME = "Resume new buys";
const STOP = "Stop paper run";

const PAUSE_UNKNOWN =
  "Pause new buys outcome unknown: no reply after 10 seconds. " +
  "Refresh status to see the server state before retrying.";
const STOP_LOST =
  "Stop paper run outcome unknown: Krellbot didn't answer. " +
  "Refresh status to see the server state before retrying.";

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

type Deferred<T> = {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason: unknown) => void;
};

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/**
 * A paper engine behind a wire the test controls: every command waits until
 * the test answers it, and status reads answer with ``server`` unless held.
 */
function fakeWire() {
  let server: PaperStatus = ARMED;
  let holding = false;
  const commands: Array<{ name: string; reply: Deferred<PaperCommandResult> }> = [];
  const heldReads: Array<Deferred<PaperStatus>> = [];
  const command = (name: string) =>
    vi.fn(() => {
      const reply = deferred<PaperCommandResult>();
      commands.push({ name, reply });
      return reply.promise;
    });
  const getStatus = vi.fn((): Promise<PaperStatus> => {
    if (holding) {
      const read = deferred<PaperStatus>();
      heldReads.push(read);
      return read.promise;
    }
    return Promise.resolve(server);
  });
  const client = {
    getStatus,
    pauseEntries: command("pause"),
    resumeEntries: command("resume"),
    disarm: command("disarm"),
  };
  return {
    client: client as typeof client & PaperClient,
    commands,
    heldReads,
    setServer(next: PaperStatus): void {
      server = next;
    },
    holdReads(on: boolean): void {
      holding = on;
    },
  };
}

/**
 * Two paper runs behind a wire the test controls: trend-follow on SUIUSD and
 * mean-revert on ETHUSD. A read for a market answers with that market; a read
 * for no market in particular answers with the first run still going, in
 * ``order``. Every command waits until the test answers it.
 */
function twoRunWire() {
  const server: Record<string, PaperStatus> = { SUIUSD: ARMED, ETHUSD: OTHER };
  let order = ["SUIUSD", "ETHUSD"];
  const commands: Array<{ name: string; reply: Deferred<PaperCommandResult> }> = [];
  const command = (name: string) =>
    vi.fn(() => {
      const reply = deferred<PaperCommandResult>();
      commands.push({ name, reply });
      return reply.promise;
    });
  const getStatus = vi.fn((select?: PaperStatusSelect): Promise<PaperStatus> => {
    if (select !== undefined) {
      return Promise.resolve(server[select.pair] ?? STOPPED);
    }
    return Promise.resolve(order.map((pair) => server[pair]).find((run) => run.armed === true) ?? STOPPED);
  });
  const client = {
    getStatus,
    pauseEntries: command("pause"),
    resumeEntries: command("resume"),
    disarm: command("disarm"),
  };
  return {
    client: client as typeof client & PaperClient,
    commands,
    server,
    setOrder(next: string[]): void {
      order = next;
    },
  };
}

/** Let every promise chain that is ready run, without moving the clock. */
async function settle(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 10; i += 1) {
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

function controls(): HTMLElement {
  return screen.getByRole("group", { name: "Control the run" });
}

/** Focus, then click: what a browser does when a button is pressed. */
function press(target: HTMLElement): void {
  target.focus();
  fireEvent.click(target);
}

async function renderArmed(wire: ReturnType<typeof fakeWire>, outside = false): Promise<void> {
  render(
    <>
      {outside ? <button type="button">Elsewhere</button> : null}
      <StatusPanel client={wire.client} />
    </>,
  );
  await settle();
  expect(within(controls()).getByRole("button", { name: PAUSE })).toBeDefined();
}

function expectCommandsUnavailable(): void {
  for (const name of [PAUSE, RESUME, STOP]) {
    expect(button(name).disabled).toBe(true);
  }
}

function expectCommandsOffered(): void {
  for (const name of [PAUSE, RESUME, STOP]) {
    expect(button(name).disabled).toBe(false);
  }
}

describe("a command with no reply", () => {
  it("says its outcome is unknown 10 seconds after it was sent, with the request still out and sent once", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    expect(wire.client.pauseEntries).toHaveBeenCalledTimes(1);

    await wait(PAPER_COMMAND_REPLY_BOUND_MS - 1);
    expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
    expect(button("Pausing…").disabled).toBe(true);

    await wait(1);
    const alert = screen.getByTestId("paper-status-unknown");
    expect(alert.textContent).toBe(PAUSE_UNKNOWN);
    expect(alert.getAttribute("role")).toBe("alert");
    // The busy label is no longer the only thing said.
    expect(screen.queryByRole("button", { name: "Pausing…" })).toBeNull();
    // Unknown is never a refusal, in words or in style.
    expect(screen.queryByTestId("paper-status-error")).toBeNull();
    expect(alert.className).not.toMatch(/error/);
    expect(alert.textContent).not.toMatch(/refus/i);
    // No optimistic change, and no read on its own.
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries active");
    expect(wire.client.getStatus).toHaveBeenCalledTimes(1);
    expectCommandsUnavailable();

    // The request is left alone: never sent again, however long it takes.
    await wait(10 * PAPER_COMMAND_REPLY_BOUND_MS);
    expect(wire.client.pauseEntries).toHaveBeenCalledTimes(1);
    expect(wire.commands).toHaveLength(1);
    expect(screen.getByTestId("paper-status-unknown").textContent).toBe(PAUSE_UNKNOWN);
  });

  it("says its outcome is unknown at once, in plain words, when the request fails", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(STOP));
    wire.commands[0].reply.reject(new TypeError("Failed to fetch"));
    await settle();

    const alert = screen.getByTestId("paper-status-unknown");
    expect(alert.textContent).toBe(STOP_LOST);
    expect(alert.textContent).not.toMatch(/Failed to fetch/);
    expect(screen.queryByTestId("paper-status-error")).toBeNull();
    // The run is still shown as it was last confirmed, never as stopped.
    expect(screen.getByTestId("paper-status-pack").textContent).toMatch(/trend-follow/);
    expect(screen.queryByTestId("paper-status-stopped-note")).toBeNull();
    expectCommandsUnavailable();
    expect(wire.client.disarm).toHaveBeenCalledTimes(1);
  });

  it("has nothing new to say when the request fails after the 10 seconds", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    wire.commands[0].reply.reject(new TypeError("Failed to fetch"));
    await settle();

    expect(screen.getAllByTestId("paper-status-unknown")).toHaveLength(1);
    expect(screen.getByTestId("paper-status-unknown").textContent).toBe(PAUSE_UNKNOWN);
    expect(wire.client.pauseEntries).toHaveBeenCalledTimes(1);
    expect(wire.client.getStatus).toHaveBeenCalledTimes(1);
  });

  it("says it under the Control the run buttons, once, before what the controls do", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(STOP));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);

    const group = controls();
    const alert = screen.getByTestId("paper-status-unknown");
    expect(screen.getAllByTestId("paper-status-unknown")).toHaveLength(1);
    expect(group.contains(alert)).toBe(true);
    const stop = within(group).getByRole("button", { name: STOP });
    expect(stop.compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const disclosure = within(group).getByTestId("paper-stop-run-disclosure");
    expect(alert.compareDocumentPosition(disclosure) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Refresh status, which the message names, stays with the panel's tools.
    expect(group.contains(button("Refresh status"))).toBe(false);
  });

  it("says a refusal in the same place under the buttons", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    wire.commands[0].reply.resolve(REFUSED);
    await settle();

    const refusal = screen.getByTestId("paper-status-error");
    expect(refusal.textContent).toBe(summarizePaperCommandRefusal("Pause new buys", REFUSED).label);
    expect(controls().contains(refusal)).toBe(true);
    // A refusal is an answer: the commands are offered again at once.
    expectCommandsOffered();
  });

  it("keeps Apply new stop and Close position unavailable too until a fresh read", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    fireEvent.change(screen.getByTestId("paper-raise-stop-input"), { target: { value: "5" } });
    fireEvent.change(screen.getByTestId("paper-close-position-confirm"), { target: { value: "SUIUSD" } });
    expect((screen.getByTestId("paper-raise-stop-apply") as HTMLButtonElement).disabled).toBe(false);
    expect((screen.getByTestId("paper-close-position-apply") as HTMLButtonElement).disabled).toBe(false);

    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    expect((screen.getByTestId("paper-raise-stop-apply") as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId("paper-close-position-apply") as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(button("Refresh status"));
    await settle();
    expect((screen.getByTestId("paper-raise-stop-apply") as HTMLButtonElement).disabled).toBe(false);
    expect((screen.getByTestId("paper-close-position-apply") as HTMLButtonElement).disabled).toBe(false);
  });

  it("gives Apply new stop the same bound, said in the panel's own place", async () => {
    const posts: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        posts.push(url);
        // The engine never answers.
        return new Promise<Response>(() => undefined);
      }),
    );
    const wire = fakeWire();
    await renderArmed(wire);
    fireEvent.change(screen.getByTestId("paper-raise-stop-input"), { target: { value: "5" } });
    fireEvent.click(screen.getByTestId("paper-raise-stop-apply"));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);

    const alert = screen.getByTestId("paper-status-unknown");
    expect(alert.textContent).toBe(
      "Raise stop outcome unknown: no reply after 10 seconds. " +
        "Refresh status to see the server state before retrying.",
    );
    expect(controls().contains(alert)).toBe(false);
    expectCommandsUnavailable();
    expect(posts.filter((url) => url === "/api/v1/commands")).toHaveLength(1);
  });

  it.each([
    [
      "no reply within 10 seconds",
      () => new Promise<Response>(() => undefined),
      "Close position outcome unknown: no reply after 10 seconds. " +
        "Refresh status to see the server state before retrying.",
    ],
    [
      "no reply at all",
      () => Promise.reject(new TypeError("Failed to fetch")),
      "Close position outcome unknown: Krellbot didn't answer. " +
        "Refresh status to see the server state before retrying.",
    ],
  ] as const)(
    "clears the pair typed for Close position when its outcome goes unknown (%s), so trying again needs it typed again",
    async (_case, reply, said) => {
      const posts: string[] = [];
      vi.stubGlobal(
        "fetch",
        vi.fn((url: string) => {
          posts.push(url);
          return url === "/api/v1/commands" ? reply() : new Promise<Response>(() => undefined);
        }),
      );
      const wire = fakeWire();
      await renderArmed(wire);
      const confirm = screen.getByTestId("paper-close-position-confirm") as HTMLInputElement;
      const close = screen.getByTestId("paper-close-position-apply") as HTMLButtonElement;
      fireEvent.change(confirm, { target: { value: "SUIUSD" } });
      fireEvent.click(close);
      await wait(PAPER_COMMAND_REPLY_BOUND_MS);

      expect(screen.getByTestId("paper-status-unknown").textContent).toBe(said);
      expect(confirm.value).toBe("");

      fireEvent.click(button("Refresh status"));
      await settle();
      expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
      expectCommandsOffered();
      // Offered again, but only once the pair is typed again on purpose.
      expect(close.disabled).toBe(true);
      fireEvent.change(confirm, { target: { value: "SUIUSD" } });
      expect(close.disabled).toBe(false);
      expect(posts.filter((url) => url === "/api/v1/commands")).toHaveLength(1);
    },
  );
});

describe("Refresh status while a command waits", () => {
  it("reads on its own while the command still waits for its reply", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    const refresh = button("Refresh status");
    expect(refresh.disabled).toBe(false);

    wire.setServer({ ...ARMED, entries_paused: true });
    fireEvent.click(refresh);
    expect(wire.client.getStatus).toHaveBeenCalledTimes(2);
    await settle();

    // The read landed without the command's reply; the command still waits.
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries paused");
    expect(button("Pausing…").disabled).toBe(true);
    expect(wire.client.pauseEntries).toHaveBeenCalledTimes(1);
  });

  it("offers the commands again only after a read that began after the unknown outcome succeeds", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    // A read that starts while the command still waits, and lands after
    // the outcome went unknown.
    wire.holdReads(true);
    fireEvent.click(button("Refresh status"));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    wire.holdReads(false);
    wire.heldReads[0].resolve(ARMED);
    await settle();

    expect(screen.getByTestId("paper-status-unknown").textContent).toBe(PAUSE_UNKNOWN);
    expectCommandsUnavailable();

    fireEvent.click(button("Refresh status"));
    await settle();
    expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
    expectCommandsOffered();
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries active");
    expect(wire.client.pauseEntries).toHaveBeenCalledTimes(1);
  });

  it("shows what that read says: a run stopped meanwhile shows as stopped", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(STOP));
    wire.commands[0].reply.reject(new TypeError("Failed to fetch"));
    await settle();

    wire.setServer(STOPPED);
    fireEvent.click(button("Refresh status"));
    await settle();
    expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
    expect(screen.getByTestId("paper-status-stopped-note").textContent).toBe(
      "Stopped trend-follow on kraken SUIUSD.",
    );
    expect(screen.getByTestId("paper-status-empty").textContent).toMatch(/Start a paper run/);
    expect(wire.client.disarm).toHaveBeenCalledTimes(1);
  });

  it.each([
    [
      STOP,
      (wire: ReturnType<typeof fakeWire>) => {
        wire.commands[0].reply.reject(new TypeError("Failed to fetch"));
        return settle();
      },
      "Stop paper run outcome still unknown: status refresh failed (Krellbot didn't answer). " +
        "Refresh status before retrying.",
    ],
    [
      PAUSE,
      (_wire: ReturnType<typeof fakeWire>) => wait(PAPER_COMMAND_REPLY_BOUND_MS),
      "Pause new buys outcome still unknown: status refresh failed (Krellbot didn't answer). " +
        "Refresh status before retrying.",
    ],
  ] as const)(
    "says, when a refresh fails, that %s's outcome is still unknown, and keeps the commands unavailable",
    async (pressed, goUnknown, said) => {
      const wire = fakeWire();
      await renderArmed(wire);
      press(button(pressed));
      await goUnknown(wire);

      wire.client.getStatus.mockImplementationOnce(() => Promise.reject(new TypeError("Failed to fetch")));
      fireEvent.click(button("Refresh status"));
      await settle();
      const alert = screen.getByTestId("paper-status-unknown");
      expect(alert.textContent).toBe(said);
      expect(screen.getAllByTestId("paper-status-unknown")).toHaveLength(1);
      expect(controls().contains(alert)).toBe(true);
      expectCommandsUnavailable();

      fireEvent.click(button("Refresh status"));
      await settle();
      expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
      expectCommandsOffered();
      expect(wire.commands).toHaveLength(1);
    },
  );

  it("keeps the usual words for a refresh that fails while a command still waits for its reply", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    wire.client.getStatus.mockImplementationOnce(() => Promise.reject(new TypeError("Failed to fetch")));
    fireEvent.click(button("Refresh status"));
    await settle();

    expect(screen.getByTestId("paper-status-unknown").textContent).toBe(
      "Status refresh failed: Krellbot didn't answer. The last confirmed state is shown; refresh to reconcile.",
    );
    expect(button("Pausing…").disabled).toBe(true);
  });

  it("gives a Refresh status pressed after the outcome went unknown its own read, after one already out", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    // A read that starts while Pause still waits, and is still out when the
    // outcome goes unknown.
    wire.holdReads(true);
    fireEvent.click(button("Refresh status"));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    expect(screen.getByTestId("paper-status-unknown").textContent).toBe(PAUSE_UNKNOWN);

    // The person does what the message says.
    fireEvent.click(button("Refresh status"));
    await settle();
    expect(wire.client.getStatus).toHaveBeenCalledTimes(2);

    wire.heldReads[0].resolve(ARMED);
    await settle();
    // That earlier read began before the outcome went unknown: it reopens
    // nothing, and the press's own read starts now.
    expectCommandsUnavailable();
    expect(wire.client.getStatus).toHaveBeenCalledTimes(3);

    wire.heldReads[1].resolve(ARMED);
    await settle();
    expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
    expectCommandsOffered();
    expect(wire.commands).toHaveLength(1);
  });
});

describe("an automatic re-read (Run selected again, or a fleet command)", () => {
  it("offers the commands again when it starts after the outcome went unknown", async () => {
    const wire = fakeWire();
    const view = render(<StatusPanel client={wire.client} refreshKey={0} />);
    await settle();
    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    expectCommandsUnavailable();

    wire.setServer({ ...ARMED, entries_paused: true });
    view.rerender(<StatusPanel client={wire.client} refreshKey={1} />);
    await settle();
    expect(wire.client.getStatus).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries paused");
    expectCommandsOffered();
    expect(wire.commands).toHaveLength(1);
  });

  it("is skipped while the command still waits for its reply, and so offers nothing", async () => {
    const wire = fakeWire();
    const view = render(<StatusPanel client={wire.client} refreshKey={0} />);
    await settle();
    press(button(PAUSE));
    view.rerender(<StatusPanel client={wire.client} refreshKey={1} />);
    await settle();
    expect(wire.client.getStatus).toHaveBeenCalledTimes(1);

    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    expect(screen.getByTestId("paper-status-unknown").textContent).toBe(PAUSE_UNKNOWN);
    expectCommandsUnavailable();
    expect(wire.client.getStatus).toHaveBeenCalledTimes(1);
  });
});

describe("a reply that comes after the outcome was shown as unknown", () => {
  it("shows a confirmed result, then reads status and offers the commands again", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);

    wire.setServer({ ...ARMED, entries_paused: true });
    wire.commands[0].reply.resolve(ok("entries_paused"));
    await settle();

    expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
    const confirmed = screen.getByTestId("paper-status-confirmed-late");
    expect(confirmed.textContent).toBe("Pause new buys confirmed. The reply came late.");
    expect(confirmed.getAttribute("role")).toBe("status");
    expect(controls().contains(confirmed)).toBe(true);
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries paused");
    expect(wire.client.getStatus).toHaveBeenCalledTimes(2);
    expectCommandsOffered();
    expect(wire.client.pauseEntries).toHaveBeenCalledTimes(1);
  });

  it("shows a refusal, then reads status and offers the commands again", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);

    wire.commands[0].reply.resolve(REFUSED);
    await settle();

    expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
    expect(screen.getByTestId("paper-status-error").textContent).toBe(
      summarizePaperCommandRefusal("Pause new buys", REFUSED).label,
    );
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries active");
    expect(wire.client.getStatus).toHaveBeenCalledTimes(2);
    expectCommandsOffered();
  });

  it.each([
    ["confirmed", ok("entries_paused")],
    ["refused", REFUSED],
  ] as const)("only reads status again when %s after a newer read", async (_answer, reply) => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    fireEvent.click(button("Refresh status"));
    await settle();
    expectCommandsOffered();

    const serverNow = { ...ARMED, entries_paused: reply.ok === true };
    wire.setServer(serverNow);
    wire.commands[0].reply.resolve(reply);
    await settle();

    // No stale message, and the state is what the re-read says.
    expect(screen.queryByTestId("paper-status-confirmed-late")).toBeNull();
    expect(screen.queryByTestId("paper-status-error")).toBeNull();
    expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
    expect(wire.client.getStatus).toHaveBeenCalledTimes(3);
    expect(screen.getByTestId("paper-status-entries").textContent).toBe(
      reply.ok === true ? "Entries paused" : "Entries active",
    );
    expectCommandsOffered();
  });

  it("only reads status again after a newer command, which keeps waiting for its own reply", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    fireEvent.click(button("Refresh status"));
    await settle();
    press(button(RESUME));
    expect(wire.commands.map((sent) => sent.name)).toEqual(["pause", "resume"]);

    wire.commands[0].reply.resolve(ok("entries_paused"));
    await settle();
    expect(screen.queryByTestId("paper-status-confirmed-late")).toBeNull();
    expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
    expect(button("Resuming…").disabled).toBe(true);
    expect(wire.client.getStatus).toHaveBeenCalledTimes(3);

    wire.commands[1].reply.resolve(ok("entries_resumed"));
    await settle();
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries active");
    expectCommandsOffered();
    expect(wire.client.pauseEntries).toHaveBeenCalledTimes(1);
    expect(wire.client.resumeEntries).toHaveBeenCalledTimes(1);
  });

  it("says once that a late Stop went through, and nothing about it under the run still going", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(STOP));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);

    // The engine stopped SUIUSD; ETHUSD is still running.
    wire.setServer(OTHER);
    wire.commands[0].reply.resolve(ok("disarmed"));
    await settle();

    expect(screen.getByTestId("paper-status-stopped-note").textContent).toBe(
      "Stopped trend-follow on kraken SUIUSD. Showing mean-revert on kraken ETHUSD, still running.",
    );
    expect(screen.getByTestId("paper-status-pack").textContent).toBe("mean-revert on kraken ETHUSD");
    expect(screen.queryByTestId("paper-status-confirmed-late")).toBeNull();
    expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
    expectCommandsOffered();

    fireEvent.click(button("Refresh status"));
    await settle();
    expect(screen.queryByTestId("paper-status-confirmed-late")).toBeNull();
    expect(wire.commands).toHaveLength(1);
  });

  it("takes a late confirmation away once the panel shows another run", async () => {
    const wire = fakeWire();
    const view = render(<StatusPanel client={wire.client} select={{ venue: "kraken", pair: "SUIUSD" }} />);
    await settle();
    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    wire.setServer({ ...ARMED, entries_paused: true });
    wire.commands[0].reply.resolve(ok("entries_paused"));
    await settle();
    expect(screen.getByTestId("paper-status-confirmed-late").textContent).toBe(
      "Pause new buys confirmed. The reply came late.",
    );

    wire.setServer(OTHER);
    view.rerender(<StatusPanel client={wire.client} select={{ venue: "kraken", pair: "ETHUSD" }} />);
    await settle();
    expect(screen.getByTestId("paper-status-pack").textContent).toBe("mean-revert on kraken ETHUSD");
    expect(screen.queryByTestId("paper-status-confirmed-late")).toBeNull();
  });

  it("takes a refusal away once the panel shows another run", async () => {
    const wire = fakeWire();
    const view = render(<StatusPanel client={wire.client} select={{ venue: "kraken", pair: "SUIUSD" }} />);
    await settle();
    press(button(PAUSE));
    wire.commands[0].reply.resolve(REFUSED);
    await settle();
    expect(controls().contains(screen.getByTestId("paper-status-error"))).toBe(true);

    wire.setServer(OTHER);
    view.rerender(<StatusPanel client={wire.client} select={{ venue: "kraken", pair: "ETHUSD" }} />);
    await settle();
    expect(screen.getByTestId("paper-status-pack").textContent).toBe("mean-revert on kraken ETHUSD");
    expect(screen.queryByTestId("paper-status-error")).toBeNull();
  });

  it("never lets a read that began before a late confirmation overwrite it or offer the commands again", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    // A read starts after the outcome went unknown, before the engine paused.
    wire.holdReads(true);
    fireEvent.click(button("Refresh status"));
    await settle();
    expect(wire.client.getStatus).toHaveBeenCalledTimes(2);

    wire.commands[0].reply.resolve(ok("entries_paused"));
    await settle();
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries paused");
    expect(screen.getByTestId("paper-status-confirmed-late").textContent).toBe(
      "Pause new buys confirmed. The reply came late.",
    );
    expectCommandsUnavailable();

    // The earlier read lands, with the state from before the pause.
    wire.heldReads[0].resolve(ARMED);
    await settle();
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries paused");
    expect(screen.getByTestId("paper-status-confirmed-late")).toBeDefined();
    expectCommandsUnavailable();
    // The reply's own read started as soon as the reply was shown.
    expect(wire.client.getStatus).toHaveBeenCalledTimes(3);

    wire.heldReads[1].resolve({ ...ARMED, entries_paused: true });
    await settle();
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries paused");
    expectCommandsOffered();
    expect(wire.commands).toHaveLength(1);
  });

  it.each(["in time", "late"] as const)(
    "applies nothing to a new panel from a reply to a panel that is gone (%s), and sends nothing again",
    async (timing) => {
      const wire = fakeWire();
      const gone = render(<StatusPanel client={wire.client} />);
      await settle();
      press(button(PAUSE));
      if (timing === "late") {
        await wait(PAPER_COMMAND_REPLY_BOUND_MS);
      }
      gone.unmount();

      render(<StatusPanel client={wire.client} />);
      await settle();
      expect(wire.client.getStatus).toHaveBeenCalledTimes(2);

      wire.setServer({ ...ARMED, entries_paused: true });
      wire.commands[0].reply.resolve(ok("entries_paused"));
      await settle();
      await wait(PAPER_COMMAND_REPLY_BOUND_MS);
      expect(wire.client.getStatus).toHaveBeenCalledTimes(2);
      expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries active");
      expect(screen.queryByTestId("paper-status-confirmed-late")).toBeNull();
      expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
      expectCommandsOffered();
      expect(wire.client.pauseEntries).toHaveBeenCalledTimes(1);
      expect(wire.commands).toHaveLength(1);
    },
  );

  it("changes nothing and reads nothing once the panel is gone", async () => {
    const wire = fakeWire();
    const view = render(<StatusPanel client={wire.client} />);
    await settle();
    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    view.unmount();

    wire.commands[0].reply.resolve(ok("entries_paused"));
    await settle();
    expect(wire.client.getStatus).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("paper-status-panel")).toBeNull();
  });
});

describe("keyboard focus around a command's outcome", () => {
  it("goes to Refresh status when the outcome is unknown and nothing moved it", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    const pause = button(PAUSE);
    press(pause);
    expect(document.activeElement).toBe(pause);

    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    expect(document.activeElement).toBe(button("Refresh status"));
  });

  it("stays with the press when the pressed control drops it to the page as it is disabled", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    const pause = button(PAUSE);
    press(pause);
    // Chromium moves focus off a focused button that becomes disabled, with
    // a focusout that names nowhere it went. jsdom keeps focus on a
    // disabled button, so only that event is replayed here; the e2e spec
    // stop-outcome-unknown-beside-controls checks the real drop.
    expect(pause.disabled).toBe(true);
    fireEvent.focusOut(pause, { relatedTarget: null });
    await settle();
    expect(document.activeElement).not.toBe(document.body);
    expect(document.activeElement).toBe(button("Refresh status"));

    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    expect(document.activeElement).toBe(button("Refresh status"));
  });

  it("goes to Refresh status when a refusal or a confirmation lands", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    wire.commands[0].reply.resolve(REFUSED);
    await settle();
    expect(document.activeElement).toBe(button("Refresh status"));

    press(button(RESUME));
    wire.commands[1].reply.resolve(ok("entries_resumed"));
    await settle();
    expect(document.activeElement).toBe(button("Refresh status"));
  });

  it("is left where the person moved it", async () => {
    const wire = fakeWire();
    await renderArmed(wire, true);
    press(button(PAUSE));
    const elsewhere = button("Elsewhere");
    elsewhere.focus();

    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    expect(document.activeElement).toBe(elsewhere);
    wire.commands[0].reply.resolve(REFUSED);
    await settle();
    expect(document.activeElement).toBe(elsewhere);
  });

  it("goes to the stopped note when a Stop is confirmed late", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(STOP));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    expect(document.activeElement).toBe(button("Refresh status"));

    wire.setServer(STOPPED);
    wire.commands[0].reply.resolve(ok("disarmed"));
    await settle();
    const note = screen.getByTestId("paper-status-stopped-note");
    expect(note.textContent).toBe("Stopped trend-follow on kraken SUIUSD.");
    expect(document.activeElement).toBe(note);
  });

  it("goes to the stopped note when Refresh status finds a Stop with a lost reply went through", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(STOP));
    wire.commands[0].reply.reject(new TypeError("Failed to fetch"));
    await settle();
    expect(document.activeElement).toBe(button("Refresh status"));

    wire.setServer(STOPPED);
    press(button("Refresh status"));
    await settle();
    expect(document.activeElement).toBe(screen.getByTestId("paper-status-stopped-note"));
  });
});

describe("the page around a command's outcome", () => {
  // jsdom has no scrolling; the panel's requests to scroll are recorded instead.
  const scrolls = vi.fn();
  beforeEach(() => {
    scrolls.mockClear();
    Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, writable: true, value: scrolls });
  });
  afterEach(() => {
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });

  it("brings what was said, and Refresh status, into view for a person who did not scroll", async () => {
    const wire = fakeWire();
    await renderArmed(wire);
    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);

    const said = screen.getByTestId("paper-status-unknown");
    expect(scrolls.mock.contexts).toContain(said);
    expect(scrolls.mock.contexts).toContain(button("Refresh status"));
  });

  it.each([
    ["a mouse wheel", () => fireEvent.wheel(document.body, { deltaY: 600 })],
    ["a touch", () => fireEvent.touchMove(document.body)],
    ["Page Down", () => fireEvent.keyDown(document.activeElement ?? document.body, { key: "PageDown" })],
  ] as const)("leaves the page where a person who scrolled away with %s put it", async (_how, scrollAway) => {
    const wire = fakeWire();
    await renderArmed(wire);
    const pause = button(PAUSE);
    press(pause);
    // Chromium drops focus from the disabled control; it goes on to Refresh status.
    fireEvent.focusOut(pause, { relatedTarget: null });
    await settle();
    expect(document.activeElement).toBe(button("Refresh status"));

    scrollAway();
    scrolls.mockClear();
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    expect(screen.getByTestId("paper-status-unknown").textContent).toBe(PAUSE_UNKNOWN);
    expect(scrolls).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(button("Refresh status"));

    // The late reply does not pull the page back either.
    wire.commands[0].reply.resolve(REFUSED);
    await settle();
    expect(screen.getByTestId("paper-status-error")).toBeDefined();
    expect(scrolls).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(button("Refresh status"));
  });
});

describe("an outcome that becomes known once the commands are offered again", () => {
  const SUI_SELECTED: PaperStatusSelect = { venue: "kraken", pair: "SUIUSD" };
  const STOPPED_SUI_SHOWING_ETH =
    "Stopped trend-follow on kraken SUIUSD. Showing mean-revert on kraken ETHUSD, still running.";

  it("tells the rest of the workstation once when a read offers the commands again after an unknown outcome", async () => {
    const wire = fakeWire();
    const mutated = vi.fn();
    render(<StatusPanel client={wire.client} onStatusMutated={mutated} />);
    await settle();
    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    expect(mutated).not.toHaveBeenCalled();

    wire.setServer({ ...ARMED, entries_paused: true });
    fireEvent.click(button("Refresh status"));
    await settle();
    expectCommandsOffered();
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries paused");
    // The Armed fleet table and the armed records read again, once.
    expect(mutated).toHaveBeenCalledTimes(1);

    // A read with nothing waiting on it has nothing to tell.
    fireEvent.click(button("Refresh status"));
    await settle();
    expect(mutated).toHaveBeenCalledTimes(1);
    expect(wire.commands).toHaveLength(1);
  });

  it("tells the rest of the workstation about a Pause confirmed after Refresh status offered the commands again", async () => {
    const wire = fakeWire();
    const mutated = vi.fn();
    render(<StatusPanel client={wire.client} onStatusMutated={mutated} />);
    await settle();
    press(button(PAUSE));
    await wait(PAPER_COMMAND_REPLY_BOUND_MS);
    fireEvent.click(button("Refresh status"));
    await settle();
    expectCommandsOffered();
    const toldBefore = mutated.mock.calls.length;

    wire.setServer({ ...ARMED, entries_paused: true });
    wire.commands[0].reply.resolve(ok("entries_paused"));
    await settle();
    expect(mutated).toHaveBeenCalledTimes(toldBefore + 1);
    expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries paused");
    expectCommandsOffered();
    expect(wire.commands).toHaveLength(1);
  });

  it.each([
    ["no run in particular", undefined],
    ["that run", SUI_SELECTED],
  ] as const)(
    "says a Stop confirmed after Refresh status offered the commands again went through, asked for %s, and tells the rest of the workstation",
    async (_asked, select) => {
      const wire = twoRunWire();
      const mutated = vi.fn();
      render(<StatusPanel client={wire.client} select={select} onStatusMutated={mutated} />);
      await settle();
      expect(screen.getByTestId("paper-status-pack").textContent).toBe("trend-follow on kraken SUIUSD");
      press(button(STOP));
      await wait(PAPER_COMMAND_REPLY_BOUND_MS);
      // The run still reads armed: the read offers the commands again.
      fireEvent.click(button("Refresh status"));
      await settle();
      expectCommandsOffered();
      const toldBefore = mutated.mock.calls.length;

      wire.server.SUIUSD = STOPPED;
      wire.commands[0].reply.resolve(ok("disarmed"));
      await settle();
      const note = screen.getByTestId("paper-status-stopped-note");
      expect(note.textContent).toBe(STOPPED_SUI_SHOWING_ETH);
      expect(screen.getByTestId("paper-status-pack").textContent).toBe("mean-revert on kraken ETHUSD");
      // Nothing moved focus since the press: the note takes it, as after Stop itself.
      expect(document.activeElement).toBe(note);
      expect(mutated.mock.calls.length).toBeGreaterThan(toldBefore);
      expectCommandsOffered();
      expect(wire.commands).toHaveLength(1);
    },
  );

  it.each([
    ["no run in particular", undefined, "mean-revert on kraken ETHUSD"],
    ["that run", SUI_SELECTED, "trend-follow on kraken SUIUSD"],
  ] as const)(
    "says nothing stopped when a Stop confirmed after Refresh status offered the commands again finds its market started again, asked for %s",
    async (_asked, select, shownAfter) => {
      const wire = twoRunWire();
      const mutated = vi.fn();
      render(<StatusPanel client={wire.client} select={select} onStatusMutated={mutated} />);
      await settle();
      press(button(STOP));
      await wait(PAPER_COMMAND_REPLY_BOUND_MS);
      fireEvent.click(button("Refresh status"));
      await settle();
      expectCommandsOffered();
      const toldBefore = mutated.mock.calls.length;

      // The Stop went through and SUIUSD was started again before its reply
      // landed; the engine now lists ETHUSD first.
      wire.setOrder(["ETHUSD", "SUIUSD"]);
      wire.commands[0].reply.resolve(ok("disarmed"));
      await settle();
      expect(screen.queryByTestId("paper-status-stopped-note")).toBeNull();
      expect(screen.getByTestId("paper-status-pack").textContent).toBe(shownAfter);
      expect(mutated.mock.calls.length).toBeGreaterThan(toldBefore);
      expectCommandsOffered();
      expect(wire.commands).toHaveLength(1);
    },
  );

  it.each(["slow", "lost"] as const)(
    "says a Stop whose reply is %s went through when Refresh status finds another run first, and tells the rest of the workstation",
    async (how) => {
      const wire = twoRunWire();
      const mutated = vi.fn();
      render(<StatusPanel client={wire.client} onStatusMutated={mutated} />);
      await settle();
      press(button(STOP));
      if (how === "lost") {
        wire.commands[0].reply.reject(new TypeError("Failed to fetch"));
        await settle();
      } else {
        await wait(PAPER_COMMAND_REPLY_BOUND_MS);
      }
      expect(screen.getByTestId("paper-status-unknown")).toBeDefined();
      expect(mutated).not.toHaveBeenCalled();

      wire.server.SUIUSD = STOPPED;
      fireEvent.click(button("Refresh status"));
      await settle();
      const note = screen.getByTestId("paper-status-stopped-note");
      expect(note.textContent).toBe(STOPPED_SUI_SHOWING_ETH);
      expect(screen.getByTestId("paper-status-pack").textContent).toBe("mean-revert on kraken ETHUSD");
      expect(screen.queryByTestId("paper-status-unknown")).toBeNull();
      expect(document.activeElement).toBe(note);
      expect(mutated).toHaveBeenCalledTimes(1);
      expectCommandsOffered();
      expect(wire.commands).toHaveLength(1);
    },
  );

  it.each([
    ["slow", "no reply after 10 seconds"],
    ["lost", "Krellbot didn't answer"],
  ] as const)(
    "keeps saying a Stop's outcome is unknown when Refresh status finds another run first and the Stop's own run still reads armed (%s)",
    async (how, why) => {
      const wire = twoRunWire();
      render(<StatusPanel client={wire.client} />);
      await settle();
      press(button(STOP));
      if (how === "lost") {
        wire.commands[0].reply.reject(new TypeError("Failed to fetch"));
        await settle();
      } else {
        await wait(PAPER_COMMAND_REPLY_BOUND_MS);
      }

      // SUIUSD is still armed; the engine now lists ETHUSD first.
      wire.setOrder(["ETHUSD", "SUIUSD"]);
      const unknown =
        `Stop paper run outcome unknown for trend-follow on kraken SUIUSD: ${why}. ` +
        "Refresh status to see the server state before retrying.";
      for (let round = 0; round < 2; round += 1) {
        fireEvent.click(button("Refresh status"));
        await settle();
        expect(screen.getByTestId("paper-status-pack").textContent).toBe("mean-revert on kraken ETHUSD");
        expect(screen.queryByTestId("paper-status-stopped-note")).toBeNull();
        expect(screen.getByTestId("paper-status-unknown").textContent).toBe(unknown);
        // The read landed: nothing waits on it.
        expectCommandsOffered();
      }
      expect(wire.commands).toHaveLength(1);
    },
  );
});

describe("a Stop confirmed after its run was opened again", () => {
  it("shows that run when it is opened once more after it started again", async () => {
    const wire = twoRunWire();
    const sui: PaperStatusSelect = { venue: "kraken", pair: "SUIUSD" };
    const view = render(<StatusPanel client={wire.client} />);
    await settle();
    press(button(STOP));
    // The person opens the same run from the Armed fleet table while Stop waits.
    view.rerender(<StatusPanel client={wire.client} select={sui} selectRequest={1} />);
    await settle();

    wire.server.SUIUSD = STOPPED;
    wire.commands[0].reply.resolve(ok("disarmed"));
    await settle();
    expect(screen.getByTestId("paper-status-stopped-note").textContent).toBe(
      "Stopped trend-follow on kraken SUIUSD. Showing mean-revert on kraken ETHUSD, still running.",
    );
    expect(screen.getByTestId("paper-status-pack").textContent).toBe("mean-revert on kraken ETHUSD");

    // SUIUSD starts again, and the person opens it from the fleet once more.
    wire.server.SUIUSD = ARMED;
    view.rerender(<StatusPanel client={wire.client} select={sui} selectRequest={2} />);
    await settle();
    expect(screen.getByTestId("paper-status-pack").textContent).toBe("trend-follow on kraken SUIUSD");
    expect(wire.commands).toHaveLength(1);
  });
});

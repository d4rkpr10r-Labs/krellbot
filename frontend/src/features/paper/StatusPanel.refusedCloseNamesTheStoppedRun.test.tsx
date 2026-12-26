/**
 * A close refused because the run shown was stopped (`not_armed`) or stopped
 * or armed again (`paper_run_changed`) reads that run's own market again,
 * whatever is selected, and decides from it:
 *
 * - the same run (venue, pair, mode, pack and arm number): nothing changes;
 * - a run armed there now (a stop and an arm, or a revision applied in
 *   place): the panel stays on that market, so its later reads and commands
 *   do too, without reading it a second time, and says the run was replaced
 *   and the close sent nothing, never "Stopped";
 * - nothing armed there: the run stopped, and the panel follows another run
 *   as after its own Stop; either way it says the close sent nothing;
 * - the read fails: it claims nothing and keeps the refusal.
 *
 * The note takes focus, as after the panel's own Stop, unless the person
 * moved it. The refusal's words ("this venue and pair") stay only beside a
 * run armed again on that market after `paper_run_changed`, and never under
 * another market.
 *
 * `fetch` is an in-memory vi.fn() fake answering by market; status, health and
 * position go through the real HTTP client, so the arm number is read from its
 * header as the workstation reads it.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import { createHttpClient, type PaperClient } from "./client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** `check` is the run's health state, so each run's health reads differently. */
type Run = { pair: string; pack_id: string; arm: string | null; mode?: string; check?: string };

const A: Run = { pair: "SUIUSD", pack_id: "trend-follow", arm: "7" };
const A_AGAIN: Run = { ...A, arm: "8", check: "waiting" };
const B: Run = { pair: "ETHUSD", pack_id: "mean-revert", arm: "3", check: "filled" };
const SUI = { venue: "kraken", pair: "SUIUSD" };

const CHANGED =
  "The paper run you reviewed was stopped or armed again, so nothing was cancelled or sold. If a run is armed on this venue and pair now, review it, then confirm the close again.";
const NOT_ARMED = "No strategy is armed on this venue and pair.";
const REFUSALS = {
  not_armed: { ok: false, code: "not_armed", effect: "refused", message: NOT_ARMED },
  paper_run_changed: { ok: false, code: "paper_run_changed", effect: "refused", message: CHANGED },
} as const;
type Code = keyof typeof REFUSALS;

const REPLACED = (label: string) =>
  `The run you reviewed was replaced, so the close sent nothing. Showing ${label}, armed there now.`;
const CLOSED =
  "Position closed: only this strategy's quantity was sold, after its stop was cancelled. New buys stay paused until you resume them, or stop the run and arm it again.";
/** Answers to the commands after the refused close. */
const LATER: Record<string, Record<string, unknown>> = {
  "positions.close": { ok: true, code: "position_closed", effect: "changed", message: CLOSED },
  "paper.pause_entries": { ok: true, code: "entries_paused", effect: "changed", message: "New buys paused." },
};

type Options = {
  /** Status reads that fail once the close is answered: a market's own read, or the read for no market. */
  failAfterClose?: "reviewed" | "any-run";
  /** The close's answer waits until this resolves. */
  holdClose?: Promise<void>;
  /** The status read of SUIUSD once the close is answered waits until this resolves. */
  holdReviewed?: Promise<void>;
};

/** Armed runs in the order the engine keeps them; a status read with no market gets the first. */
function workstation(code: Code, runs: Run[], meanwhile: (runs: Run[]) => Run[], options: Options = {}) {
  const server = { runs, sent: 0, answered: false };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/v1/commands") {
        server.sent += 1;
        if (server.sent > 1) {
          return Response.json(LATER[JSON.parse(String(init?.body)).command]);
        }
        server.runs = meanwhile(server.runs);
        await options.holdClose;
        server.answered = true;
        return Response.json(REFUSALS[code]);
      }
      const { pathname, searchParams } = new URL(url, "http://127.0.0.1");
      const asked = searchParams.get("pair");
      const run = asked === null ? server.runs[0] : server.runs.find((row) => row.pair === asked);
      if (pathname === "/api/v1/paper/health") {
        return Response.json(
          run === undefined ? { armed: false } : { armed: true, venue: "kraken", pair: run.pair, pack_id: run.pack_id, state: run.check ?? "checked" },
        );
      }
      if (pathname === "/api/v1/paper/position") {
        const owned = run === undefined ? {} : { venue: "kraken", pair: run.pair, mode: run.mode ?? "paper", free_cash: "100", holdings: [{ symbol: run.pair.replace(/USD$/, ""), qty: "1" }] };
        return Response.json({ schema_version: "1", armed: run !== undefined, ...owned });
      }
      if (server.answered && options.failAfterClose === (asked === null ? "any-run" : "reviewed")) {
        throw new TypeError("Failed to fetch");
      }
      if (server.answered && asked === A.pair) {
        await options.holdReviewed;
      }
      if (run === undefined) {
        return Response.json({ schema_version: "1", armed: false });
      }
      const { arm, check: _check, ...rest } = run;
      const body = { schema_version: "1", armed: true, venue: "kraken", mode: "paper", entries_paused: false, ...rest };
      return Response.json(body, { headers: arm === null ? {} : { "X-Krellbot-Paper-Arm": arm } });
    }),
  );
  const http = createHttpClient();
  const getStatus = vi.fn(http.getStatus);
  const client = { getStatus, getHealth: http.getHealth, getPosition: http.getPosition, pauseEntries: http.pauseEntries };
  return { server, getStatus, client: client as unknown as PaperClient };
}

async function confirmClose(): Promise<HTMLElement> {
  fireEvent.click(await screen.findByRole("radio", { name: "Close position now" }));
  fireEvent.change(screen.getByTestId("paper-close-position-confirm"), { target: { value: "SUIUSD" } });
  const close = screen.getByRole("button", { name: "Close position" });
  close.focus();
  fireEvent.click(close);
  return close;
}

async function opened(client: PaperClient, getStatus: ReturnType<typeof vi.fn>, selected: boolean): Promise<void> {
  render(<StatusPanel client={client} select={selected ? { venue: "kraken", pair: "SUIUSD" } : undefined} />);
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(1));
  expect(shownPack()).toContain("SUIUSD");
}

const shownPack = () => screen.getByTestId("paper-status-pack").textContent;
/** The URLs fetched under one path, in order. */
const fetched = (path: string) =>
  vi.mocked(fetch).mock.calls.map(([url]) => String(url)).filter((url) => url.split("?")[0] === path);
/** Nothing is in flight: Refresh status can be pressed again. */
const idle = () => expect((screen.getByRole("button", { name: "Refresh status" }) as HTMLButtonElement).disabled).toBe(false);
const without = (pair: string) => (rows: Run[]) => rows.filter((row) => row.pair !== pair);
const EVERY = [
  { code: "not_armed" as const, selected: false },
  { code: "paper_run_changed" as const, selected: false },
  { code: "not_armed" as const, selected: true },
  { code: "paper_run_changed" as const, selected: true },
];

it.each(EVERY)(
  "stays on the reviewed market when the run there was armed again behind another, and never says it stopped ($code, market selected: $selected)",
  async ({ code, selected }) => {
    // A is stopped and armed again as arm 8, so the engine now keeps B first.
    const { server, getStatus, client } = workstation(code, [A, B], (rows) => [...without(A.pair)(rows), A_AGAIN]);
    await opened(client, getStatus, selected);

    await confirmClose();

    const note = await screen.findByTestId("paper-status-stopped-note");
    expect(note.textContent).toBe(REPLACED("trend-follow on kraken SUIUSD"));
    await waitFor(() => expect(document.activeElement).toBe(note));
    // The reviewed market only: following it, with nothing selected, reads it no second time.
    expect(getStatus.mock.calls.slice(1)).toEqual([[SUI]]);
    expect(shownPack()).toContain("SUIUSD");
    expect(note.textContent).not.toMatch(/stopped/i);
    const confirm = screen.getByTestId("paper-close-position-confirm") as HTMLInputElement;
    expect(confirm.value).toBe("");
    expect((screen.getByRole("button", { name: "Close position" }) as HTMLButtonElement).disabled).toBe(true);
    // The refusal's words hold beside the run armed there now only after `paper_run_changed`.
    expect(screen.queryByTestId("paper-status-error")?.textContent ?? null).toBe(code === "paper_run_changed" ? CHANGED : null);
    expect(screen.getByTestId("paper-status-read").textContent).toMatch(/^Status read, as of /);
    expect(server.sent).toBe(1);
  },
);

it("names whatever is armed there now when the reviewed run was replaced by another strategy", async () => {
  const breakout: Run = { pair: "SUIUSD", pack_id: "breakout", arm: "9" };
  const { getStatus, client } = workstation("paper_run_changed", [A], () => [breakout]);
  await opened(client, getStatus, false);

  await confirmClose();

  expect((await screen.findByTestId("paper-status-stopped-note")).textContent).toBe(REPLACED("breakout on kraken SUIUSD"));
  expect(shownPack()).toContain("breakout");
});

it.each(EVERY)(
  "says the run stopped and the close sent nothing beside the run still going, without the refusal under it ($code, market selected: $selected)",
  async ({ code, selected }) => {
    const { server, getStatus, client } = workstation(code, [A, B], without(A.pair));
    await opened(client, getStatus, selected);

    await confirmClose();

    const note = await screen.findByTestId("paper-status-stopped-note");
    expect(note.textContent).toBe(
      "Stopped trend-follow on kraken SUIUSD. The close sent nothing. Showing mean-revert on kraken ETHUSD, still running.",
    );
    await waitFor(() => expect(document.activeElement).toBe(note));
    expect(getStatus).toHaveBeenNthCalledWith(2, { venue: "kraken", pair: "SUIUSD" });
    expect(getStatus).toHaveBeenNthCalledWith(3, undefined);
    await waitFor(() => expect(shownPack()).toContain("ETHUSD"));
    expect(screen.queryByTestId("paper-status-error")).toBeNull();
    expect(screen.queryByText(REFUSALS[code].message)).toBeNull();
    expect(server.sent).toBe(1);
  },
);

it.each(EVERY)(
  "says the run stopped, without the refusal, when nothing else runs ($code, market selected: $selected)",
  async ({ code, selected }) => {
    const { server, getStatus, client } = workstation(code, [A], without(A.pair));
    await opened(client, getStatus, selected);

    await confirmClose();

    const note = await screen.findByTestId("paper-status-stopped-note");
    expect(note.textContent).toBe("Stopped trend-follow on kraken SUIUSD.");
    const beside = screen.getByTestId("paper-status-stopped-note-beside");
    expect(beside.textContent).toBe("The close sent nothing.");
    expect(note.getAttribute("aria-describedby")).toBe(beside.id);
    await waitFor(() => expect(document.activeElement).toBe(note));
    expect(screen.queryByTestId("paper-close-position")).toBeNull();
    expect(screen.queryByTestId("paper-status-error")).toBeNull();
    expect(server.sent).toBe(1);
  },
);

it.each(EVERY)(
  "changes nothing when the read finds the same run still armed ($code, market selected: $selected)",
  async ({ code, selected }) => {
    const { server, getStatus, client } = workstation(code, [A, B], (rows) => rows);
    await opened(client, getStatus, selected);

    await confirmClose();

    expect((await screen.findByTestId("paper-status-error")).textContent).toBe(REFUSALS[code].message);
    await waitFor(() => expect(screen.getByTestId("paper-status-read").textContent).toMatch(/^Status read, as of /));
    expect(getStatus).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("paper-status-stopped-note")).toBeNull();
    expect(shownPack()).toContain("SUIUSD");
    expect(screen.getByTestId("paper-status-error").textContent).toBe(REFUSALS[code].message);
    expect(server.sent).toBe(1);
  },
);

it("treats a run with no arm number as the same run while its market, mode and pack hold, and as replaced once the pack changes", async () => {
  const legacy: Run = { ...A, arm: null };
  const same = workstation("paper_run_changed", [legacy], (rows) => rows);
  await opened(same.client, same.getStatus, false);
  await confirmClose();
  await waitFor(() => expect(same.getStatus).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(screen.getByTestId("paper-status-read").textContent).toMatch(/^Status read, as of /));
  expect(screen.queryByTestId("paper-status-stopped-note")).toBeNull();
  expect(screen.getByTestId("paper-status-error").textContent).toBe(CHANGED);
  cleanup();

  const other = workstation("paper_run_changed", [legacy], () => [{ ...legacy, pack_id: "breakout" }]);
  await opened(other.client, other.getStatus, false);
  await confirmClose();
  expect((await screen.findByTestId("paper-status-stopped-note")).textContent).toBe(REPLACED("breakout on kraken SUIUSD"));
});

it("counts a run whose mode changed as replaced, even with the same pack", async () => {
  // No arm number on either side (a live status never carries one), so only the mode tells them apart.
  const legacy: Run = { ...A, arm: null };
  const { getStatus, client } = workstation("paper_run_changed", [legacy], () => [{ ...legacy, mode: "live" }]);
  await opened(client, getStatus, false);

  await confirmClose();

  expect((await screen.findByTestId("paper-status-stopped-note")).textContent).toBe(REPLACED("trend-follow on kraken SUIUSD"));
  expect(screen.queryByTestId("paper-close-position")).toBeNull();
});

it.each([
  { code: "not_armed" as const, selected: false },
  { code: "paper_run_changed" as const, selected: true },
])("claims nothing and keeps the refusal when the reviewed market cannot be read ($code, market selected: $selected)", async ({ code, selected }) => {
  const { server, getStatus, client } = workstation(code, [A, B], without(A.pair), { failAfterClose: "reviewed" });
  await opened(client, getStatus, selected);

  await confirmClose();

  expect((await screen.findByTestId("paper-status-unknown")).textContent).toMatch(/^Status refresh failed/);
  expect(screen.getByTestId("paper-status-read").textContent).toMatch(/^Out of date: the last status read failed\. /);
  expect(screen.getByTestId("paper-status-error").textContent).toBe(REFUSALS[code].message);
  expect(screen.queryByTestId("paper-status-stopped-note")).toBeNull();
  expect(shownPack()).toContain("SUIUSD");
  expect(getStatus).toHaveBeenCalledTimes(2);
  expect(server.sent).toBe(1);
});

it("says only that the run stopped when the read for another run fails, and shows no other run", async () => {
  const { getStatus, client } = workstation("not_armed", [A, B], without(A.pair), { failAfterClose: "any-run" });
  await opened(client, getStatus, false);

  await confirmClose();

  expect((await screen.findByTestId("paper-status-stopped-note")).textContent).toBe("Stopped trend-follow on kraken SUIUSD.");
  expect(screen.getByTestId("paper-status-stopped-note-beside").textContent).toBe("The close sent nothing.");
  expect(getStatus).toHaveBeenCalledTimes(3);
  expect(screen.queryByTestId("paper-status-pack")).toBeNull();
  expect(screen.queryByTestId("paper-status-error")).toBeNull();
});

it("leaves focus where the person moved it while the close was answered", async () => {
  let answer!: () => void;
  const holdClose = new Promise<void>((resolve) => {
    answer = resolve;
  });
  const { getStatus, client } = workstation("paper_run_changed", [A, B], (rows) => [...without(A.pair)(rows), A_AGAIN], { holdClose });
  await opened(client, getStatus, false);

  await confirmClose();
  const elsewhere = document.body.appendChild(document.createElement("button"));
  elsewhere.textContent = "Elsewhere";
  elsewhere.focus();
  await act(async () => {
    answer();
  });

  expect((await screen.findByTestId("paper-status-stopped-note")).textContent).toBe(REPLACED("trend-follow on kraken SUIUSD"));
  expect(document.activeElement).toBe(elsewhere);
  elsewhere.remove();
});

it("keeps health, the owned position, Refresh, a second close and Pause on the run armed there now, with no market selected", async () => {
  const { server, getStatus, client } = workstation("paper_run_changed", [A, B], (rows) => [...without(A.pair)(rows), A_AGAIN]);
  await opened(client, getStatus, false);
  await waitFor(() => expect(screen.getByTestId("paper-run-health").textContent).toContain("Market checked. See the run history"));

  await confirmClose();

  expect((await screen.findByTestId("paper-status-stopped-note")).textContent).toBe(REPLACED("trend-follow on kraken SUIUSD"));
  // Read for SUIUSD, not for the first run listed (mean-revert on ETHUSD).
  await waitFor(() => expect(screen.getByTestId("paper-run-health").textContent).toContain("Waiting for the first market check."));
  await waitFor(() => expect(screen.getByTestId("paper-position").textContent).toContain("1 SUI"));
  expect(fetched("/api/v1/paper/health").at(-1)).toBe("/api/v1/paper/health?venue=kraken&pair=SUIUSD");
  expect(fetched("/api/v1/paper/position").at(-1)).toBe("/api/v1/paper/position?venue=kraken&pair=SUIUSD");
  expect(getStatus).toHaveBeenCalledTimes(2);

  fireEvent.click(screen.getByRole("button", { name: "Refresh status" }));
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(3));
  await waitFor(idle);
  expect(shownPack()).toContain("SUIUSD");
  expect(screen.getByTestId("paper-status-error").textContent).toBe(CHANGED);

  await confirmClose();
  expect((await screen.findByTestId("paper-close-position-ok")).textContent).toBe(CLOSED);
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(4));
  await waitFor(idle);
  expect(shownPack()).toContain("SUIUSD");
  expect(screen.getByTestId("paper-close-position-ok").textContent).toBe(CLOSED);

  fireEvent.click(screen.getByRole("button", { name: "Pause new buys (doesn't sell)" }));
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(5));
  await waitFor(idle);
  expect(shownPack()).toContain("SUIUSD");
  expect(screen.getByTestId("paper-position").textContent).toContain("1 SUI");

  expect(getStatus.mock.calls).toEqual([[undefined], [SUI], [SUI], [SUI], [SUI]]);
  expect(server.sent).toBe(3);
});

it("leaves no refusal under another market selected while the reviewed market is read", async () => {
  let release!: () => void;
  const holdReviewed = new Promise<void>((resolve) => {
    release = resolve;
  });
  const { getStatus, client } = workstation("paper_run_changed", [A, B], (rows) => [...without(A.pair)(rows), A_AGAIN], { holdReviewed });
  const view = render(<StatusPanel client={client} select={SUI} />);
  await waitFor(() => expect(shownPack()).toContain("SUIUSD"));

  await confirmClose();
  expect((await screen.findByTestId("paper-status-error")).textContent).toBe(CHANGED);
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
  view.rerender(<StatusPanel client={client} select={{ venue: "kraken", pair: "ETHUSD" }} />);
  await waitFor(() => expect(shownPack()).toContain("ETHUSD"));
  await act(async () => {
    release();
  });

  expect(shownPack()).toContain("ETHUSD");
  expect(screen.queryByTestId("paper-status-error")).toBeNull();
  expect(screen.queryByTestId("paper-status-stopped-note")).toBeNull();

  // The overtaken read leaves nothing to skip: choosing SUIUSD again reads it.
  view.rerender(<StatusPanel client={client} select={SUI} />);
  await waitFor(() => expect(shownPack()).toContain("SUIUSD"));
  expect(getStatus.mock.calls).toEqual([[SUI], [SUI], [{ venue: "kraken", pair: "ETHUSD" }], [SUI]]);
});

it("skips only the follow's own read: Run chosen again, a market picked and a remount all read", async () => {
  const { getStatus, client } = workstation("paper_run_changed", [A, B], (rows) => [...without(A.pair)(rows), A_AGAIN]);
  const view = render(<StatusPanel client={client} />);
  await waitFor(() => expect(shownPack()).toContain("SUIUSD"));
  await confirmClose();
  await screen.findByTestId("paper-status-stopped-note");
  await waitFor(() => expect(screen.getByTestId("paper-position").textContent).toContain("1 SUI"));
  expect(getStatus.mock.calls).toEqual([[undefined], [SUI]]);

  view.rerender(<StatusPanel client={client} refreshKey={1} />);
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(3));
  expect(getStatus).toHaveBeenLastCalledWith(SUI);
  await waitFor(idle);

  view.rerender(<StatusPanel client={client} refreshKey={1} select={{ venue: "kraken", pair: "ETHUSD" }} />);
  await waitFor(() => expect(shownPack()).toContain("ETHUSD"));
  view.rerender(<StatusPanel client={client} refreshKey={1} select={SUI} />);
  await waitFor(() => expect(shownPack()).toContain("SUIUSD"));
  expect(getStatus.mock.calls.slice(3)).toEqual([[{ venue: "kraken", pair: "ETHUSD" }], [SUI]]);

  view.unmount();
  render(<StatusPanel client={client} />);
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(6));
  expect(getStatus).toHaveBeenLastCalledWith(undefined);
});

it("still reads on StrictMode's second effect run, and still skips only the follow's own read", async () => {
  const { getStatus, client } = workstation("paper_run_changed", [A, B], (rows) => [...without(A.pair)(rows), A_AGAIN]);
  const view = render(
    <StrictMode>
      <StatusPanel client={client} />
    </StrictMode>,
  );
  await waitFor(() => expect(shownPack()).toContain("SUIUSD"));
  expect(getStatus.mock.calls).toEqual([[undefined], [undefined]]);

  await confirmClose();
  await screen.findByTestId("paper-status-stopped-note");
  await waitFor(() => expect(screen.getByTestId("paper-position").textContent).toContain("1 SUI"));
  expect(getStatus.mock.calls.slice(2)).toEqual([[SUI]]);

  view.rerender(
    <StrictMode>
      <StatusPanel client={client} select={{ venue: "kraken", pair: "ETHUSD" }} />
    </StrictMode>,
  );
  await waitFor(() => expect(shownPack()).toContain("ETHUSD"));
  expect(getStatus).toHaveBeenLastCalledWith({ venue: "kraken", pair: "ETHUSD" });
});

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import {
  HOLDOUT_LOCKS_UNREADABLE,
  createHttpClient,
  holdoutRevealWords,
  readHoldoutLocks,
  readPackStrategyId,
  type HoldoutLocks,
  type PackMarket,
} from "./client";
import { ResearchView, type ResearchClient } from "./ResearchView";

/**
 * A locked holdout is scored only by a recorded confirmation run (F23). The
 * Research holdout fields show the strategy's lock for the chosen market and
 * how many times it was revealed, read from
 * `GET /api/v1/research/holdout-locks/{strategy_id}`, and a confirmation run
 * is asked for explicitly, one run at a time.
 *
 * Transport note: the view tests use in-memory vi.fn() clients standing in
 * for the loopback API, and the client tests stub fetch. Every stamp below is
 * a synthetic fixture; nothing here is market performance.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

const HOUR_MS = 3_600_000;
// 2026-03-02T08:00:00Z and 2026-03-02T11:00:00Z: synthetic holdout bounds.
const HOLDOUT_FROM_MS = 1_772_438_400_000;
const HOLDOUT_TO_MS = HOLDOUT_FROM_MS + 3 * HOUR_MS;
const SUI: PackMarket = { venue: "kraken", pair: "SUIUSD" };
const BTC: PackMarket = { venue: "kraken", pair: "BTCUSD" };
const SHA = "ab".repeat(32);

function reveal(count: number) {
  return {
    count,
    revealed_at: "2026-11-30T10:00:00Z",
    revealed_by: "workstation",
    job_id: `job-${count}`,
    run_id: SHA,
    receipt_canonical_sha256: SHA,
    scored_from_ms: HOLDOUT_FROM_MS,
    scored_to_ms: HOLDOUT_TO_MS,
    prev_sha256: SHA,
    entry_sha256: SHA,
  };
}

function lockBody(
  reveals: number,
  { market = SUI, onJobs = reveals, tamper = false }: { market?: PackMarket; onJobs?: number; tamper?: boolean } = {},
) {
  return {
    schema_version: "1",
    strategy_id: "sma-cross",
    locks: [
      {
        strategy_id: "sma-cross",
        venue: market.venue,
        pair: market.pair,
        tf: "1h",
        holdout_from_ms: HOLDOUT_FROM_MS,
        holdout_to_ms: HOLDOUT_TO_MS,
        locked_at: "2026-11-29T09:00:00Z",
        locked_by_job_id: "job-lock",
        locked_by_run_id: SHA,
        lock_sha256: SHA,
        reveals: Array.from({ length: reveals }, (_unused, index) => reveal(index + 1)),
        reveal_count: reveals,
        job_record_reveal_count: onJobs,
      },
    ],
    missing_locks: [],
    reveals_missing: tamper,
  };
}

function locks(reveals: number, options?: Parameters<typeof lockBody>[1]): HoldoutLocks {
  const parsed = readHoldoutLocks(lockBody(reveals, options));
  if (parsed === null) throw new Error("fixture must parse");
  return parsed;
}

function makeClient(overrides: Partial<ResearchClient> = {}): ResearchClient {
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-confirm", state: "running" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue({ legacy_receipt: { pair: "SUIUSD" }, trace: [] }),
    getJob: vi.fn().mockResolvedValue({ id: "job-confirm", state: "succeeded" }),
    getResultDownload: vi.fn().mockResolvedValue(new Response("{}")),
    getPackMarkets: vi.fn().mockResolvedValue([SUI]),
    getStrategyId: vi.fn().mockResolvedValue("sma-cross"),
    getHoldoutLocks: vi.fn().mockResolvedValue(locks(2)),
    ...overrides,
  };
}

function fillAndRun(): void {
  fireEvent.change(screen.getByLabelText(/dataset path/i), {
    target: { value: "fixtures/synthetic.csv" },
  });
  fireEvent.change(screen.getByLabelText(/fee basis points/i), {
    target: { value: "10" },
  });
  fireEvent.change(screen.getByLabelText(/^from$/i), { target: { value: String(HOLDOUT_FROM_MS) } });
  fireEvent.change(screen.getByLabelText(/^to$/i), { target: { value: String(HOLDOUT_TO_MS) } });
  fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
}

function confirmationBox(): HTMLInputElement {
  return screen.getByRole("checkbox", { name: /confirmation run/i }) as HTMLInputElement;
}

describe("Research holdout fields: the locked holdout", () => {
  it("shows the strategy's lock for the chosen market and how many times it was revealed", async () => {
    const client = makeClient();
    render(<ResearchView client={client} revisionId="rev-7" />);

    const bounds = await screen.findByTestId("research-holdout-lock-bounds");
    expect(client.getStrategyId).toHaveBeenCalledWith("rev-7");
    expect(client.getHoldoutLocks).toHaveBeenCalledWith("sma-cross");
    expect(bounds.textContent).toBe(
      `Locked holdout · kraken SUIUSD 1h: ${plainTime(HOLDOUT_FROM_MS).text} → ${plainTime(HOLDOUT_TO_MS).text}`,
    );
    // The exact stamps stay one hover away.
    expect(bounds.getAttribute("title")).toBe(
      `${plainTime(HOLDOUT_FROM_MS).iso} → ${plainTime(HOLDOUT_TO_MS).iso}`,
    );
    expect(screen.getByTestId("research-holdout-reveals").textContent).toBe("Revealed 2 times");
    expect(screen.queryByTestId("research-holdout-lock-tamper")).toBeNull();
    // A lock is a record of dates and reveals, never a score.
    const panel = screen.getByTestId("research-holdout-lock");
    expect(panel.textContent).not.toMatch(/return|profit|equity|%/i);
  });

  it("says so when the strategy has no lock, and shows only the chosen market's lock", async () => {
    const none = makeClient({
      getHoldoutLocks: vi.fn().mockResolvedValue(readHoldoutLocks({ ...lockBody(0), locks: [] })),
    });
    render(<ResearchView client={none} revisionId="rev-8" />);
    expect((await screen.findByTestId("research-holdout-lock-none")).textContent).toBe(
      "No holdout locked yet. A run that succeeds with holdout dates locks them.",
    );
    expect(screen.queryByTestId("research-holdout-reveals")).toBeNull();
    cleanup();

    const other = makeClient({ getHoldoutLocks: vi.fn().mockResolvedValue(locks(1, { market: BTC })) });
    render(<ResearchView client={other} revisionId="rev-9" />);
    await screen.findByTestId("research-holdout-lock-none");
    expect(screen.queryByTestId("research-holdout-lock-bounds")).toBeNull();
  });

  it("warns when the lock file shows fewer reveals than the job records, and says it refuses nothing", async () => {
    const client = makeClient({
      getHoldoutLocks: vi.fn().mockResolvedValue(locks(1, { onJobs: 2, tamper: true })),
    });
    render(<ResearchView client={client} revisionId="rev-10" />);
    expect((await screen.findByTestId("research-holdout-lock-tamper")).textContent).toBe(
      "The lock file shows fewer reveals than this strategy's confirmation runs recorded. It may have been edited or deleted. This is a warning only: runs are not refused, and a lock with no reveals leaves no record to compare.",
    );
    expect(screen.getByTestId("research-holdout-reveals").textContent).toBe("Revealed 1 time");
  });

  it("says plainly that runs are refused while the lock file can't be read", async () => {
    const client = makeClient({
      getHoldoutLocks: vi.fn().mockResolvedValue(HOLDOUT_LOCKS_UNREADABLE),
    });
    render(<ResearchView client={client} revisionId="rev-13" />);
    const caution = await screen.findByTestId("research-holdout-lock-unreadable");
    expect(caution.textContent).toBe(
      "The holdout lock file can't be read, so research runs on this strategy are refused until it is restored.",
    );
    expect(caution.getAttribute("role")).toBe("status");
    expect(screen.queryByTestId("research-holdout-lock-bounds")).toBeNull();
    expect(screen.getByTestId("research-holdout-lock").textContent).not.toMatch(/unavailable/i);
  });

  it("reads no lock without a saved revision", () => {
    const client = makeClient();
    render(<ResearchView client={client} />);
    expect(screen.getByTestId("research-holdout-lock").textContent).toBe(
      "Holdout locks show here for a saved revision.",
    );
    expect(client.getStrategyId).not.toHaveBeenCalled();
    expect(client.getHoldoutLocks).not.toHaveBeenCalled();
  });
});

describe("Research holdout fields: a confirmation run", () => {
  it("asks for a confirmation run only when checked, for one run, and rereads the reveal count after it", async () => {
    const getHoldoutLocks = vi
      .fn()
      .mockResolvedValueOnce(locks(2))
      .mockResolvedValue(locks(3));
    const client = makeClient({ getHoldoutLocks });
    render(<ResearchView client={client} revisionId="rev-11" />);
    await screen.findByTestId("research-holdout-lock-bounds");

    expect(confirmationBox().checked).toBe(false);
    expect(screen.getByTestId("research-inuse-confirmation").textContent).toBe("no");
    fireEvent.click(confirmationBox());
    expect(screen.getByTestId("research-inuse-confirmation").textContent).toBe(
      "yes, scores the locked holdout",
    );

    fillAndRun();
    await waitFor(() => expect(client.submitRun).toHaveBeenCalledTimes(1));
    expect(client.submitRun).toHaveBeenCalledWith(expect.objectContaining({ confirmation: true }));
    // The next run is a development run unless it is checked again.
    await waitFor(() => expect(confirmationBox().checked).toBe(false));

    await screen.findByTestId("research-result");
    await waitFor(() =>
      expect(screen.getByTestId("research-holdout-reveals").textContent).toBe("Revealed 3 times"),
    );
    expect(getHoldoutLocks).toHaveBeenCalledTimes(2);

    // Unchecked, the request names no confirmation at all.
    fillAndRun();
    await waitFor(() => expect(client.submitRun).toHaveBeenCalledTimes(2));
    expect(Object.keys((client.submitRun as ReturnType<typeof vi.fn>).mock.calls[1][0])).not.toContain(
      "confirmation",
    );
  });

  it("disables a confirmation run, with the reason, when the chosen market has no lock", async () => {
    const getPackMarkets = vi.fn().mockResolvedValue([SUI, BTC]);
    const client = makeClient({ getPackMarkets, getHoldoutLocks: vi.fn().mockResolvedValue(locks(1, { market: BTC })) });
    render(<ResearchView client={client} revisionId="rev-14" />);
    await screen.findByTestId("research-holdout-lock-none");

    expect(confirmationBox().disabled).toBe(true);
    expect(screen.getByTestId("research-confirmation-note").textContent).toBe(
      "No holdout locked yet, so there is nothing to confirm.",
    );
    expect(confirmationBox().getAttribute("aria-describedby")).toBe("kbot-research-confirmation-note");
    fireEvent.click(confirmationBox());
    expect(confirmationBox().checked).toBe(false);
    expect(screen.getByTestId("research-inuse-confirmation").textContent).toBe("no");
    fillAndRun();
    await waitFor(() => expect(client.submitRun).toHaveBeenCalledTimes(1));
    expect(Object.keys((client.submitRun as ReturnType<typeof vi.fn>).mock.calls[0][0])).not.toContain(
      "confirmation",
    );

    // The market that has a lock can be confirmed.
    fireEvent.change(screen.getByRole("combobox", { name: /market/i }), { target: { value: "1" } });
    await screen.findByTestId("research-holdout-lock-bounds");
    expect(confirmationBox().disabled).toBe(false);
    expect(screen.getByTestId("research-confirmation-note").textContent).toBe(
      "Scores the locked holdout. Krellbot records every confirmation run as a reveal.",
    );
  });

  it("refuses swapped holdout bounds before sending anything", async () => {
    const client = makeClient();
    render(<ResearchView client={client} revisionId="rev-15" />);
    await screen.findByTestId("research-holdout-lock-bounds");
    fireEvent.change(screen.getByLabelText(/holdout from/i), { target: { value: String(HOLDOUT_TO_MS) } });
    fireEvent.change(screen.getByLabelText(/holdout to/i), { target: { value: String(HOLDOUT_FROM_MS) } });
    fillAndRun();
    expect((await screen.findByRole("alert")).textContent).toBe("Holdout from must be on or before holdout to");
    expect(client.submitRun).not.toHaveBeenCalled();

    // Equal bounds are one bar: a holdout, and sent.
    fireEvent.change(screen.getByLabelText(/holdout to/i), { target: { value: String(HOLDOUT_TO_MS) } });
    fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
    await waitFor(() => expect(client.submitRun).toHaveBeenCalledTimes(1));
    expect(client.submitRun).toHaveBeenCalledWith(
      expect.objectContaining({ holdoutFromMs: HOLDOUT_TO_MS, holdoutToMs: HOLDOUT_TO_MS }),
    );
  });

  it("keeps the confirmation run row a 44px touch target on a narrow screen", () => {
    const css = readFileSync(
      join(dirname(fileURLToPath(import.meta.url)), "ResearchView.signal.css"),
      "utf8",
    );
    const narrow = css.slice(css.indexOf("@media (max-width: 640px)"));
    expect(narrow).toMatch(/\.kbot-research__confirm\s*\{[^}]*min-height:\s*44px/);
  });

  it("keeps the confirmation control inside the holdout fields with its own plain note", async () => {
    render(<ResearchView client={makeClient()} revisionId="rev-12" />);
    await screen.findByTestId("research-holdout-lock-bounds");
    const panel = screen.getByTestId("research-setup-panel-window");
    expect(within(panel).getByRole("checkbox", { name: /confirmation run/i })).toBeTruthy();
    expect(within(panel).getByTestId("research-confirmation-note").textContent).toBe(
      "Scores the locked holdout. Krellbot records every confirmation run as a reveal.",
    );
  });
});

describe("Research client: holdout locks", () => {
  it("reads a strategy's locks from its route and the strategy id from the revision", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => lockBody(2) } as Response)
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ revision_id: "rev/1", pack: { id: "sma-cross", markets: [] } }),
      } as Response);
    vi.stubGlobal("fetch", fetchMock);

    const read = await createHttpClient().getHoldoutLocks!("sma-cross");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/research/holdout-locks/sma-cross");
    expect(init.method).toBe("GET");
    expect(read).toEqual(locks(2));
    expect((read as HoldoutLocks).locks[0].reveal_count).toBe(2);

    expect(await createHttpClient().getStrategyId!("rev/1")).toBe("sma-cross");
    expect(fetchMock.mock.calls[1][0]).toBe("/api/v1/strategies/drafts/rev%2F1");
  });

  it("reads a 409 for an unreadable lock file as its own state, and throws other errors", async () => {
    const answer = (status: number, body: unknown) =>
      ({ ok: false, status, json: async () => body }) as Response;
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        answer(409, { schema_version: "1", code: "holdout_locks_unreadable", message: "fixed text" }),
      )
      .mockResolvedValueOnce(answer(409, { schema_version: "1", code: "another_conflict" }))
      .mockResolvedValueOnce(answer(500, {}));
    vi.stubGlobal("fetch", fetchMock);

    expect(await createHttpClient().getHoldoutLocks!("sma-cross")).toBe(HOLDOUT_LOCKS_UNREADABLE);
    await expect(createHttpClient().getHoldoutLocks!("sma-cross")).rejects.toThrow("request failed: 409");
    await expect(createHttpClient().getHoldoutLocks!("sma-cross")).rejects.toThrow("request failed: 500");
  });

  it("sends confirmation only when it is true", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue({ ok: true, status: 200, json: async () => ({ id: "j", state: "running" }) } as Response);
    vi.stubGlobal("fetch", fetchMock);
    const base = { datasetPath: "d.csv", feeBps: 10, fromMs: 0, toMs: 1, packPath: "p.json" };

    await createHttpClient().submitRun({ ...base, confirmation: true });
    await createHttpClient().submitRun({ ...base, confirmation: false });
    await createHttpClient().submitRun(base);
    const bodies = fetchMock.mock.calls.map((call) => JSON.parse((call[1] as RequestInit).body as string));
    expect(bodies[0].confirmation).toBe(true);
    expect("confirmation" in bodies[1]).toBe(false);
    expect("confirmation" in bodies[2]).toBe(false);
  });

  it("refuses a malformed body instead of guessing a count", () => {
    expect(readHoldoutLocks(lockBody(1))).not.toBeNull();
    const counted = lockBody(1);
    counted.locks[0].reveal_count = 2;
    expect(readHoldoutLocks(counted)).toBeNull();
    const negative = lockBody(1);
    negative.locks[0].job_record_reveal_count = -1;
    expect(readHoldoutLocks(negative)).toBeNull();
    expect(readHoldoutLocks({ ...lockBody(1), reveals_missing: "no" })).toBeNull();
    expect(readHoldoutLocks({ ...lockBody(1), locks: [{ venue: "kraken" }] })).toBeNull();
    expect(readHoldoutLocks(null)).toBeNull();
    expect(readPackStrategyId({ pack: { id: "sma-cross" } })).toBe("sma-cross");
    expect(readPackStrategyId({ pack: { id: "Not An Id" } })).toBeNull();
    expect(readPackStrategyId({ pack: {} })).toBeNull();
    expect(holdoutRevealWords(0)).toBe("Revealed 0 times");
    expect(holdoutRevealWords(1)).toBe("Revealed 1 time");
  });
});

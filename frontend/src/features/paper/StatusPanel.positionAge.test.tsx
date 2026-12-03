/**
 * How long the paper position has been held (M31.12).
 *
 * `GET /api/v1/paper/position-age` dates the armed paper run's position from
 * its journal: the bar it opened on and the closed bars of the pack's
 * timeframe since. Paper status shows "Position held N bars since <time>" as
 * its own line beside the Owned position sentence, which keeps its words.
 * The buy is decided on a bar and fills as that bar closes, so the time is
 * that bar's close, worked out from the bar and its timeframe (never a clock)
 * and shown through the shared time format; N counts the bars closed after
 * it. The line changes only when a new status read brings a new tick. Nothing held shows no line; an age the journal can't give says "not
 * known" and why, in plain words.
 */
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { StatusPanel, positionAgeSentence } from "./StatusPanel";
import { adaptPositionAge, createHttpClient } from "./client";
import type { PaperClient, PaperPosition, PaperPositionAge, PaperStatus } from "./client";
import type { RehearsalClient, RehearsalStatus } from "./rehearsalClient";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// The buy's bar opened 2026-03-02T05:00:00Z and was bought as it closed, at 06:00; the latest bar opened twelve hours later.
const HOUR = 3_600_000;
const OPENED = 1_772_427_600_000;
const BOUGHT = OPENED + HOUR;
const LATEST = OPENED + 12 * HOUR;
const RAW_CODES = /ownership_ambiguous|history_unclear|entry_bar_unknown|timeframe_unknown|bars_off_timeframe|not_armed/;

function age(extra: Partial<PaperPositionAge> = {}): PaperPositionAge {
  return {
    schema_version: "1",
    mode: "paper",
    venue: "kraken",
    pair: "SUIUSD",
    pack_id: "trend-follow",
    state: "held",
    opened_bar_ts: OPENED,
    latest_bar_ts: LATEST,
    timeframe: "1h",
    age_bars: 12,
    reason: null,
    ...extra,
  };
}

function unknown(reason: string | null): PaperPositionAge {
  return age({ state: "unknown", reason, opened_bar_ts: null, latest_bar_ts: null, timeframe: null, age_bars: null });
}

function armedStatus(extra: Partial<PaperStatus> = {}): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    entries_paused: false,
    mode: "paper",
    pack_id: "trend-follow",
    armed_count: 1,
    ...extra,
  };
}

function position(): PaperPosition {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    free_cash: "748.87",
    holdings: [{ symbol: "SUI", qty: "62.5" }],
    as_of_run: null,
    armed_count: 1,
  };
}

function rehearsalIdle(): RehearsalClient {
  const idle: RehearsalStatus = {
    schema_version: "1",
    label: "SYNTHETIC PAPER REHEARSAL — simulated fixture, not market data",
    status: "idle",
    cursor: 0,
    total_bars: 20,
    balances: { USD: "1000" },
    position: "0",
    resting_stop: null,
    recent_fills: [],
  };
  return {
    getStatus: vi.fn().mockResolvedValue(idle),
    start: vi.fn(),
    pause: vi.fn(),
    resume: vi.fn(),
    exit: vi.fn(),
    stop: vi.fn(),
  } as RehearsalClient;
}

function armedClient(overrides: Partial<PaperClient> = {}): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue(armedStatus()),
    getPosition: vi.fn().mockResolvedValue(position()),
    getPositionAge: vi.fn().mockResolvedValue(age()),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    createRehearsalClient: () => rehearsalIdle(),
    ...overrides,
  };
}

describe("Paper status shows how long the armed run has held its position", () => {
  it("says 'Position held N bars since <time>' with the opening bar's own time", async () => {
    const client = armedClient();
    render(<StatusPanel client={client} />);

    const line = await screen.findByTestId("paper-position-age");
    expect(client.getPositionAge).toHaveBeenCalledWith({ venue: "kraken", pair: "SUIUSD" });
    const since = plainTime(BOUGHT);
    expect(line.textContent).toBe(`Position held 12 bars since ${since.text}`);
    expect(line.getAttribute("data-state")).toBe("held");
    // Since the buy's bar closed, an hour after it opened: when the buy filled, as the chart and fills show it.
    expect(line.querySelector("time")?.getAttribute("dateTime")).toBe("2026-03-02T06:00:00.000Z");
    // The exact bars stay in the title: the timeframe and the bar times in UTC.
    expect(line.getAttribute("title")).toBe(
      "Bought as the 1h bar that opened 2026-03-02T05:00:00.000Z closed, at 2026-03-02T06:00:00.000Z. " +
        "12 closed bars since, to the latest bar the run's journal saw, which closed at 2026-03-02T18:00:00.000Z. " +
        "Paper, from the run's journal.",
    );
  });

  it("is its own line beside the Owned position sentence, which keeps its words", async () => {
    render(<StatusPanel client={armedClient()} />);

    const line = await screen.findByTestId("paper-position-age");
    const owned = await screen.findByTestId("paper-position");
    expect(owned.textContent).toBe("Owned position: 62.5 SUI — free cash 748.87 USD");
    expect(owned.contains(line)).toBe(false);
    expect(line.contains(owned)).toBe(false);
    // Inside the first viewport with the run's other lines, never a box of its own.
    expect(screen.getByTestId("paper-workstation-first-viewport").contains(line)).toBe(true);
    expect(line.tagName).toBe("P");
    expect(line.className).toBe("kbot-paper-status__pack");
  });

  it("still shows the age while new buys are paused", async () => {
    render(<StatusPanel client={armedClient({ getStatus: vi.fn().mockResolvedValue(armedStatus({ entries_paused: true })) })} />);

    expect((await screen.findByTestId("paper-position-age")).textContent).toBe(
      `Position held 12 bars since ${plainTime(BOUGHT).text}`,
    );
    expect(screen.getByTestId("paper-status-entries").textContent).toMatch(/paused/i);
  });

  it("shows no line while the run holds nothing", async () => {
    const client = armedClient({ getPositionAge: vi.fn().mockResolvedValue(age({ state: "flat", opened_bar_ts: null, latest_bar_ts: null, timeframe: null, age_bars: null })) });
    render(<StatusPanel client={client} />);

    await screen.findByTestId("paper-position");
    await waitFor(() => expect(client.getPositionAge).toHaveBeenCalledTimes(1));
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.queryByTestId("paper-position-age")).toBeNull();
  });

  it("reads nothing and shows nothing when no paper run is armed", async () => {
    const client = armedClient({ getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }) });
    render(<StatusPanel client={client} />);

    await screen.findByTestId("paper-status-empty");
    expect(client.getPositionAge).not.toHaveBeenCalled();
    expect(screen.queryByTestId("paper-position-age")).toBeNull();
  });

  it("never reads the age for a live run", async () => {
    const client = armedClient({ getStatus: vi.fn(async () => armedStatus({ mode: "live" })) });
    render(<StatusPanel client={client} />);

    await waitFor(() =>
      expect(screen.getByTestId("paper-status-next-action").textContent).toBe("Next: controls unavailable"),
    );
    await act(async () => {
      await Promise.resolve();
    });
    expect(client.getPositionAge).not.toHaveBeenCalled();
    expect(screen.queryByTestId("paper-position-age")).toBeNull();
  });

  it.each([
    ["ownership_ambiguous", "Position age not known: the journal can't show exactly what this strategy owns"],
    ["history_unclear", "Position age not known: the journal's buys and sells don't add up to what this strategy owns"],
    ["entry_bar_unknown", "Position age not known: the journal doesn't say which bar the position was bought on"],
    ["timeframe_unknown", "Position age not known: this strategy's timeframe can't be read"],
    ["bars_off_timeframe", "Position age not known: the journal's bar times don't line up with this strategy's timeframe"],
    ["a_reason_this_screen_has_never_seen", "Position age not known: the journal can't say"],
    ["constructor", "Position age not known: the journal can't say"],
  ])("says 'not known' and why in plain words for %s, never a guessed age or the code", async (reason, words) => {
    render(<StatusPanel client={armedClient({ getPositionAge: vi.fn().mockResolvedValue(unknown(reason)) })} />);

    const line = await screen.findByTestId("paper-position-age");
    expect(line.textContent).toBe(words);
    expect(line.getAttribute("data-state")).toBe("unknown");
    expect(line.textContent).not.toMatch(RAW_CODES);
    expect(line.textContent).not.toMatch(/\d/);
  });

  it("says the age is unavailable when the read fails, without the error text", async () => {
    const client = armedClient({
      getPositionAge: vi.fn().mockRejectedValue(new Error("position age read failed: 500 Traceback secret")),
    });
    render(<StatusPanel client={client} />);

    const line = await screen.findByTestId("paper-position-age");
    expect(line.textContent).toBe("Position age unavailable");
    expect(line.getAttribute("data-state")).toBe("unavailable");
    expect(screen.getByTestId("paper-status-panel").textContent).not.toMatch(/Traceback|secret|500/);
  });

  it("never shows another run's age under this one", async () => {
    render(<StatusPanel client={armedClient({ getPositionAge: vi.fn().mockResolvedValue(age({ pack_id: "someone-else" })) })} />);

    const line = await screen.findByTestId("paper-position-age");
    expect(line.textContent).toBe("Position age unavailable");
  });

  it("drops the old run's line at once when another run is picked, and shows the new run's when it lands", async () => {
    const ethStatus = armedStatus({ venue: "coinbase", pair: "ETH-USD", pack_id: "eth-run" });
    const ethAge = age({ venue: "coinbase", pair: "ETH-USD", pack_id: "eth-run", age_bars: 3 });
    let release: (read: PaperPositionAge) => void = () => undefined;
    const getPositionAge = vi.fn(async (select: { venue: string; pair: string }) =>
      select.pair === "ETH-USD"
        ? new Promise<PaperPositionAge>((resolve) => {
            release = resolve;
          })
        : age(),
    );
    const client = armedClient({
      getStatus: vi.fn(async (select?: { venue: string; pair: string }) =>
        select?.pair === "ETH-USD" ? ethStatus : armedStatus(),
      ),
      getPositionAge,
    });
    const view = render(<StatusPanel client={client} select={{ venue: "kraken", pair: "SUIUSD" }} />);
    expect((await screen.findByTestId("paper-position-age")).textContent).toContain("held 12 bars");

    view.rerender(<StatusPanel client={client} select={{ venue: "coinbase", pair: "ETH-USD" }} />);
    await waitFor(() =>
      expect(screen.getByTestId("paper-status-pack").textContent).toBe("eth-run on coinbase ETH-USD"),
    );
    // ETH's read is still in flight: SUI's age is never shown under ETH's heading.
    expect(getPositionAge).toHaveBeenLastCalledWith({ venue: "coinbase", pair: "ETH-USD" });
    expect(screen.queryByTestId("paper-position-age")).toBeNull();

    await act(async () => {
      release(ethAge);
    });
    expect(screen.getByTestId("paper-position-age").textContent).toBe(
      `Position held 3 bars since ${plainTime(BOUGHT).text}`,
    );
  });

  it("shows nothing for a client without the position age read", async () => {
    const { getPositionAge: _omitted, ...legacy } = armedClient();
    render(<StatusPanel client={legacy as PaperClient} />);

    await screen.findByTestId("paper-position");
    expect(screen.queryByTestId("paper-position-age")).toBeNull();
  });

  it("reads once per confirmed status, never on a timer, and changes only with a new tick", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const getPositionAge = vi
      .fn()
      .mockResolvedValueOnce(age())
      .mockResolvedValueOnce(age({ latest_bar_ts: LATEST + 3_600_000, age_bars: 13 }));
    // Each status read is a fresh body, as the HTTP client's is.
    const getStatus = vi.fn(async () => armedStatus());
    const client = armedClient({ getStatus, getPositionAge });
    const { rerender } = render(<StatusPanel client={client} refreshKey={0} />);

    const line = await screen.findByTestId("paper-position-age");
    const first = line.textContent;
    expect(first).toBe(`Position held 12 bars since ${plainTime(BOUGHT).text}`);

    // An hour of clock time with no new status read: no read, and not one character changes.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3_600_000);
    });
    expect(getStatus).toHaveBeenCalledTimes(1);
    expect(getPositionAge).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("paper-position-age").textContent).toBe(first);

    // The shell asks for current state after a tick: the status re-read brings the new age.
    rerender(<StatusPanel client={client} refreshKey={1} />);
    await waitFor(() => {
      expect(screen.getByTestId("paper-position-age").textContent).toBe(
        `Position held 13 bars since ${plainTime(BOUGHT).text}`,
      );
    });
    expect(getPositionAge).toHaveBeenCalledTimes(2);
  });
});

describe("Position age words", () => {
  const utc = { timeZone: "UTC", now: OPENED };

  it("says 1 bar, and 0 bars on the bar it was bought", () => {
    expect(positionAgeSentence(age({ age_bars: 1 }), utc)).toBe("Position held 1 bar since Mar 2, 6:00 AM");
    expect(positionAgeSentence(age({ age_bars: 0, latest_bar_ts: OPENED }), utc)).toBe(
      "Position held 0 bars since Mar 2, 6:00 AM",
    );
    expect(positionAgeSentence(age(), { timeZone: "UTC", now: Date.UTC(2027, 0, 1) })).toBe(
      "Position held 12 bars since Mar 2, 2026, 6:00 AM",
    );
  });

  it("dates the position from the close of the bar it was bought on, a whole bar of its timeframe after it opened", () => {
    const fourHours = age({ timeframe: "4h", opened_bar_ts: OPENED - HOUR, latest_bar_ts: OPENED + 7 * HOUR, age_bars: 2 });
    expect(positionAgeSentence(fourHours, utc)).toBe("Position held 2 bars since Mar 2, 8:00 AM");
    const daily = age({ timeframe: "1d", opened_bar_ts: OPENED - 5 * HOUR, latest_bar_ts: OPENED + 43 * HOUR, age_bars: 2 });
    expect(positionAgeSentence(daily, utc)).toBe("Position held 2 bars since Mar 3, 12:00 AM");
  });

  it("names the bar it was bought on when this screen doesn't know the timeframe's length", () => {
    expect(positionAgeSentence(age({ timeframe: "15m" }), utc)).toBe(
      "Position held 12 bars, bought on the bar that opened Mar 2, 5:00 AM",
    );
    expect(positionAgeSentence(age({ timeframe: null }), utc)).toBe(
      "Position held 12 bars, bought on the bar that opened Mar 2, 5:00 AM",
    );
  });

  it("has nothing to say for a run that holds nothing or a market with no paper run", () => {
    expect(positionAgeSentence(age({ state: "flat", age_bars: null }), utc)).toBeNull();
    expect(positionAgeSentence(age({ state: "not_armed", pack_id: null, age_bars: null }), utc)).toBeNull();
  });

  it("never reads as profit, loss or equity", () => {
    const lines = [
      positionAgeSentence(age(), utc),
      ...["ownership_ambiguous", "history_unclear", "entry_bar_unknown", "timeframe_unknown", "bars_off_timeframe"].map(
        (reason) => positionAgeSentence(unknown(reason), utc),
      ),
    ];
    for (const line of lines) {
      expect(line).not.toMatch(/P&L|equity|profit|loss|win rate|hit rate/i);
    }
  });
});

describe("The position age client", () => {
  function jsonResponse(body: unknown, status = 200): Response {
    return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
  }

  it("asks for the armed run by venue and pair with the authenticated GET", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(age({ pair: "ETH-USD", venue: "coinbase" })));
    vi.stubGlobal("fetch", fetchMock);

    const read = await createHttpClient().getPositionAge({ venue: "coinbase", pair: "ETH-USD" });

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/paper/position-age?venue=coinbase&pair=ETH-USD");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
    expect(read).toEqual(age({ pair: "ETH-USD", venue: "coinbase" }));
  });

  it("refuses another market's answer, a held age without its bar and count, and a refused read", async () => {
    const select = { venue: "kraken", pair: "SUIUSD" };
    expect(() => adaptPositionAge(age({ pair: "ETHUSD" }), select)).toThrow("another market");
    expect(() => adaptPositionAge({ ...age(), mode: "live" }, select)).toThrow("not a paper position age");
    expect(() => adaptPositionAge({ ...age(), state: "made_up" }, select)).toThrow("not a paper position age");
    expect(() => adaptPositionAge(age({ opened_bar_ts: null }), select)).toThrow("held without");
    expect(() => adaptPositionAge({ ...age(), age_bars: -1 }, select)).toThrow("held without");
    expect(() => adaptPositionAge({ ...age(), age_bars: 1.5 }, select)).toThrow("held without");
    expect(() => adaptPositionAge({ ...age(), opened_bar_ts: "1772427600000" }, select)).toThrow("held without");
    expect(() => adaptPositionAge(null, select)).toThrow();

    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ schema_version: "1", code: "invalid_pair", message: "x" }, 400)));
    await expect(createHttpClient().getPositionAge(select)).rejects.toThrow("position age read failed: 400");
  });

  it("keeps an unknown age's known parts and drops anything malformed to null, never 0", () => {
    const read = adaptPositionAge(
      { ...unknown("timeframe_unknown"), opened_bar_ts: OPENED, latest_bar_ts: 0, timeframe: "", age_bars: 7 },
      { venue: "kraken", pair: "SUIUSD" },
    );
    expect(read).toEqual({
      ...unknown("timeframe_unknown"),
      opened_bar_ts: OPENED,
      latest_bar_ts: null,
      timeframe: null,
      age_bars: null,
    });
  });
});

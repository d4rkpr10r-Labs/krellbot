/**
 * The next paper buy's size, before the tick (M30.5).
 *
 * `GET /api/v1/paper/size-preview` sizes the next entry exactly as the paper
 * tick does and says when the tick would skip it. Paper status shows it for
 * the armed run, beside the unchanged Owned position sentence; the arm form
 * shows it for the chosen strategy and typed balance without arming. The
 * screen says it in plain words, labels it paper and derived, rounds the
 * engine's exact decimals only through the shared format helpers (exact
 * values in a `title`), and wraps inside a 390px column.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  SIZE_PREVIEW_NOT_AN_ARM_CHECK,
  StatusPanel,
  sizePreviewEarlier,
  sizePreviewSentence,
  sizePreviewTerms,
} from "./StatusPanel";
import { createHttpClient } from "./client";
import type {
  PaperArmDraftSummary,
  PaperClient,
  PaperPosition,
  PaperSizePreview,
  PaperSizePreviewRequest,
  PaperStatus,
} from "./client";
import type { RehearsalClient, RehearsalStatus } from "./rehearsalClient";

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const RAW_CODES = /insufficient_cash|minimum_not_met|no_price|no_rules|wallet_unreadable|already_armed|not_armed/;

function preview(extra: Partial<PaperSizePreview> = {}): PaperSizePreview {
  return {
    schema_version: "1",
    mode: "paper",
    venue: "kraken",
    pair: "SOLUSD",
    pack_id: "trend-follow",
    base: "SOL",
    quote: "USD",
    state: "sized",
    cap_pct: "10",
    free_cash: "987.6543",
    budget: "98.76543",
    close: "151.77",
    close_ts_ms: 1_704_070_800_000,
    qty: "0.649",
    notional: "98.49873",
    min_quantity: "0.01",
    min_notional: "1",
    quantity_increment: "0.001",
    price_increment: "0.01",
    would_skip: null,
    earlier_runs: [],
    if_earlier_runs_buy: null,
    ...extra,
  };
}

/** SOLUSD armed first on the exchange at cap 50; this run (AVAXUSD) sized alone and after it buys. */
function afterEarlierRun(extra: Partial<PaperSizePreview> = {}): PaperSizePreview {
  return preview({
    pair: "AVAXUSD",
    pack_id: "second-run",
    base: "AVAX",
    cap_pct: "50",
    free_cash: "1000",
    budget: "500",
    qty: "3.279",
    notional: "497.65383",
    earlier_runs: [{ pack_id: "first-run", pair: "SOLUSD", sizing: "buys", spend: "499.87336" }],
    if_earlier_runs_buy: {
      free_cash: "500.12664",
      budget: "250.06332",
      qty: "1.640",
      notional: "248.90280",
      would_skip: null,
    },
    ...extra,
  });
}

function armedStatus(): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    entries_paused: false,
    mode: "paper",
    pack_id: "trend-follow",
    armed_count: 1,
  };
}

function position(): PaperPosition {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    mode: "paper",
    free_cash: "987.6543",
    holdings: [],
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
    getSizePreview: vi.fn().mockResolvedValue(preview()),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    createRehearsalClient: () => rehearsalIdle(),
    ...overrides,
  };
}

function draft(): PaperArmDraftSummary {
  return {
    schema_version: "1",
    strategy_id: "trend-follow",
    revision_id: "rev-2",
    parent_revision_id: null,
    state: "validated",
    runnable: true,
    created_at: "2026-10-08T00:00:00Z",
    id: "trend-follow",
    label: "Trend follow",
    pair: "SOLUSD",
    timeframe: "1h",
    markets: [{ venue: "kraken", pair: "SOLUSD" }],
  } as PaperArmDraftSummary;
}

function unarmedClient(overrides: Partial<PaperClient> = {}): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }),
    listOwnedDrafts: vi.fn().mockResolvedValue([draft()]),
    arm: vi.fn(),
    getSizePreview: vi.fn().mockResolvedValue(preview({ pack_id: "trend-follow", free_cash: "1000", budget: "100" })),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    createRehearsalClient: () => rehearsalIdle(),
    ...overrides,
  };
}

describe("Paper status shows the armed run's next buy size", () => {
  it("reads the armed run's preview and says it in plain words, rounded through the format helpers", async () => {
    const client = armedClient();
    render(<StatusPanel client={client} />);

    const sentence = await screen.findByTestId("paper-size-preview-sentence");
    expect(client.getSizePreview).toHaveBeenCalledWith({ venue: "kraken", pair: "SOLUSD" });
    // Labeled paper and derived; the notional rounds to the quote's cents, the quantity shows as sent.
    expect(sentence.textContent).toBe("Next paper buy (derived): 0.649 SOL, about 98.50 USD at the last saved close.");
    // The exact engine strings stay in the title.
    expect(sentence.getAttribute("title")).toBe(
      "Next paper buy (derived): 0.649 SOL, about 98.49873 USD at the last saved close.",
    );
    const terms = screen.getByTestId("paper-size-preview-terms");
    expect(terms.textContent).toContain("Budget 98.77 USD: 10% of 987.65 USD free paper cash.");
    expect(terms.textContent).toContain("Exchange minimum 0.01 SOL and 1.00 USD.");
    expect(terms.textContent).toContain("Sizes step by 0.001 SOL, prices by 0.01 USD.");
    expect(terms.textContent).toMatch(/Last saved close 151\.77 USD, from the bar that opened .+\./);
    expect(terms.getAttribute("title")).toContain("Budget 98.76543 USD: 10% of 987.6543 USD free paper cash.");
    expect(screen.getByTestId("paper-size-preview").textContent).not.toMatch(RAW_CODES);
  });

  it("is its own line beside the Owned position sentence, which keeps its words", async () => {
    render(<StatusPanel client={armedClient()} />);

    await screen.findByTestId("paper-size-preview");
    const owned = await screen.findByTestId("paper-position");
    expect(owned.textContent).toBe("Owned position: no open position — free cash 987.65 USD");
    expect(owned.contains(screen.getByTestId("paper-size-preview"))).toBe(false);
  });

  it("says in plain words that the tick would skip a buy under the exchange's minimum", async () => {
    const client = armedClient({
      getSizePreview: vi.fn().mockResolvedValue(preview({ would_skip: "minimum_not_met", min_quantity: "1" })),
    });
    render(<StatusPanel client={client} />);

    const sentence = await screen.findByTestId("paper-size-preview-sentence");
    expect(sentence.textContent).toBe(
      "Next paper buy (derived): skipped. 0.649 SOL, about 98.50 USD, is under this exchange's minimum order.",
    );
    const note = screen.getByTestId("paper-size-preview");
    expect(note.className).toContain("kbot-paper-size-preview--skip");
    expect(note.textContent).not.toMatch(RAW_CODES);
  });

  it("says in plain words that the tick would skip a buy whose budget is under the minimum", async () => {
    const client = armedClient({
      getSizePreview: vi.fn().mockResolvedValue(
        preview({
          would_skip: "insufficient_cash",
          free_cash: "4",
          budget: "0.4",
          min_notional: "0.5",
          qty: null,
          notional: null,
        }),
      ),
    });
    render(<StatusPanel client={client} />);

    const sentence = await screen.findByTestId("paper-size-preview-sentence");
    expect(sentence.textContent).toBe(
      "Next paper buy (derived): skipped. The 0.40 USD budget is under this exchange's minimum order.",
    );
    expect(screen.getByTestId("paper-size-preview").textContent).not.toMatch(RAW_CODES);
  });

  it("says no price yet when no close is saved, and sizes nothing", async () => {
    const client = armedClient({
      getSizePreview: vi.fn().mockResolvedValue(
        preview({ state: "no_price", close: null, close_ts_ms: null, qty: null, notional: null }),
      ),
    });
    render(<StatusPanel client={client} />);

    const sentence = await screen.findByTestId("paper-size-preview-sentence");
    expect(sentence.textContent).toBe(
      "No price yet: no price is saved for this market. A backtest or a price import of this market saves one; paper runs don't save prices.",
    );
    const terms = screen.getByTestId("paper-size-preview-terms").textContent ?? "";
    // What is known still shows; no amount is invented.
    expect(terms).toContain("Budget 98.77 USD");
    expect(terms).not.toContain("Last saved close");
    expect(screen.getByTestId("paper-size-preview").textContent).not.toContain("about");
  });

  it("says the size is unavailable when the read fails, without the error text", async () => {
    const client = armedClient({
      getSizePreview: vi.fn().mockRejectedValue(new Error("size preview failed: 500 Traceback secret")),
    });
    render(<StatusPanel client={client} />);

    const sentence = await screen.findByTestId("paper-size-preview-sentence");
    expect(sentence.textContent).toBe("Next paper buy size unavailable.");
    expect(screen.getByTestId("paper-status-panel").textContent).not.toMatch(/Traceback|secret|500/);
  });

  it("shows nothing for a client without the size preview read", async () => {
    const { getSizePreview: _omitted, ...legacy } = armedClient();
    render(<StatusPanel client={legacy as PaperClient} />);

    await screen.findByTestId("paper-position");
    expect(screen.queryByTestId("paper-size-preview")).toBeNull();
  });
});

describe("The arm form previews the strategy's first buy without arming", () => {
  it("reads the preview for the chosen strategy, venue and typed balance, and never arms", async () => {
    const client = unarmedClient();
    render(<StatusPanel client={client} />);

    const sentence = await screen.findByTestId("paper-arm-size-preview-sentence");
    expect(client.getSizePreview).toHaveBeenCalledWith({
      venue: "kraken",
      revision_id: "rev-2",
      paper_balance: "1000",
    });
    expect(sentence.textContent).toBe("Next paper buy (derived): 0.649 SOL, about 98.50 USD at the last saved close.");
    expect(screen.getByTestId("paper-arm-size-preview-terms").textContent).toContain(
      "Budget 100.00 USD: 10% of 1,000.00 USD free paper cash.",
    );
    expect(client.arm).not.toHaveBeenCalled();
  });

  it("reads again for a new balance once typing pauses, and reads nothing for a balance it can't use", async () => {
    const getSizePreview = vi.fn(async (request: PaperSizePreviewRequest) =>
      "paper_balance" in request && request.paper_balance === "5"
        ? preview({ free_cash: "5", budget: "0.5", would_skip: "insufficient_cash", min_notional: "1", qty: null, notional: null })
        : preview(),
    );
    const client = unarmedClient({ getSizePreview });
    render(<StatusPanel client={client} />);
    await screen.findByTestId("paper-arm-size-preview-sentence");
    expect(getSizePreview).toHaveBeenCalledTimes(1);

    const balance = screen.getByTestId("paper-arm-balance");
    // No usable balance: no read, even after typing pauses, and the old balance's size is not left on screen.
    for (const unusable of ["abc", "0"]) {
      fireEvent.change(balance, { target: { value: unusable } });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 400));
      });
      expect(screen.queryByTestId("paper-arm-size-preview")).toBeNull();
      expect(getSizePreview).toHaveBeenCalledTimes(1);
    }
    fireEvent.change(balance, { target: { value: "5" } });
    const sentence = await screen.findByText(
      "Next paper buy (derived): skipped. The 0.50 USD budget is under this exchange's minimum order.",
    );
    expect(sentence.getAttribute("data-testid")).toBe("paper-arm-size-preview-sentence");
    expect(getSizePreview).toHaveBeenCalledTimes(2);
    expect(getSizePreview).toHaveBeenLastCalledWith({ venue: "kraken", revision_id: "rev-2", paper_balance: "5" });
    expect(client.arm).not.toHaveBeenCalled();
  });

  it("reads once for a burst of typing, with the last balance typed", async () => {
    const getSizePreview = vi.fn().mockResolvedValue(preview());
    render(<StatusPanel client={unarmedClient({ getSizePreview })} />);
    await screen.findByTestId("paper-arm-size-preview-sentence");
    expect(getSizePreview).toHaveBeenCalledTimes(1);

    const balance = screen.getByTestId("paper-arm-balance");
    for (const typed of ["2", "25", "250"]) {
      fireEvent.change(balance, { target: { value: typed } });
    }
    await screen.findByTestId("paper-arm-size-preview-sentence");
    await waitFor(() => {
      expect(getSizePreview).toHaveBeenCalledTimes(2);
    });
    expect(getSizePreview).toHaveBeenLastCalledWith({ venue: "kraken", revision_id: "rev-2", paper_balance: "250" });
  });

  it("says when the market already has a paper run", async () => {
    const client = unarmedClient({
      getSizePreview: vi.fn().mockResolvedValue(
        preview({ state: "already_armed", cap_pct: null, free_cash: null, budget: null, close: null, qty: null, notional: null }),
      ),
    });
    render(<StatusPanel client={client} />);

    const sentence = await screen.findByTestId("paper-arm-size-preview-sentence");
    expect(sentence.textContent).toBe(
      "A paper run already trades this market. Start compares this revision with it first; another strategy can't start here.",
    );
    expect(screen.getByTestId("paper-arm-size-preview").textContent).not.toMatch(RAW_CODES);
  });
});

describe("Runs armed earlier on the exchange size first (decision 21)", () => {
  it("says earlier runs size first, names them, and shows this run's size if they all buy first", async () => {
    const client = armedClient({
      getStatus: vi.fn().mockResolvedValue({ ...armedStatus(), pair: "AVAXUSD", pack_id: "second-run" }),
      getPosition: vi.fn().mockResolvedValue({ ...position(), pair: "AVAXUSD" }),
      getSizePreview: vi.fn().mockResolvedValue(afterEarlierRun()),
    });
    render(<StatusPanel client={client} />);

    const earlier = await screen.findByTestId("paper-size-preview-earlier");
    expect(client.getSizePreview).toHaveBeenCalledWith({ venue: "kraken", pair: "AVAXUSD" });
    expect(earlier.textContent).toBe(
      "Runs armed earlier on this exchange size first (first-run on SOLUSD), so this buy can be smaller. " +
        "If they all buy first: 1.640 AVAX, about 248.90 USD, from a 250.06 USD budget.",
    );
    expect(earlier.getAttribute("title")).toContain("about 248.90280 USD, from a 250.06332 USD budget.");
    // The size alone stays the main line.
    expect(screen.getByTestId("paper-size-preview-sentence").textContent).toBe(
      "Next paper buy (derived): 3.279 AVAX, about 497.65 USD at the last saved close.",
    );
    expect(screen.getByTestId("paper-size-preview").textContent).not.toMatch(RAW_CODES);
  });

  it("says when every earlier run buying first would skip this buy, and counts an unpriced run at its whole budget", () => {
    const short = afterEarlierRun({
      earlier_runs: [{ pack_id: "first-run", pair: "SOLUSD", sizing: "unpriced", spend: "999" }],
      if_earlier_runs_buy: { free_cash: "1", budget: "0.5", qty: null, notional: null, would_skip: "insufficient_cash" },
    });
    expect(sizePreviewEarlier(short)).toBe(
      "Runs armed earlier on this exchange size first (first-run on SOLUSD), so this buy can be smaller. " +
        "If they all buy first, its 0.50 USD budget is under this exchange's minimum order, so it's skipped. " +
        "An earlier run with no saved price or order minimums counts at its whole budget.",
    );
    const under = afterEarlierRun({
      if_earlier_runs_buy: { free_cash: "20", budget: "10", qty: "0.065", notional: "9.86505", would_skip: "minimum_not_met" },
    });
    expect(sizePreviewEarlier(under)).toContain(
      "If they all buy first, 0.065 AVAX, about 9.87 USD is under this exchange's minimum order, so it's skipped.",
    );
    expect(sizePreviewEarlier(under)).not.toMatch(RAW_CODES);
  });

  it("says nothing about earlier runs when the run is first on its exchange or holds a position", () => {
    expect(sizePreviewEarlier(preview())).toBeNull();
    expect(sizePreviewEarlier(afterEarlierRun({ state: "holding", if_earlier_runs_buy: null }))).toBeNull();
  });

  it("says nothing on screen about earlier runs that hold, skip or have new buys paused", async () => {
    for (const sizing of ["holds", "skips", "paused"] as const) {
      const client = armedClient({
        getStatus: vi.fn().mockResolvedValue({ ...armedStatus(), pair: "AVAXUSD", pack_id: "second-run" }),
        getPosition: vi.fn().mockResolvedValue({ ...position(), pair: "AVAXUSD" }),
        getSizePreview: vi.fn().mockResolvedValue(
          afterEarlierRun({
            earlier_runs: [{ pack_id: "first-run", pair: "SOLUSD", sizing, spend: "0" }],
            if_earlier_runs_buy: null,
          }),
        ),
      });
      render(<StatusPanel client={client} />);

      await screen.findByTestId("paper-size-preview-sentence");
      const note = screen.getByTestId("paper-size-preview");
      expect(screen.queryByTestId("paper-size-preview-earlier")).toBeNull();
      expect(note.textContent).not.toContain("can be smaller");
      expect(note.textContent).not.toContain("first-run");
      cleanup();
    }
  });

  it("names only the earlier runs that take this run's cash first", () => {
    const mixed = afterEarlierRun({
      earlier_runs: [
        { pack_id: "holding-run", pair: "DOTUSD", sizing: "holds", spend: "0" },
        { pack_id: "first-run", pair: "SOLUSD", sizing: "buys", spend: "499.87336" },
        { pack_id: "paused-run", pair: "XRPUSD", sizing: "paused", spend: "0" },
      ],
    });
    const words = sizePreviewEarlier(mixed) ?? "";
    expect(words).toContain("size first (first-run on SOLUSD), so this buy can be smaller.");
    expect(words).not.toMatch(/holding-run|paused-run/);
  });

  it("names the runs already on the exchange in the arm form, where a new run always goes last", async () => {
    const client = unarmedClient({
      getSizePreview: vi.fn().mockResolvedValue(afterEarlierRun({ pack_id: "trend-follow" })),
    });
    render(<StatusPanel client={client} />);

    const earlier = await screen.findByTestId("paper-arm-size-preview-earlier");
    expect(earlier.textContent).toContain("Runs armed earlier on this exchange size first (first-run on SOLUSD)");
    expect(earlier.textContent).toContain("If they all buy first: 1.640 AVAX, about 248.90 USD");
  });
});

describe("A run that holds a position", () => {
  it("says no buy is sized while it holds, and that the next one is sized after it sells", async () => {
    const client = armedClient({
      getSizePreview: vi.fn().mockResolvedValue(
        preview({ state: "holding", free_cash: null, budget: null, qty: null, notional: null }),
      ),
    });
    render(<StatusPanel client={client} />);

    const sentence = await screen.findByTestId("paper-size-preview-sentence");
    expect(sentence.textContent).toBe(
      "No paper buy is sized while this run holds a position. Its next buy is sized after it sells, from the cash free then.",
    );
    const note = screen.getByTestId("paper-size-preview");
    // No size, no budget: nothing reads as a buy the bot is about to make.
    expect(note.textContent).not.toContain("Next paper buy (derived)");
    expect(note.textContent).not.toContain("Budget");
    expect(note.textContent).not.toMatch(RAW_CODES);
  });
});

describe("Arming a strategy again whose stopped run left a position", () => {
  it("says in the arm form that it holds that position and buys nothing until it sells", async () => {
    const client = unarmedClient({
      getSizePreview: vi.fn().mockResolvedValue(
        preview({ state: "holding", free_cash: null, budget: null, qty: null, notional: null }),
      ),
    });
    render(<StatusPanel client={client} />);

    const sentence = await screen.findByTestId("paper-arm-size-preview-sentence");
    expect(sentence.textContent).toBe(
      "This strategy's stopped run left a position on this market. Armed again, it holds that and buys nothing until it sells.",
    );
    expect(screen.getByTestId("paper-arm-size-preview").textContent).not.toContain("Next paper buy (derived)");
    expect(client.arm).not.toHaveBeenCalled();
  });
});

describe("The arm form's preview is not an arm check", () => {
  it("says the run can still be refused, without checking the arm itself", async () => {
    const client = unarmedClient();
    render(<StatusPanel client={client} />);

    const line = await screen.findByTestId("paper-arm-size-preview-not-an-arm-check");
    expect(line.textContent).toBe(SIZE_PREVIEW_NOT_AN_ARM_CHECK);
    expect(client.arm).not.toHaveBeenCalled();
  });

  it("is not said in Paper status, where the run is already armed", async () => {
    render(<StatusPanel client={armedClient()} />);
    await screen.findByTestId("paper-size-preview-sentence");
    expect(screen.queryByTestId("paper-size-preview-not-an-arm-check")).toBeNull();
  });

  it("reads nothing for a balance longer than the preview route takes", async () => {
    const getSizePreview = vi.fn().mockResolvedValue(preview());
    render(<StatusPanel client={unarmedClient({ getSizePreview })} />);
    await screen.findByTestId("paper-arm-size-preview-sentence");
    fireEvent.change(screen.getByTestId("paper-arm-balance"), { target: { value: `1.${"1".repeat(19)}` } });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 400));
    });
    expect(getSizePreview).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("paper-arm-size-preview")).toBeNull();
  });
});

describe("Preview words and numbers", () => {
  it("rounds only on screen: long quantities and cash through the format helpers, exact in the title text", () => {
    const shown = preview({ qty: "0.123456789", notional: "18.73703716", budget: "100.005", free_cash: "1000.05" });
    expect(sizePreviewSentence(shown)).toBe(
      "Next paper buy (derived): 0.12345679 SOL, about 18.74 USD at the last saved close.",
    );
    expect(sizePreviewSentence(shown, true)).toBe(
      "Next paper buy (derived): 0.123456789 SOL, about 18.73703716 USD at the last saved close.",
    );
    expect(sizePreviewTerms(shown)).toContain("Budget 100.00 USD: 10% of 1,000.05 USD free paper cash.");
    expect(sizePreviewTerms(shown, true)).toContain("Budget 100.005 USD: 10% of 1000.05 USD free paper cash.");
  });

  it("shows the risk cap through the format helpers, exact in the title text", () => {
    const capped = preview({ cap_pct: "33.333" });
    expect(sizePreviewTerms(capped)).toContain("Budget 98.77 USD: 33.33% of 987.65 USD free paper cash.");
    expect(sizePreviewTerms(capped, true)).toContain("Budget 98.76543 USD: 33.333% of 987.6543 USD free paper cash.");
    expect(sizePreviewTerms(preview({ cap_pct: "10" }))).toContain(": 10% of 987.65 USD");
  });

  it("gives every state its own plain sentence", () => {
    const states: Array<[Partial<PaperSizePreview>, string]> = [
      [{ state: "no_rules" }, "Next paper buy size not known yet: this exchange's order minimums are not saved on this computer."],
      [
        { state: "rules_stale" },
        "Next paper buy size not known yet: this exchange's saved order minimums are out of date. The next scheduled check refreshes them.",
      ],
      [{ state: "not_armed" }, "Next paper buy size unavailable: this run is no longer armed."],
      [{ state: "wallet_unreadable" }, "Next paper buy size unavailable: the paper wallet couldn't be read."],
    ];
    for (const [extra, words] of states) {
      expect(sizePreviewSentence(preview(extra))).toBe(words);
      expect(sizePreviewSentence(preview(extra))).not.toMatch(RAW_CODES);
    }
  });
});

describe("The size preview client", () => {
  function jsonResponse(body: unknown, status = 200): Response {
    return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
  }

  it("asks for an armed run by venue and pair, and an unarmed strategy by revision and balance", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(preview()));
    vi.stubGlobal("fetch", fetchMock);
    const client = createHttpClient();

    await client.getSizePreview({ venue: "kraken", pair: "SOLUSD" });
    await client.getSizePreview({ venue: "kraken", revision_id: "a".repeat(64), paper_balance: "250.50" });

    const urls = fetchMock.mock.calls.map((call) => (call as unknown as [string, RequestInit])[0]);
    expect(urls).toEqual([
      "/api/v1/paper/size-preview?venue=kraken&pair=SOLUSD",
      `/api/v1/paper/size-preview?venue=kraken&revision_id=${"a".repeat(64)}&paper_balance=250.50`,
    ]);
    const init = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1];
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
  });

  it("refuses another market's answer and keeps only exact decimal strings", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(preview({ pair: "ETHUSD" }))));
    await expect(createHttpClient().getSizePreview({ venue: "kraken", pair: "SOLUSD" })).rejects.toThrow(
      "another market",
    );

    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ ...preview(), qty: 0.649, notional: "1e2", would_skip: "made_up" })),
    );
    const read = await createHttpClient().getSizePreview({ venue: "kraken", pair: "SOLUSD" });
    expect([read.qty, read.notional, read.would_skip]).toEqual([null, null, null]);
    expect(read.budget).toBe("98.76543");

    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse({
          ...afterEarlierRun({ pair: "SOLUSD" }),
          earlier_runs: [
            { pack_id: "first-run", pair: "ETHUSD", sizing: "buys", spend: "499.87336" },
            { pack_id: "", pair: "XRPUSD", sizing: "holds", spend: 0 },
            { pack_id: "bad", pair: "DOTUSD", sizing: "made_up", spend: "1" },
            "not a row",
          ],
          if_earlier_runs_buy: { free_cash: "500.12664", budget: "250.06332", qty: "1e3", notional: null, would_skip: "x" },
        }),
      ),
    );
    const withEarlier = await createHttpClient().getSizePreview({ venue: "kraken", pair: "SOLUSD" });
    expect(withEarlier.earlier_runs).toEqual([
      { pack_id: "first-run", pair: "ETHUSD", sizing: "buys", spend: "499.87336" },
      { pack_id: null, pair: "XRPUSD", sizing: "holds", spend: null },
    ]);
    expect(withEarlier.if_earlier_runs_buy).toEqual({
      free_cash: "500.12664",
      budget: "250.06332",
      qty: null,
      notional: null,
      would_skip: null,
    });

    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ code: "invalid_pair", detail: "x" }, 400)));
    await expect(createHttpClient().getSizePreview({ venue: "kraken", pair: "SOLUSD" })).rejects.toThrow(
      "size preview failed: 400",
    );
  });
});

describe("The size preview at 390px", () => {
  it("wraps its amounts inside a narrow column, with tokens only and no box of its own", () => {
    const here = dirname(fileURLToPath(import.meta.url));
    const css = readFileSync(join(here, "StatusPanel.sizePreview.css"), "utf8");
    const lines = /\.kbot-paper-size-preview__line,\s*\.kbot-paper-size-preview__terms\s*\{([^}]*)\}/.exec(css)?.[1] ?? "";
    expect(lines).toMatch(/overflow-wrap:\s*anywhere/);
    expect(lines).toMatch(/min-width:\s*0/);
    const block = /\.kbot-paper-size-preview\s*\{([^}]*)\}/.exec(css)?.[1] ?? "";
    expect(block).toMatch(/min-width:\s*0/);
    expect(block).toMatch(/max-width:\s*100%/);
    // One surface level: the note paints no background and no box border.
    expect(css).not.toMatch(/background/);
    expect(css).not.toMatch(/border:\s/);
    // Colours come from tokens only.
    expect(css.replace(/\/\*[\s\S]*?\*\//g, "")).not.toMatch(/#[0-9a-fA-F]{3,8}\b|rgb\(/);
    expect(css).toMatch(/var\(--caution-border\)/);
  });
});

/**
 * Committed and free paper cash (M30.4): behind Advanced, in plain words.
 * Spot paper only; a reservation is an arm-time check while ticks size from
 * free cash; earlier runs on a venue size first. Each wallet shows its free
 * cash, what its runs reserved and any shortfall, with its runs in declared
 * order. It never shows an open order's quantity as a holding. Fixture
 * numbers worked by hand, not market performance.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CapitalCommitmentsPanel } from "./CapitalCommitmentsPanel";
import {
  adaptPaperCapital,
  createCapitalCommitmentsHttpClient,
  type CapitalCommitmentsClient,
  type PaperCapital,
} from "./client";

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

/** Two runs on Coinbase and one on Kraken, armed zeta, alpha, mid: not alphabetical. */
function capital(over: Partial<PaperCapital> = {}): PaperCapital {
  return {
    config: "ok",
    reservations: {
      check: "matches",
      pool: "1000",
      reserved: "650",
      listed: "650",
      left_to_reserve: "350",
      over_reserved: "0",
      quotes: ["USD"],
    },
    arms: [
      {
        position: 1,
        venue_order: 1,
        venue: "coinbase",
        pair: "ETH-USD",
        pack_id: "zeta-trend",
        quote: "USD",
        cap_pct: "30",
        starting_cash: "1000",
        commitment: "300",
      },
      {
        position: 2,
        venue_order: 1,
        venue: "kraken",
        pair: "SUIUSD",
        pack_id: "mid-trend",
        quote: "USD",
        cap_pct: "20",
        starting_cash: "500",
        commitment: "100",
      },
      {
        position: 3,
        venue_order: 2,
        venue: "coinbase",
        pair: "BTC-USD",
        pack_id: "alpha-trend",
        quote: "USD",
        cap_pct: "25",
        starting_cash: "1000",
        commitment: "250",
      },
    ],
    wallets: [
      {
        venue: "coinbase",
        quote: "USD",
        state: "ok",
        free_cash: "412.50",
        committed: "550",
        shortfall: "137.50",
        positions: [1, 3],
      },
      {
        venue: "kraken",
        quote: "USD",
        state: "ok",
        free_cash: "500",
        committed: "100",
        shortfall: "0",
        positions: [2],
      },
    ],
    skipped: [],
    ...over,
  };
}

function clientFor(...bodies: PaperCapital[]): CapitalCommitmentsClient & { getCapital: ReturnType<typeof vi.fn> } {
  const queue = [...bodies];
  const last = bodies[bodies.length - 1];
  return { getCapital: vi.fn(async () => structuredClone(queue.shift() ?? last)) };
}

/** A loaded runner can take longer than testing-library's 1 s default. */
const SETTLE = { timeout: 5000 };

/**
 * Open the section and wait for the read's answer. The read starts only once
 * the section's body is shown, a tick after the click, so the idle state
 * before it (no loading line, "Refresh") is no sign that anything was read:
 * wait for the Details, which render only from an answer.
 */
async function openPanel(client: CapitalCommitmentsClient, refreshKey = 0) {
  const view = render(<CapitalCommitmentsPanel client={client} refreshKey={refreshKey} />);
  fireEvent.click(screen.getByTestId("paper-capital-disclosure-toggle"));
  await screen.findByTestId("paper-capital-details", {}, SETTLE);
  await waitFor(() => expect(screen.getByTestId("paper-capital-refresh").textContent).toBe("Refresh"), SETTLE);
  return view;
}

/** What a person reads: everything except the closed Details. */
function visibleText(root: HTMLElement): string {
  const clone = root.cloneNode(true) as HTMLElement;
  clone.querySelectorAll("details").forEach((details) => details.remove());
  return (clone.textContent ?? "").replace(/\s+/g, " ");
}

function wallet(venue: string): HTMLElement {
  const found = screen
    .getAllByTestId("paper-capital-wallet")
    .find((node) => node.querySelector("h4")?.textContent?.startsWith(venue));
  expect(found, `${venue} wallet`).toBeDefined();
  return found as HTMLElement;
}

describe("Committed and free paper cash", () => {
  it("sits under Advanced, closed, and reads nothing until opened", async () => {
    const client = clientFor(capital());
    render(<CapitalCommitmentsPanel client={client} />);

    const toggle = screen.getByTestId("paper-capital-disclosure-toggle");
    expect(within(toggle).getByText("Advanced")).toBeTruthy();
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByTestId("paper-capital-disclosure-body").hasAttribute("hidden")).toBe(true);
    await Promise.resolve();
    expect(client.getCapital).not.toHaveBeenCalled();

    fireEvent.click(toggle);

    await waitFor(() => expect(client.getCapital).toHaveBeenCalledTimes(1), SETTLE);
    expect(await screen.findByTestId("paper-capital-wallets", {}, SETTLE)).toBeTruthy();
  });

  it("says spot paper only, that a reservation is an arm-time check, and that ticks size from free cash", async () => {
    await openPanel(clientFor(capital()));

    const notes = screen.getByTestId("paper-capital-notes").textContent ?? "";
    expect(notes).toContain("Spot paper only. Live runs are not shown.");
    expect(notes).toContain("A reservation is checked once, when you arm.");
    expect(notes).toContain("Each tick sizes a new buy from the wallet's free cash at that moment.");
    expect(notes).toContain("earlier runs size first, and later runs get what is left");
  });

  it("lists each wallet's runs in the order they were armed, earlier runs first, not alphabetically", async () => {
    await openPanel(clientFor(capital()));

    const coinbase = within(wallet("Coinbase")).getAllByTestId("paper-capital-run");
    expect(coinbase.map((li) => li.querySelector(".kbot-paper-capital__pack")?.textContent)).toEqual([
      "zeta-trend",
      "alpha-trend",
    ]);
    expect(coinbase.map((li) => li.getAttribute("value"))).toEqual(["1", "2"]);
    const kraken = within(wallet("Kraken")).getAllByTestId("paper-capital-run");
    expect(kraken.map((li) => li.querySelector(".kbot-paper-capital__pack")?.textContent)).toEqual(["mid-trend"]);
    expect(within(wallet("Coinbase")).getByRole("list", { name: "Coinbase runs, in the order they size" })).toBeTruthy();
    expect(visibleText(coinbase[0])).toBe("zeta-trend ETH-USD reserves 300.00 USD (30% of 1000.00 USD)");
  });

  it("shows a wallet that is short, and one that is covered, with the reservation totals", async () => {
    await openPanel(clientFor(capital()));

    const coinbase = wallet("Coinbase");
    expect(within(coinbase).getByTestId("paper-capital-free").textContent).toBe("412.50 USD");
    expect(within(coinbase).getByTestId("paper-capital-committed").textContent).toBe("550.00 USD");
    const short = within(coinbase).getByTestId("paper-capital-short");
    expect(short.getAttribute("role")).toBe("status");
    expect(visibleText(short)).toContain("Short by 137.50 USD: these runs reserved more than this wallet's free cash");
    expect(visibleText(short)).toContain("later runs get less or skip the buy");

    const kraken = wallet("Kraken");
    expect(within(kraken).queryByTestId("paper-capital-short")).toBeNull();
    expect(within(kraken).getByTestId("paper-capital-covered").textContent).toBe(
      "Free cash covers what these runs reserved.",
    );

    expect(screen.getByTestId("paper-capital-pool").textContent).toBe("1000.00 USD");
    expect(screen.getByTestId("paper-capital-reserved").textContent).toBe("650.00 USD");
    expect(screen.getByTestId("paper-capital-left").textContent).toBe("350.00 USD");
  });

  it("shows nothing committed when no paper run is armed", async () => {
    await openPanel(
      clientFor(
        capital({
          config: "missing",
          arms: [],
          wallets: [],
          reservations: { ...capital().reservations, pool: "0", reserved: "0", listed: "0", left_to_reserve: "0" },
        }),
      ),
    );

    expect(screen.getByTestId("paper-capital-empty").textContent).toBe(
      "No paper runs armed, so nothing is committed.",
    );
    expect(screen.queryByTestId("paper-capital-reservations")).toBeNull();
    expect(screen.queryByTestId("paper-capital-wallets")).toBeNull();
  });

  it("never guesses free cash or a shortfall it cannot know", async () => {
    const unknown = capital({
      wallets: [
        { venue: "coinbase", quote: "USD", state: "no_wallet", free_cash: null, committed: "550", shortfall: null, positions: [1, 3] },
        { venue: "kraken", quote: "USD", state: "invalid_balance", free_cash: null, committed: "100", shortfall: null, positions: [2] },
      ],
    });
    await openPanel(clientFor(unknown));

    expect(visibleText(wallet("Coinbase"))).toContain("No paper wallet yet. The first tick creates it.");
    expect(visibleText(wallet("Kraken"))).toContain("This wallet's USD balance isn't a usable amount.");
    expect(screen.getAllByTestId("paper-capital-shortfall-unknown")).toHaveLength(2);
    expect(screen.queryByTestId("paper-capital-short")).toBeNull();
    expect(screen.queryByTestId("paper-capital-free")).toBeNull();
  });

  it("says a wallet holds none of a run's quote currency, so the whole reservation is short", async () => {
    const noQuote = capital({
      arms: [{ ...capital().arms[0], pair: "BTCUSDC", quote: "USDC", venue: "binance" }],
      wallets: [
        { venue: "binance", quote: "USDC", state: "no_quote", free_cash: "0", committed: "300", shortfall: "300", positions: [1] },
      ],
    });
    await openPanel(clientFor(noQuote));

    const binance = wallet("Binance");
    expect(within(binance).getByTestId("paper-capital-free").textContent).toBe("0.00 USDC");
    expect(visibleText(within(binance).getByTestId("paper-capital-short"))).toContain(
      "Short by 300.00 USDC",
    );
    expect(visibleText(binance)).toContain("This wallet holds no USDC.");
  });

  it("shows a disagreement with the arm-time check, an unavailable check, and reservations over the limit", async () => {
    const client = clientFor(
      capital({ reservations: { ...capital().reservations, check: "mismatch", reserved: "1800", listed: "650" } }),
      capital({
        reservations: {
          ...capital().reservations,
          check: "unavailable",
          pool: null,
          reserved: null,
          left_to_reserve: null,
          over_reserved: null,
        },
      }),
      capital({
        reservations: { ...capital().reservations, reserved: "1400", left_to_reserve: "0", over_reserved: "400" },
      }),
    );
    await openPanel(client);
    expect(visibleText(screen.getByTestId("paper-capital-check-mismatch"))).toBe(
      "The runs listed here reserve 650.00 USD, but the arm-time check counts 1800.00 USD. It counts an entry that is not listed.",
    );

    fireEvent.click(screen.getByTestId("paper-capital-refresh"));
    expect((await screen.findByTestId("paper-capital-check-unavailable", {}, SETTLE)).textContent).toBe(
      "The arm-time check can't add up the reservations right now.",
    );
    expect(screen.queryByTestId("paper-capital-reserved")).toBeNull();

    fireEvent.click(screen.getByTestId("paper-capital-refresh"));
    expect((await screen.findByTestId("paper-capital-over", {}, SETTLE)).textContent).toBe("400.00 USD");
    expect(screen.queryByTestId("paper-capital-left")).toBeNull();
  });

  it("names every quote the arm-time check adds together, and puts no single code on its totals", async () => {
    await openPanel(
      clientFor(capital({ reservations: { ...capital().reservations, reserved: "200", quotes: ["USD", "USDT"] } })),
    );

    expect(screen.getByTestId("paper-capital-mixed-quotes").textContent).toBe(
      "The arm-time check adds USD and USDT together as plain numbers.",
    );
    expect(screen.getByTestId("paper-capital-reserved").textContent).toBe("200.00");
  });

  it("puts skipped config entries in plain words and keeps raw codes under a closed Details", async () => {
    const view = await openPanel(
      clientFor(
        capital({
          skipped: [
            { pack_id: null, reason: "unreadable_entry" },
            { pack_id: "big-cap", reason: "cap_not_usable" },
          ],
        }),
      ),
    );

    expect(visibleText(screen.getByTestId("paper-capital-skipped"))).toBe(
      "Not counted: 2 entries in the run config.The engine can't read this entry.big-cap: its percent isn't above 0 and at most 100.",
    );
    const details = screen.getByTestId("paper-capital-details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.textContent).toContain("skipped big-cap: cap_not_usable");
    // No raw code reaches the visible text.
    expect(visibleText(view.container)).not.toMatch(/[a-z]+_[a-z_]+/);
    expect(view.container.querySelector("p details, p summary")).toBeNull();
  });

  it("says when the run config cannot be read, without listing anything", async () => {
    await openPanel(
      clientFor(capital({ config: "unreadable", arms: [], wallets: [], skipped: [] })),
    );

    expect(screen.getByTestId("paper-capital-config-unreadable").textContent).toBe(
      "The run config can't be read, so nothing can be counted.",
    );
    expect(screen.queryByTestId("paper-capital-empty")).toBeNull();
    expect(screen.queryByTestId("paper-capital-wallets")).toBeNull();
  });

  it("never shows an open order's quantity or a base balance as a holding", async () => {
    const wire = {
      ...capital(),
      wallets: [
        {
          ...capital().wallets[0],
          free_cash: "671.4250331",
          open_orders: [{ pair: "ETH-USD", side: "sell", qty: "0.16856", stop_price: "1634.10" }],
          balances: { ETH: "0.16856" },
          holdings: "0.16856",
        },
        { ...capital().wallets[1], free_cash: "-25.00", shortfall: "-3" },
      ],
    } as unknown as Record<string, unknown>;
    const adapted = adaptPaperCapital(wire);
    expect(Object.keys(adapted.wallets[0]).sort()).toEqual(
      ["committed", "free_cash", "positions", "quote", "shortfall", "state", "venue"],
    );
    const view = await openPanel(clientFor(adapted));

    const text = view.container.textContent ?? "";
    expect(text).not.toContain("0.16856");
    expect(text).not.toContain("1634.1");
    expect(text).not.toContain("-25");
    expect(within(wallet("Coinbase")).getByTestId("paper-capital-free").textContent).toBe("671.43 USD");
    expect(within(wallet("Coinbase")).getByTestId("paper-capital-free").getAttribute("title")).toBe(
      "671.4250331 USD",
    );
    // A negative free cash never reads as cash.
    expect(visibleText(wallet("Kraken"))).toContain("This wallet's USD balance isn't a usable amount.");
  });

  it("offers Retry when the read fails, and re-reads when a run changes while it is open", async () => {
    const getCapital = vi
      .fn()
      .mockRejectedValueOnce(new Error("paper capital refused: 500"))
      .mockResolvedValue(capital());
    const view = render(<CapitalCommitmentsPanel client={{ getCapital }} refreshKey={0} />);
    fireEvent.click(screen.getByTestId("paper-capital-disclosure-toggle"));

    const error = await screen.findByTestId("paper-capital-error", {}, SETTLE);
    expect(error.getAttribute("role")).toBe("alert");
    expect(visibleText(error)).toBe("Could not load paper cash. Check the workstation is running.Retry");
    expect(visibleText(error)).not.toContain("500");
    fireEvent.click(screen.getByTestId("paper-capital-retry"));
    expect(await screen.findByTestId("paper-capital-wallets", {}, SETTLE)).toBeTruthy();
    expect(getCapital).toHaveBeenCalledTimes(2);

    view.rerender(<CapitalCommitmentsPanel client={{ getCapital }} refreshKey={1} />);
    await waitFor(() => expect(getCapital).toHaveBeenCalledTimes(3), SETTLE);
    // Settle that read's own answer: the "Refresh" left from the last one is no sign of it.
    await act(async () => {
      await getCapital.mock.results[2].value;
    });

    // Closed again, a changed run is not read until the section opens.
    fireEvent.click(screen.getByTestId("paper-capital-disclosure-toggle"));
    await act(async () => {
      await Promise.resolve();
    });
    view.rerender(<CapitalCommitmentsPanel client={{ getCapital }} refreshKey={2} />);
    await act(async () => {
      await Promise.resolve();
    });
    expect(getCapital).toHaveBeenCalledTimes(3);
    fireEvent.click(screen.getByTestId("paper-capital-disclosure-toggle"));
    await waitFor(() => expect(getCapital).toHaveBeenCalledTimes(4), SETTLE);
    await act(async () => {
      await getCapital.mock.results[3].value;
    });
    expect(screen.getByTestId("paper-capital-refresh").textContent).toBe("Refresh");
  });

  it("reads the gated capital route and refuses a failed answer", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => capital() } as Response)
      .mockResolvedValueOnce({ ok: false, status: 403, json: async () => ({ detail: "session required" }) } as Response);
    vi.stubGlobal("fetch", fetchMock);
    const client = createCapitalCommitmentsHttpClient();

    expect((await client.getCapital()).arms.map((a) => a.pack_id)).toEqual(["zeta-trend", "mid-trend", "alpha-trend"]);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/paper/capital");
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: "GET", credentials: "include" });
    await expect(client.getCapital()).rejects.toThrow("paper capital refused: 403");
  });
});

describe("Committed and free paper cash at 390 px", () => {
  const here = dirname(fileURLToPath(import.meta.url));
  const css = readFileSync(join(here, "CapitalCommitmentsPanel.signal.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const tsx = readFileSync(join(here, "CapitalCommitmentsPanel.tsx"), "utf8");
  const narrow = css.slice(css.indexOf("@media (max-width: 640px)"));

  function rule(source: string, selector: string): string {
    const at = source.indexOf(`${selector} {`);
    expect(at, `${selector} has a rule`).toBeGreaterThanOrEqual(0);
    return source.slice(at, source.indexOf("}", at));
  }

  it("gives Refresh, Retry and Details 44px touch targets on a phone", () => {
    expect(narrow).toMatch(
      /\.kbot-paper-capital \.kbot-paper-capital__button,\s*\.kbot-paper-capital \.kbot-paper-capital__details-toggle\s*\{\s*min-width:\s*44px;\s*min-height:\s*44px;/,
    );
  });

  it("stacks the figures in one column and wraps long ids, so nothing scrolls sideways", () => {
    expect(rule(narrow, ".kbot-paper-capital .kbot-paper-capital__figures")).toMatch(
      /grid-template-columns:\s*minmax\(0, 1fr\);/,
    );
    for (const selector of [
      ".kbot-paper-capital .kbot-paper-capital__run",
      ".kbot-paper-capital .kbot-paper-capital__wallet-title",
      ".kbot-paper-capital .kbot-paper-capital__callout",
      ".kbot-paper-capital .kbot-paper-capital__notes",
    ]) {
      expect(rule(css, selector)).toMatch(/overflow-wrap:\s*anywhere;/);
    }
    expect(rule(css, ".kbot-paper-capital")).toMatch(/min-width:\s*0;/);
    // No fixed width wider than a 390 px phone's column.
    for (const match of css.matchAll(/(?:^|[\s;{])(?:min-)?width:\s*(\d+)px/g)) {
      expect(Number(match[1])).toBeLessThanOrEqual(358);
    }
  });

  it("uses tokens only, with no panel inside the panel", () => {
    expect(css.toLowerCase().match(/#[0-9a-f]{3,8}\b/g) ?? []).toEqual([]);
    // Only the button paints a background; groups use hairline rules, callouts a left rule.
    const painted = [...css.matchAll(/([^{}]+)\{[^}]*\bbackground:/g)].map((m) => m[1].trim());
    expect(painted).toEqual([".kbot-paper-capital .kbot-paper-capital__button"]);
    expect(rule(css, ".kbot-paper-capital .kbot-paper-capital__callout")).toMatch(
      /border-left:\s*2px solid var\(--caution-border\);/,
    );
    // The shell paints any section.kbot-* as a panel, so the groups inside are not sections.
    expect(tsx).not.toMatch(/<section\b/);
  });
});

/**
 * Accounts (M32.8): one account per venue, in the portfolio area of Run under
 * Advanced, after Exposure by asset.
 *
 * Pinned here: it sits right after Exposure by asset and reads nothing until
 * opened; it says each venue has one account today; one row per venue the
 * engine lists, in its order; whether a key is stored is yes or no in plain
 * words, never the key; paper cash rounds on screen with the exact amount in
 * its title, and an amount that isn't one is never shown; each armed run says
 * paper or live, never paper for a live or unknown run; the last market check
 * reads in local time, overdue when the engine says so; a failed read is an
 * alert, never the empty text; a malformed row is dropped and counted, never
 * guessed; and the stylesheet holds at 390 px with 44 px targets and no panel
 * inside the panel. jsdom has no layout engine, so the 390 px proofs read the
 * shipped stylesheet.
 *
 * The fixture mirrors the backend's answer (tests/test_accounts_overview_one_per_venue.py)
 * on a synthetic clock: not market performance.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { plainTimeFromSeconds } from "../../components/format/timeFormat";
import {
  AccountsPanel,
  AccountsReadError,
  adaptAccounts,
  createAccountsHttpClient,
  type AccountsClient,
  type AccountsOverview,
} from "./AccountsPanel";

const here = dirname(fileURLToPath(import.meta.url));
const NOW = 1_772_409_600; // 2026-03-02T00:00:00Z, in seconds like the journal
const STALE_AT = NOW - 7_200;

// The viewer is in New York.
const realTz = process.env.TZ;
beforeAll(() => {
  process.env.TZ = "America/New_York";
});
afterAll(() => {
  process.env.TZ = realTz;
});

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

type Row = Record<string, unknown>;

function venueRow(venue: string, over: Row = {}): Row {
  return {
    venue,
    key: { state: "not_checked", stored: null },
    paper_wallet: { state: "none_yet", cash: [] },
    armed: { count: 0, runs: [] },
    last_tick: { state: "not_armed", ts: null },
    ...over,
  };
}

const KRAKEN = venueRow("kraken", {
  key: { state: "stored", stored: true },
  paper_wallet: {
    state: "ok",
    cash: [
      { asset: "USD", free: "1234.5678" },
      { asset: "USDT", free: "0" },
    ],
  },
  armed: {
    count: 2,
    runs: [
      { pack_id: "trend-follow", pair: "XXBTZUSD", mode: "paper" },
      { pack_id: "sol-swing", pair: "SOLUSD", mode: "live" },
    ],
  },
  last_tick: { state: "stale", ts: STALE_AT },
});

const COINBASE = venueRow("coinbase", {
  key: { state: "none", stored: false },
  paper_wallet: { state: "ok", cash: [{ asset: "USD", free: "0.10000000000000000001" }] },
  armed: { count: 1, runs: [{ pack_id: "dip-buyer", pair: "BTC-USD", mode: "paper" }] },
  last_tick: { state: "ok", ts: NOW - 60 },
});

const BINANCE = venueRow("binance", {
  armed: { count: 1, runs: [{ pack_id: "odd-mode", pair: "ETHUSDT", mode: "unknown" }] },
  last_tick: { state: "no_tick_yet", ts: null },
});

const HOLLAEX = venueRow("hollaex", { paper_wallet: { state: "not_offered", cash: [] } });

function wire(over: Row = {}): Row {
  return {
    schema_version: "1",
    // The engine's order: its venue list, sorted by id.
    venues: [BINANCE, COINBASE, HOLLAEX, KRAKEN],
    unlisted_runs: [],
    unreadable_runs: 0,
    ...over,
  };
}

function fakeClient(...bodies: Row[]): AccountsClient & { getAccounts: ReturnType<typeof vi.fn> } {
  const getAccounts = vi.fn();
  for (const body of bodies) getAccounts.mockResolvedValueOnce(adaptAccounts(body));
  return { getAccounts };
}

/** Render, open the Advanced section, and wait for the first answer. */
async function show(body: Row): Promise<HTMLElement> {
  const client = fakeClient(body);
  render(<AccountsPanel client={client} />);
  fireEvent.click(screen.getByTestId("accounts-disclosure-toggle"));
  await waitFor(() => {
    expect(client.getAccounts).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("accounts-refresh").textContent).toBe("Refresh");
    expect(screen.queryAllByTestId(/^accounts-(row|empty|unreadable-rows)$/).length).toBeGreaterThan(0);
  });
  return screen.getByTestId("accounts");
}

function rowFor(root: HTMLElement, venue: string): HTMLElement {
  const row = within(root)
    .getAllByTestId("accounts-row")
    .find((el) => el.getAttribute("data-venue") === venue);
  if (row === undefined) throw new Error(`no row for ${venue}`);
  return row;
}

function fact(row: HTMLElement, name: "key" | "cash" | "armed" | "tick"): string {
  return within(row).getByTestId(`accounts-${name}`).textContent ?? "";
}

// ---- where it sits -----------------------------------------------------------------

describe("Accounts sits in the portfolio area", () => {
  it("is mounted right after Exposure by asset, with the Run view's refresh", () => {
    const shell = readFileSync(join(here, "../../shell/WorkstationShell.tsx"), "utf8");
    const exposure = shell.indexOf("<AssetExposurePanel refreshKey={runRefreshKey} />");
    expect(exposure).toBeGreaterThan(0);
    // The next element after Exposure by asset is this panel (comments aside).
    const after = shell
      .slice(exposure + "<AssetExposurePanel refreshKey={runRefreshKey} />".length)
      .replace(/^\s*(\{\/\*[\s\S]*?\*\/\}\s*)*/, "");
    expect(after.startsWith("<AccountsPanel refreshKey={runRefreshKey} />")).toBe(true);
    expect(shell.match(/<AccountsPanel\b/g)).toHaveLength(1);
  });

  it("is its own Advanced section, closed by default, says each venue has one account, and reads nothing until opened", async () => {
    const client = fakeClient(wire());
    render(<AccountsPanel client={client} />);

    const toggle = screen.getByTestId("accounts-disclosure-toggle");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.textContent).toContain("Accounts");
    expect(toggle.textContent).toContain("Advanced");
    expect(toggle.textContent).toContain("Each venue has one account today.");
    await act(async () => {});
    expect(client.getAccounts).not.toHaveBeenCalled();

    fireEvent.click(toggle);
    await screen.findAllByTestId("accounts-row");
    expect(client.getAccounts).toHaveBeenCalledTimes(1);
  });

  it("reads again when a run changes while it is open, and keeps the last answer meanwhile", async () => {
    let answer: (body: AccountsOverview) => void = () => {};
    const client = fakeClient(wire());
    client.getAccounts.mockImplementationOnce(() => new Promise<AccountsOverview>((resolve) => (answer = resolve)));
    const { rerender } = render(<AccountsPanel client={client} refreshKey={1} />);
    fireEvent.click(screen.getByTestId("accounts-disclosure-toggle"));
    await screen.findAllByTestId("accounts-row");

    rerender(<AccountsPanel client={client} refreshKey={2} />);
    await waitFor(() => expect(client.getAccounts).toHaveBeenCalledTimes(2));
    expect(screen.getAllByTestId("accounts-row")).toHaveLength(4);
    await act(async () => {
      answer(adaptAccounts(wire({ venues: [KRAKEN] })));
    });
    expect(screen.getAllByTestId("accounts-row")).toHaveLength(1);
  });
});

// ---- what it says -----------------------------------------------------------------

describe("Accounts in plain words", () => {
  it("shows one row per venue, in the engine's order, named as each venue writes its name", async () => {
    const root = await show(wire());
    const rows = within(root).getAllByTestId("accounts-row");
    expect(rows.map((row) => row.getAttribute("data-venue"))).toEqual(["binance", "coinbase", "hollaex", "kraken"]);
    expect(rows.map((row) => row.querySelector("h3")?.textContent)).toEqual([
      "Binance",
      "Coinbase",
      "HollaEx",
      "Kraken",
    ]);
    expect(within(root).getByTestId("accounts-notes").textContent).toContain(
      "Live balances aren't shown: reading them needs a signed request to the exchange.",
    );
  });

  it("says whether a key is stored, yes or no, for every state, and never anything of the key", async () => {
    const states: Array<[unknown, string]> = [
      [{ state: "stored", stored: true }, "Key stored"],
      [{ state: "none", stored: false }, "No key stored"],
      [{ state: "incomplete", stored: false }, "Part of a key is stored, so it can't be used"],
      [{ state: "unknown", stored: null }, "Couldn't check the keychain"],
      [{ state: "not_checked", stored: null }, "Not checked: the workstation doesn't add keys for this venue"],
    ];
    const root = await show(
      wire({ venues: states.map(([key], index) => venueRow(`venue${index}`, { key })) }),
    );
    states.forEach(([, words], index) => {
      expect(fact(rowFor(root, `venue${index}`), "key")).toBe(words);
    });
  });

  it("never says a key is stored unless the engine says yes", async () => {
    const body = adaptAccounts(
      wire({
        venues: [
          venueRow("kraken", { key: { state: "stored", stored: null } }),
          venueRow("coinbase", { key: { state: "stored", stored: "yes" } }),
          venueRow("okx", { key: { state: "none", stored: true } }),
          venueRow("gate", { key: { state: "maybe", stored: true } }),
        ],
      }),
    );
    expect(body.accounts).toEqual([]);
    expect(body.unreadableRows).toBe(4);
  });

  it("shows paper cash rounded, with the exact amount in its title, and every wallet state in words", async () => {
    const root = await show(
      wire({
        venues: [
          KRAKEN,
          COINBASE,
          HOLLAEX,
          venueRow("okx", { paper_wallet: { state: "unreadable", cash: [] } }),
          venueRow("gate", { paper_wallet: { state: "ok", cash: [{ asset: "USDT", free: null }] } }),
          venueRow("bitget", { paper_wallet: { state: "ok", cash: [{ asset: "USDT", free: "0.000000000000000000001" }] } }),
          venueRow("bybit"),
        ],
      }),
    );
    const kraken = within(rowFor(root, "kraken")).getByTestId("accounts-cash");
    const amounts = within(kraken).getAllByTestId("accounts-cash-amount");
    expect(amounts.map((el) => el.textContent)).toEqual(["1,234.57 USD", "0.00 USDT"]);
    expect(amounts.map((el) => el.getAttribute("title"))).toEqual(["1234.5678 USD", "0 USDT"]);
    // Every digit the engine sent stays in the title.
    const coinbase = within(rowFor(root, "coinbase")).getByTestId("accounts-cash-amount");
    expect(coinbase.textContent).toBe("0.10 USD");
    expect(coinbase.getAttribute("title")).toBe("0.10000000000000000001 USD");
    // A nonzero amount that rounds to zero is never shown as zero.
    const bitget = within(rowFor(root, "bitget")).getByTestId("accounts-cash-amount");
    expect(bitget.textContent).toBe("under 0.01 USDT");
    expect(bitget.getAttribute("title")).toBe("0.000000000000000000001 USDT");
    expect(fact(rowFor(root, "hollaex"), "cash")).toBe("No paper trading on this venue");
    expect(fact(rowFor(root, "okx"), "cash")).toBe("The paper wallet can't be read");
    expect(fact(rowFor(root, "gate"), "cash")).toBe("USDT balance can't be read");
    expect(fact(rowFor(root, "bybit"), "cash")).toBe("No paper wallet yet. A paper run's first market check makes one.");
  });

  it("names each armed run as paper or live, and never a live or unknown run as paper", async () => {
    const root = await show(wire());
    const kraken = within(rowFor(root, "kraken")).getAllByTestId("accounts-run");
    expect(kraken.map((el) => el.textContent)).toEqual(["trend-follow on BTC/USD (paper)", "sol-swing on SOL/USD (live)"]);
    expect(kraken.map((el) => el.getAttribute("data-mode"))).toEqual(["paper", "live"]);
    const binance = within(rowFor(root, "binance")).getAllByTestId("accounts-run");
    expect(binance.map((el) => el.textContent)).toEqual(["odd-mode on ETH/USDT (mode not known)"]);
    expect(fact(rowFor(root, "kraken"), "armed")).not.toMatch(/sol-swing[^()]*\(paper\)/);
    expect(fact(rowFor(root, "hollaex"), "armed")).toBe("Nothing armed");
  });

  it("reads the last market check in local time, overdue when the engine says so, and every other state in words", async () => {
    const root = await show(
      wire({
        venues: [KRAKEN, COINBASE, BINANCE, HOLLAEX, venueRow("okx", { last_tick: { state: "unknown", ts: null } })],
      }),
    );
    const overdue = plainTimeFromSeconds(STALE_AT);
    expect(fact(rowFor(root, "kraken"), "tick")).toBe(`Overdue. Last check ${overdue.text}`);
    expect(within(rowFor(root, "kraken")).getByTestId("accounts-tick").getAttribute("data-overdue")).toBe("1");
    const ok = plainTimeFromSeconds(NOW - 60);
    expect(fact(rowFor(root, "coinbase"), "tick")).toBe(ok.text);
    const time = within(rowFor(root, "coinbase")).getByTestId("accounts-tick").querySelector("time");
    expect(time?.getAttribute("dateTime")).toBe(ok.iso);
    expect(fact(rowFor(root, "binance"), "tick")).toBe("No market check yet");
    expect(fact(rowFor(root, "hollaex"), "tick")).toBe("None: nothing is armed here");
    expect(fact(rowFor(root, "okx"), "tick")).toBe("Couldn't read the market check record");
  });

  it("names runs armed on a venue it doesn't list, and counts armed entries it can't read", async () => {
    const root = await show(
      wire({
        unlisted_runs: [{ venue: "examplex", pack_id: "elsewhere", pair: "BTCUSD", mode: "paper" }],
        unreadable_runs: 2,
      }),
    );
    expect(within(root).getByTestId("accounts-unlisted").textContent).toBe(
      "Also armed on a venue not listed here: elsewhere on BTC/USD at examplex (paper).",
    );
    expect(within(root).getByTestId("accounts-unreadable-runs").textContent).toBe(
      "2 armed runs in config.json can't be read, so they aren't shown.",
    );
  });

  it("shows an empty list plainly, and a failed read as an alert, never as the empty text", async () => {
    const root = await show(wire({ venues: [] }));
    expect(within(root).getByTestId("accounts-empty").textContent).toBe(
      "Krellbot lists no venues, so there are no accounts to show.",
    );
    expect(within(root).queryByTestId("accounts-error")).toBeNull();
    cleanup();

    const failing: AccountsClient = { getAccounts: vi.fn().mockRejectedValue(new AccountsReadError(500, "accounts_unavailable")) };
    render(<AccountsPanel client={failing} />);
    fireEvent.click(screen.getByTestId("accounts-disclosure-toggle"));
    const error = await screen.findByTestId("accounts-error");
    expect(error.getAttribute("role")).toBe("alert");
    expect(error.textContent).toBe("Could not read accounts. Check the workstation is running.");
    expect(screen.queryByTestId("accounts-empty")).toBeNull();
    expect(screen.queryAllByTestId("accounts-row")).toEqual([]);
    expect(screen.getByTestId("accounts").textContent).not.toMatch(/no accounts|nothing armed|no key stored/i);
  });

  it("says plainly when the run settings file can't be read, and keeps the last answer on screen", async () => {
    const client = fakeClient(wire());
    client.getAccounts.mockRejectedValueOnce(new AccountsReadError(409, "accounts_config_unreadable"));
    render(<AccountsPanel client={client} />);
    fireEvent.click(screen.getByTestId("accounts-disclosure-toggle"));
    await screen.findAllByTestId("accounts-row");
    fireEvent.click(screen.getByTestId("accounts-refresh"));
    const error = await screen.findByTestId("accounts-error");
    expect(error.textContent).toBe(
      "Krellbot can't read config.json, the file that lists armed runs, so it can't show accounts.The rows below are from the last read.",
    );
    expect(error.textContent).not.toContain("409");
    expect(screen.getAllByTestId("accounts-row")).toHaveLength(4);
  });

  it("says it is reading while the first answer is out", async () => {
    const pending: AccountsClient = { getAccounts: vi.fn(() => new Promise<AccountsOverview>(() => {})) };
    render(<AccountsPanel client={pending} />);
    fireEvent.click(screen.getByTestId("accounts-disclosure-toggle"));
    expect((await screen.findByTestId("accounts-loading")).textContent).toBe("Reading accounts…");
    expect(screen.queryByTestId("accounts-empty")).toBeNull();
  });
});

// ---- J10.1's wording rule, and no claim about performance ------------------------------

describe("Accounts never says P&L, equity, profit or returns", () => {
  it("holds in every state: rows, unlisted, unreadable, empty, failed, loading", async () => {
    const says = /P&L|equity|profit|return|gain|performance/i;
    for (const body of [wire(), wire({ venues: [] }), wire({ unlisted_runs: [{ venue: "x1", pack_id: "p", pair: "BTCUSD", mode: "live" }], unreadable_runs: 1 })]) {
      await show(body);
      expect(screen.getByTestId("accounts-disclosure").textContent).not.toMatch(says);
      cleanup();
    }
    const failing: AccountsClient = { getAccounts: vi.fn().mockRejectedValue(new Error("x")) };
    render(<AccountsPanel client={failing} />);
    fireEvent.click(screen.getByTestId("accounts-disclosure-toggle"));
    await screen.findByTestId("accounts-error");
    expect(screen.getByTestId("accounts-disclosure").textContent).not.toMatch(says);
  });
});

// ---- the wire ---------------------------------------------------------------------

describe("Accounts reads the wire carefully", () => {
  it("drops a malformed row rather than guess, and refuses a body without its lists", () => {
    const body = adaptAccounts(
      wire({
        venues: [
          KRAKEN,
          // A float for cash: never shown as an amount.
          venueRow("coinbase", { paper_wallet: { state: "ok", cash: [{ asset: "USD", free: 1234.5 }] } }),
          venueRow("okx", { paper_wallet: { state: "ok", cash: [{ asset: "USD", free: "1e3" }] } }),
          venueRow("gate", { armed: { count: 2, runs: [{ pack_id: "p", pair: "BTCUSDT", mode: "paper" }] } }),
          venueRow("bybit", { armed: { count: 1, runs: [{ pack_id: "p", pair: "BTCUSDT", mode: "PAPER" }] } }),
          venueRow("mexc", { last_tick: { state: "ok", ts: null } }),
          venueRow("xt", { paper_wallet: { state: "fine", cash: [] } }),
          venueRow(""),
          "x",
        ],
      }),
    );
    expect(body.accounts.map((a) => a.venue)).toEqual(["kraken"]);
    expect(body.unreadableRows).toBe(8);
    expect(() => adaptAccounts({ venues: {} })).toThrow("accounts body malformed");
    expect(() => adaptAccounts(wire({ unreadable_runs: -1 }))).toThrow("accounts body malformed");
    expect(() => adaptAccounts(wire({ unlisted_runs: null }))).toThrow("accounts body malformed");
  });

  it("counts a malformed unlisted run as an armed run it can't show", () => {
    const body = adaptAccounts(
      wire({ unlisted_runs: [{ venue: "examplex", pack_id: "p", pair: "BTCUSD", mode: "live" }, { venue: 1 }], unreadable_runs: 1 }),
    );
    expect(body.unlisted.map((run) => run.mode)).toEqual(["live"]);
    expect(body.unreadableRuns).toBe(2);
  });

  it("says how many rows couldn't be read, never that there are no accounts", async () => {
    const root = await show(wire({ venues: ["x", venueRow("okx", { key: { state: "stored", stored: false } })] }));
    expect(within(root).getByTestId("accounts-unreadable-rows").textContent).toBe(
      "2 venues couldn't be read, so they aren't shown.",
    );
    expect(within(root).queryByTestId("accounts-empty")).toBeNull();
  });

  it("reads GET /api/v1/accounts with the session, and fails on a refusal with its status and code", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => wire() })
      .mockResolvedValueOnce({ ok: false, status: 409, json: async () => ({ code: "accounts_config_unreadable" }) })
      .mockResolvedValueOnce({ ok: false, status: 403, json: async () => ({ detail: "session required" }) })
      .mockResolvedValueOnce({
        ok: false,
        status: 500,
        json: async () => {
          throw new Error("not JSON");
        },
      });
    vi.stubGlobal("fetch", fetchMock);
    const client = createAccountsHttpClient();

    expect((await client.getAccounts()).accounts.map((a) => a.venue)).toEqual(["binance", "coinbase", "hollaex", "kraken"]);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/accounts");
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: "GET", credentials: "include" });
    await expect(client.getAccounts()).rejects.toMatchObject({ status: 409, code: "accounts_config_unreadable" });
    await expect(client.getAccounts()).rejects.toMatchObject({ status: 403, code: null });
    await expect(client.getAccounts()).rejects.toMatchObject({ status: 500, code: null });
  });
});

// ---- 390 px, 44 px, one surface -------------------------------------------------------

describe("Accounts at 390 px", () => {
  const css = readFileSync(join(here, "AccountsPanel.signal.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const tsx = readFileSync(join(here, "AccountsPanel.tsx"), "utf8");
  const narrow = css.slice(css.indexOf("@media (max-width: 640px)"));

  function rule(source: string, selector: string): string {
    const index = source.indexOf(`${selector} {`);
    expect(index, `${selector} has a rule`).toBeGreaterThanOrEqual(0);
    return source.slice(index, source.indexOf("}", index));
  }

  it("gives Refresh a 44 px touch target on a phone", () => {
    expect(tsx).toMatch(/import "\.\/AccountsPanel\.signal\.css"/);
    expect(rule(narrow, ".kbot-accounts .kbot-accounts__button")).toMatch(/min-width:\s*44px;\s*min-height:\s*44px;/);
  });

  it("stacks the facts in one column and wraps long words, so nothing scrolls sideways", () => {
    expect(rule(narrow, ".kbot-accounts .kbot-accounts__facts")).toMatch(/grid-template-columns:\s*minmax\(0, 1fr\);/);
    for (const selector of [
      ".kbot-accounts .kbot-accounts__row",
      ".kbot-accounts .kbot-accounts__venue",
      ".kbot-accounts .kbot-accounts__fact dd",
      ".kbot-accounts .kbot-accounts__callout",
      ".kbot-accounts .kbot-accounts__notes",
      ".kbot-accounts .kbot-accounts__text",
    ]) {
      expect(rule(css, selector)).toMatch(/overflow-wrap:\s*anywhere;/);
    }
    expect(rule(css, ".kbot-accounts")).toMatch(/min-width:\s*0;/);
    for (const match of css.matchAll(/(?:^|[\s;{])(?:min-)?width:\s*(\d+)px/g)) {
      expect(Number(match[1])).toBeLessThanOrEqual(358);
    }
    expect(css).not.toMatch(/white-space:\s*nowrap/);
  });

  it("uses tokens only, with no panel inside the panel and no inline style", () => {
    expect(css.toLowerCase().match(/#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/g) ?? []).toEqual([]);
    const painted = [...css.matchAll(/([^{}]+)\{[^}]*\bbackground:/g)].map((m) => m[1].trim());
    expect(painted).toEqual([".kbot-accounts .kbot-accounts__button"]);
    expect(css).not.toMatch(/box-shadow/);
    expect(rule(css, ".kbot-accounts .kbot-accounts__callout")).toMatch(/border-left:\s*2px solid var\(--caution-border\);/);
    expect(rule(css, ".kbot-accounts .kbot-accounts__row")).toMatch(/border-top:\s*1px solid var\(--line\);/);
    expect(tsx).not.toMatch(/<section\b/);
    expect(tsx).not.toMatch(/style=\{/);
  });

  it("renders no section and nothing block-level inside a paragraph", async () => {
    const root = await show(wire({ unlisted_runs: [{ venue: "x1", pack_id: "p", pair: "BTCUSD", mode: "paper" }], unreadable_runs: 1 }));
    expect(root.tagName).toBe("DIV");
    expect(root.querySelector("section")).toBeNull();
    expect(root.querySelector("p div, p ul, p dl, p p")).toBeNull();
  });
});

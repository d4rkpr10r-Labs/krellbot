/**
 * The screens that kept maps of venue names name venues from the engine's
 * venue capability matrix, and no screen keeps a map of its own (M46.H1).
 *
 * The reader, `venueDisplayName` in `api/venueNames.ts`:
 * - once the matrix is read, gives the name the engine serves for the venue
 *   (`display_name`), and claims none for a venue the matrix does not list;
 * - for a venue the matrix lists with no name (an engine older than the
 *   field, or one with no name for it), gives this build's name;
 * - before the read and when the read fails, gives this build's name, and
 *   this build's names are the engine's (read here from its registry);
 * - never throws, and a component that uses it renders again when the read
 *   arrives, fails or is forgotten.
 *
 * Each screen that kept a map of names reads them through it, and a source
 * scan finds no map of venue names left in the workstation outside the
 * build's one copy (`components/format/marketName.ts`).
 *
 * Fake fetch only: no network, no keys, no orders.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { act, cleanup, render, screen } from "@testing-library/react";
import { createElement, type JSX } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { confirmTitle, doneLine } from "../features/krell/toolPhrases";
import { LivePreflight } from "../features/deployments/LivePreflight";
import { paperCommandLine } from "../features/operations/paperCommandLine";
import { OwnedStrategyForm } from "../features/strategies/OwnedStrategyForm";
import { VENUES, seedOwnedStrategyForm } from "../features/strategies/ownedStrategy";
import {
  adaptVenueCapabilityMatrix,
  forgetVenueCapabilityMatrix,
  loadVenueCapabilityMatrix,
  qualifiedLiveVenues,
  venueCapabilityMatrixRead,
} from "../markets/qualifiedLiveVenues";
import { useVenueMatrixRead, venueDisplayName, venueNameOrId } from "./venueNames";

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const REPO = resolve(SRC, "../..");

afterEach(() => {
  cleanup();
  forgetVenueCapabilityMatrix();
  vi.restoreAllMocks();
});

// ---- fixtures ------------------------------------------------------------------

type Fields = Record<string, unknown>;

/** One record as the engine serves it; `name` undefined leaves `display_name` out, as an older engine does. */
function record(venue: string, name?: string | null, qualified = venue === "kraken" || venue === "coinbase"): Fields {
  return {
    venue,
    ...(name === undefined ? {} : { display_name: name }),
    region: "global endpoint only",
    paper: true,
    live: { qualified, paper_only: !qualified },
    public_data: { scheduled: true, host: `api.${venue}.example` },
    research: { batch: qualified, load_candles: true },
    keys: { web_onboarding: qualified },
    preflight: { supported: qualified, web_live_arm: qualified },
    stop: {
      capability: "unsupported",
      mechanism: "orders_disabled",
      qualification: "unqualified",
      limit_buffer_bps: null,
      expiry_seconds: null,
    },
  };
}

function body(...records: unknown[]) {
  return { schema_version: "1", venues: records };
}

function answering(payload: unknown, status = 200): typeof fetch {
  return vi.fn(async () => new Response(JSON.stringify(payload), { status })) as unknown as typeof fetch;
}

async function engineServes(payload: unknown, status = 200): Promise<void> {
  await act(async () => {
    await loadVenueCapabilityMatrix(answering(payload, status));
  });
}

/** The engine's one registry of names, read from its source. */
function engineNames(): Map<string, string> {
  const source = readFileSync(resolve(REPO, "src/krellbot/application/venue_display_names.py"), "utf8");
  const names = new Map<string, string>();
  for (const match of source.matchAll(/^\s+"([a-z0-9]+)": "([^"]+)",$/gm)) {
    names.set(match[1], match[2]);
  }
  return names;
}

/** Every venue the engine names, each with its own name, as the engine would serve them. */
function engineMatrix(rename: Record<string, string> = {}) {
  return body(...[...engineNames()].map(([venue, name]) => record(venue, rename[venue] ?? name)));
}

// ---- the reader ----------------------------------------------------------------

describe("a venue's name comes from the engine's matrix", () => {
  it("reads the engine's registry of names, which names every venue the workstation trades", () => {
    const names = engineNames();
    expect(names.size).toBeGreaterThanOrEqual(VENUES.length);
    for (const venue of VENUES) {
      expect(names.get(venue), venue).toMatch(/\S/);
    }
  });

  it("before the matrix is read, names each venue as this build does, which is as the engine does", () => {
    expect(venueCapabilityMatrixRead()).toEqual({ state: "unread" });
    for (const [venue, name] of engineNames()) {
      expect(venueDisplayName(venue)).toBe(name);
      expect(venueNameOrId(venue)).toBe(name);
    }
    expect(venueDisplayName("examplex")).toBeNull();
    expect(venueNameOrId("examplex")).toBe("examplex");
  });

  it("once the matrix is read, names each venue as the engine's matrix does", async () => {
    await engineServes(engineMatrix({ kraken: "Kraken (engine)", gate: "Gate (engine)" }));

    expect(venueDisplayName("kraken")).toBe("Kraken (engine)");
    expect(venueNameOrId("gate")).toBe("Gate (engine)");
    expect(venueDisplayName("cryptocom")).toBe("Crypto.com");
  });

  it("claims no name for a venue the matrix does not list", async () => {
    await engineServes(body(record("kraken", "Kraken")));

    expect(venueDisplayName("kraken")).toBe("Kraken");
    expect(venueDisplayName("coinbase")).toBeNull();
    expect(venueNameOrId("coinbase")).toBe("coinbase");
    expect(venueDisplayName("examplex")).toBeNull();
  });

  it("names a venue this build's way when an older engine serves no name, or the engine has none", async () => {
    await engineServes(body(record("kraken"), record("coinbase", null), record("examplex", null)));

    expect(venueCapabilityMatrixRead().state).toBe("read");
    expect(venueDisplayName("kraken")).toBe("Kraken");
    expect(venueDisplayName("coinbase")).toBe("Coinbase");
    // Neither the engine nor this build names it: no name is made up.
    expect(venueDisplayName("examplex")).toBeNull();
    expect(venueNameOrId("examplex")).toBe("examplex");
  });

  it("names each venue as this build does when the read is refused or fails", async () => {
    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }), 403);

    expect(venueCapabilityMatrixRead()).toEqual({ state: "failed" });
    expect(venueDisplayName("kraken")).toBe("Kraken");
    expect(venueDisplayName("binanceus")).toBe("Binance.US");
    expect(venueDisplayName("examplex")).toBeNull();
  });

  it("names each venue as this build does again once the read is forgotten for a new session", async () => {
    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }));
    expect(venueDisplayName("kraken")).toBe("Kraken (engine)");

    act(() => {
      forgetVenueCapabilityMatrix();
    });
    expect(venueDisplayName("kraken")).toBe("Kraken");
  });

  it.each([
    ["a number", 7],
    ["an empty name", ""],
    ["a blank name", "   "],
    ["an object", { text: "Kraken" }],
    ["a list", ["Kraken"]],
    ["true", true],
  ])("refuses a name that is %s, so the whole read fails closed", async (_label, name) => {
    const payload = body(record("coinbase", "Coinbase"), { ...record("kraken", "Kraken"), display_name: name });

    expect(adaptVenueCapabilityMatrix(payload)).toBeNull();
    await engineServes(payload);
    expect(venueCapabilityMatrixRead()).toEqual({ state: "failed" });
    expect(qualifiedLiveVenues()).toEqual([]);
    expect(venueDisplayName("kraken")).toBe("Kraken");
  });

  it("keeps the engine's name in the adapted record, and no name where the engine serves none", () => {
    const matrix = adaptVenueCapabilityMatrix(body(record("kraken", "Kraken"), record("coinbase", null), record("mexc")));

    expect(matrix).not.toBeNull();
    const [kraken, coinbase, mexc] = matrix!.venues;
    expect(kraken.display_name).toBe("Kraken");
    expect("display_name" in coinbase).toBe(false);
    expect("display_name" in mexc).toBe(false);
  });

  it.each(["", "constructor", "__proto__", "toString", "hasOwnProperty", "<b>evil</b>", "KRAKEN", " kraken"])(
    "never throws, and claims no name, for the venue id %j",
    async (venue) => {
      expect(venueDisplayName(venue)).toBeNull();
      expect(venueNameOrId(venue)).toBe(venue);
      await engineServes(engineMatrix());
      expect(venueDisplayName(venue)).toBeNull();
      expect(venueNameOrId(venue)).toBe(venue);
    },
  );
});

// ---- screens render again when the read changes ---------------------------------

function Probe({ venue }: { venue: string }): JSX.Element {
  const read = useVenueMatrixRead();
  return createElement("p", { "data-testid": "probe" }, venueNameOrId(venue, read));
}

describe("a screen that names a venue renders again when the read changes", () => {
  it("shows the engine's name once the matrix arrives, and this build's again once it is forgotten", async () => {
    render(createElement(Probe, { venue: "kraken" }));
    expect(screen.getByTestId("probe").textContent).toBe("Kraken");

    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }));
    expect(screen.getByTestId("probe").textContent).toBe("Kraken (engine)");

    act(() => {
      forgetVenueCapabilityMatrix();
    });
    expect(screen.getByTestId("probe").textContent).toBe("Kraken");
  });

  it("shows the venue id as sent once the matrix arrives without it", async () => {
    render(createElement(Probe, { venue: "gate" }));
    expect(screen.getByTestId("probe").textContent).toBe("Gate");

    await engineServes(body(record("kraken", "Kraken")));
    expect(screen.getByTestId("probe").textContent).toBe("gate");
  });

  it("Deploy's live preflight table names each venue from the matrix", async () => {
    render(createElement(LivePreflight));
    const nameOf = (venue: string) =>
      screen.getByTestId(`live-preflight-venue-${venue}`).querySelector("th")?.textContent;
    expect(nameOf("cryptocom")).toBe("Crypto.com");

    await engineServes(engineMatrix({ cryptocom: "Crypto.com (engine)", kraken: "Kraken (engine)" }));
    expect(nameOf("cryptocom")).toBe("Crypto.com (engine)");
    expect(nameOf("kraken")).toBe("Kraken (engine)");
    expect(nameOf("okx")).toBe("OKX");
  });

  it("the owned strategy form names each venue from the matrix, paper-only venues marked paper", async () => {
    render(
      createElement(OwnedStrategyForm, {
        state: seedOwnedStrategyForm(),
        basePack: null,
        onStateChange: () => undefined,
        onApply: () => undefined,
      }),
    );
    const options = () =>
      Array.from((screen.getByLabelText("Market venue") as HTMLSelectElement).options).map((option) => option.textContent);
    expect(options()).toContain("Kraken");
    expect(options()).toContain("Gate (paper)");
    expect(options()).toContain("Binance.US (paper)");

    await engineServes(engineMatrix({ kraken: "Kraken (engine)", gate: "Gate (engine)" }));
    expect(options()).toContain("Kraken (engine)");
    expect(options()).toContain("Gate (engine) (paper)");
    expect(options()).toHaveLength(VENUES.length);
  });
});

// ---- helpers that build lines with venue names read through the reader ----------

describe("lines built with a venue name read it through the reader", () => {
  const load = { venue: "gate", pair: "BTC_USDT", timeframe: "1h", bars: 500 };

  it("Krell's confirm question and result line name the venue from the matrix", async () => {
    expect(confirmTitle("load_candles", load)).toBe("Load prices for BTC_USDT from Gate?");
    expect(doneLine("load_candles", { tool: "load_candles", ok: true, ...load, bars_loaded: 500 })).toBe(
      "Loaded 500 BTC_USDT 1h candles from Gate",
    );

    await engineServes(engineMatrix({ gate: "Gate (engine)" }));
    expect(confirmTitle("load_candles", load)).toBe("Load prices for BTC_USDT from Gate (engine)?");
  });

  it("Krell's confirm question leaves out a venue no one names, and never echoes it", async () => {
    expect(confirmTitle("load_candles", { ...load, venue: "<b>evil</b>" })).toBe("Load prices for BTC_USDT?");
    await engineServes(body(record("kraken", "Kraken")));
    expect(confirmTitle("load_candles", load)).toBe("Load prices for BTC_USDT?");
  });

  it("the Operations journal line names the venue from the matrix", async () => {
    const row = {
      ts: 1_800_000_000,
      kind: "paper_command",
      venue: "kraken",
      pack: "btc-sma",
      bar_ts: 0,
      mode: "paper" as const,
      detail: { command: "disarm", outcome: "applied", code: "disarmed", venue: "kraken", pair: "XBTUSD", mode: "paper" },
    };
    expect(paperCommandLine(row)).toBe("Stopped BTC/USD on Kraken (paper)");

    await engineServes(engineMatrix({ kraken: "Kraken (engine)" }));
    expect(paperCommandLine(row)).toBe("Stopped BTC/USD on Kraken (engine) (paper)");
  });
});

// ---- no screen keeps its own names --------------------------------------------------

/** The build's one copy of the names, used only until the matrix is read; pinned to the engine's registry. */
const BUILD_COPY = "components/format/marketName.ts";

/** Spellings the screens' old maps used that the engine does not. */
const OLD_SPELLINGS: ReadonlyArray<readonly [string, string]> = [["gate", "Gate.io"]];

function escaped(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

type CopyPatterns = { wholeLiteral: RegExp; jsxText: RegExp; idOnLine: RegExp; nameStarts: RegExp };

/**
 * For each venue: its name as a whole string ("Kraken", "Kraken (paper)"), as
 * the start of JSX text (">Kraken<", ">Kraken · BTC/USD"), or anywhere a
 * string or JSX text starts with it on a line that also holds the venue id as
 * a string or a key (`kraken: "Kraken"`, `["kraken", "Kraken"]`).
 */
function copyPatterns(names: ReadonlyArray<readonly [string, string]>): CopyPatterns[] {
  return names.map(([venue, name]) => {
    const n = escaped(name);
    const id = escaped(venue);
    return {
      wholeLiteral: new RegExp(`(["'\`])${n}(?: \\(paper\\))?\\1`),
      jsxText: new RegExp(`>\\s*${n}\\s*(?:<|·|\\{)`),
      idOnLine: new RegExp(`(["'\`])${id}\\1|\\b${id}\\s*:`),
      nameStarts: new RegExp(`["'\`>]${n}(?![A-Za-z0-9])`),
    };
  });
}

/** The lines of `source` that hold a venue name as a map entry, a row, a label or an option of their own. */
function venueNameCopies(source: string, names: ReadonlyArray<readonly [string, string]>): string[] {
  const patterns = copyPatterns(names);
  const found: string[] = [];
  for (const line of source.split("\n")) {
    const copy = patterns.some(
      ({ wholeLiteral, jsxText, idOnLine, nameStarts }) =>
        wholeLiteral.test(line) || jsxText.test(line) || (idOnLine.test(line) && nameStarts.test(line)),
    );
    if (copy) {
      found.push(line.trim());
    }
  }
  return found;
}

function sourceFiles(dir: string): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(dir)) {
    const path = resolve(dir, entry);
    if (statSync(path).isDirectory()) {
      files.push(...sourceFiles(path));
    } else if (/\.tsx?$/.test(entry) && !/\.test\.tsx?$/.test(entry)) {
      files.push(path);
    }
  }
  return files;
}

describe("no screen keeps its own map of venue names", () => {
  const names = [...engineNames(), ...OLD_SPELLINGS];

  it("finds a map, a row, a label or an option that spells a venue's name", () => {
    expect(venueNameCopies('  kraken: "Kraken",', names)).toHaveLength(1);
    expect(venueNameCopies('  binance: "Binance (paper)",', names)).toHaveLength(1);
    expect(venueNameCopies('  ["gate", "Gate.io"], ["kucoin", "KuCoin"],', names)).toHaveLength(1);
    expect(venueNameCopies('  { id: "okx", name: "OKX", market: "BTC/USDT" },', names)).toHaveLength(1);
    expect(venueNameCopies('    label: "Coinbase",', names)).toHaveLength(1);
    expect(venueNameCopies('<option value="kraken">Kraken · BTC/USD</option>', names)).toHaveLength(1);
    expect(venueNameCopies('<option value="coinbase">Coinbase</option>', names)).toHaveLength(1);
    expect(venueNameCopies('{venue === "kraken" ? "Kraken" : "Coinbase"} · BTC/USD', names)).toHaveLength(1);
  });

  it("leaves copy that only mentions a venue alone", () => {
    for (const line of [
      '"Enter the API key and private key from Kraken. Allow trading and disable withdrawals."',
      'reach: "Kraken serves only its latest 720 bars.",',
      "and one or two Kraken or Coinbase paper markets. Advanced JSON stays",
      'title: "Coinbase exchange key",',
      "For Kraken BTC/USD grant XXBTZUSD (not BTC/USD, BTCUSD, or XBTUSD).",
      '<option value="kraken">{venueNameOrId("kraken", read)}</option>',
      'const venue = "kraken";',
      'expect(nameOf("okx")).toBe(venue);',
    ]) {
      expect(venueNameCopies(line, names), line).toEqual([]);
    }
  });

  it("finds none in the workstation's source outside the build's one copy", () => {
    const copies: string[] = [];
    for (const path of sourceFiles(SRC)) {
      const file = relative(SRC, path).split("\\").join("/");
      if (file === BUILD_COPY) {
        continue;
      }
      for (const line of venueNameCopies(readFileSync(path, "utf8"), names)) {
        copies.push(`${file}: ${line}`);
      }
    }
    expect(copies).toEqual([]);
  });

  it("the build's one copy holds exactly the engine's names", () => {
    const source = readFileSync(resolve(SRC, BUILD_COPY), "utf8");
    const entries = [...source.matchAll(/\["([a-z0-9]+)", "([^"]+)"\]/g)].map((match) => [match[1], match[2]]);
    expect(new Map(entries as Array<[string, string]>)).toEqual(engineNames());
    expect(entries).toHaveLength(engineNames().size);
  });

  it.each([
    "features/krell/toolPhrases.ts",
    "features/operations/paperCommandLine.ts",
    "features/settings/SettingsView.tsx",
    "features/strategies/OwnedStrategyForm.tsx",
    "features/onboarding/FirstRunWizard.tsx",
    "features/paper/CapitalCommitmentsPanel.tsx",
    "features/portfolio/AssetExposurePanel.tsx",
    "features/deployments/LivePreflight.tsx",
    "features/research/ResearchView.tsx",
    "features/referral/ReferralDisclosurePanel.tsx",
  ])("%s names venues through the reader", (file) => {
    const source = readFileSync(resolve(SRC, file), "utf8");
    expect(source).toMatch(/from "\.\.\/\.\.\/api\/venueNames"/);
    expect(source).toMatch(/\bvenue(?:DisplayName|NameOrId)\(/);
    expect(source).not.toMatch(/formatVenueName/);
    if (file.endsWith(".tsx")) {
      // It renders again when the read changes.
      expect(source).toMatch(/\buseVenueMatrixRead\(\)/);
    }
  });

  it.each([
    ["features/krell/ConfirmCard.tsx", "confirmTitle("],
    ["features/krell/ToolResultCard.tsx", "doneLine("],
    ["features/operations/JournalBrowsePanel.tsx", "paperCommandLine("],
  ])("%s renders again when the read changes, for the venue names in its lines", (file, line) => {
    const source = readFileSync(resolve(SRC, file), "utf8");
    expect(source).toContain(line);
    expect(source).toMatch(/\buseVenueMatrixRead\(\)/);
  });
});

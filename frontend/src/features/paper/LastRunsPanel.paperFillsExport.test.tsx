/**
 * The paper fills CSV export on Paper runs (M30.3).
 *
 * `POST /api/v1/paper/fills/export` sends every paper fill as rows of exact
 * strings; the panel writes them as the CSV docs/export-schema.md documents,
 * through the rehearsal fills export's formula guard, and saves it as
 * `krellbot-paper-fills-<UTC yyyymmddHHMMSS>.csv`. Pinned here:
 *
 * - the button, only for a client that can export, in plain words;
 * - the file: the documented columns in order (read from the document
 *   itself), RFC 4180 quoting and CRLF line endings, every cell exactly as
 *   sent but for the guard;
 * - the guard: no text cell starts with `=`, `+`, `-`, `@`, a tab or a CR
 *   unescaped, and number cells stay exact;
 * - the error state: a refusal saves nothing and says why in plain words,
 *   with the code only under a closed Details;
 * - the HTTP client: the home export's gate headers, and a body in any other
 *   shape refused, never written.
 *
 * The rows are fixture strings in an in-memory fake, not the engine's and not
 * market data.
 */

import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { WorkstationShell } from "../../shell/WorkstationShell";
import { clickShellNav } from "../../shell/navTestUtils";
import { chooseAdvancedRunMode } from "../run-guided/runModeTestUtils";
import { LastRunsPanel, paperFillsFilename, toPaperFillsCsv } from "./LastRunsPanel";
import {
  PAPER_FILLS_CSV_COLUMNS,
  PAPER_FILLS_CSV_NUMBER_COLUMNS,
  PaperFillsExportError,
  adaptPaperFillsExport,
  createLastRunsHttpClient,
  createPaperFillsExportHttpClient,
  type PaperClient,
  type PaperFillsExport,
  type PaperFillsExportClient,
  type PaperHistory,
  type PaperRunsClient,
} from "./client";
import { guardFormula } from "./RehearsalFillsCsvExport";

vi.mock("../../session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../session")>()),
  redeemBootstrap: vi.fn(async () => undefined),
  recoverCsrf: vi.fn(async () => true),
}));

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

beforeAll(() => {
  if (typeof globalThis.ResizeObserver !== "function") {
    globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
  }
});

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), "../../../..");
const BUTTON = "Export paper fills (CSV)";
const NOW = new Date(Date.UTC(2026, 11, 2, 9, 30, 5));
const FILENAME = "krellbot-paper-fills-20261202093005.csv";

/** `[number, column, type]` for each row of the Columns table in docs/export-schema.md. */
function documentedColumns(): Array<[number, string, string]> {
  const doc = readFileSync(resolve(REPO, "docs/export-schema.md"), "utf8");
  const section = doc.split("\n## Paper fills CSV\n")[1].split("\n## ")[0];
  const table = section.split("\n### Columns\n")[1].split("\n### ")[0];
  return Array.from(table.matchAll(/^\| (\d+) \| `([a-z_]+)` \| (\w+) \|/gm), (m) => [Number(m[1]), m[2], m[3]]);
}

function row(cells: Partial<Record<(typeof PAPER_FILLS_CSV_COLUMNS)[number], string>>): string[] {
  return PAPER_FILLS_CSV_COLUMNS.map((column) => cells[column] ?? "");
}

const SEED = row({
  row_type: "starting_cash",
  venue: "coinbase",
  pair: "ETH-USD",
  quote_asset: "USD",
  pack_id: "j10-eth-breakout",
  mode: "paper",
  amount: "1000",
});
const BUY = row({
  row_type: "fill",
  venue: "coinbase",
  pair: "ETH-USD",
  base_asset: "ETH",
  quote_asset: "USD",
  side: "buy",
  kind: "market",
  qty: "0.10000000",
  price: "3048.51",
  fee: "3.91",
  fee_source: "recorded",
  fee_asset: "USD",
  fee_asset_source: "derived_quote",
  ts_ms: "1772409600123",
  time_utc: "2026-03-02T00:00:00.123Z",
  fill_id: "4debcc19bb593dac90",
  pack_id: "j10-eth-breakout",
  attribution: "run",
  mode: "paper",
});
const HOSTILE = row({
  row_type: "fill",
  venue: "coinbase",
  pair: "ETH-USD",
  base_asset: "ETH",
  quote_asset: "USD",
  side: "sell",
  kind: "stop",
  qty: "0.00000001",
  price: "3059.98",
  fee: "0",
  fee_source: "derived_taker_bps",
  fee_asset: "@SUM(A1)",
  fee_asset_source: "recorded",
  ts_ms: "1772409600124",
  time_utc: "2026-03-02T00:00:00.124Z",
  fill_id: '=HYPERLINK("http://x","y")',
  order_coid: "-2+3",
  pack_id: "+cmd",
  attribution: "not_linked",
  mode: "paper",
  note: "a,b\r\nc\td",
});

function exported(rows: string[][] = [SEED, BUY, HOSTILE], skippedFills = 0): PaperFillsExport {
  return {
    columns: [...PAPER_FILLS_CSV_COLUMNS],
    rows,
    fills: rows.filter((cells) => cells[0] === "fill").length,
    skippedFills,
  };
}

const HISTORY: PaperHistory = {
  schema_version: "1",
  runs: [
    {
      venue: "coinbase",
      pair: "ETH-USD",
      pack_id: "j10-eth-breakout",
      first_ts_ms: Date.UTC(2026, 2, 2, 0, 0, 0),
      last_ts_ms: Date.UTC(2026, 2, 2, 5, 0, 0),
      ticks_total: 3,
      last_refusal_code: null,
      mode: "paper",
      status: "active",
      summary: "3 ticks, 1 fill, no refusal, active",
      recent_fills: [{ coid: "4debcc19bb593dac90", side: "buy", ts_ms: Date.UTC(2026, 2, 2, 0, 0, 0) }],
    },
  ],
};

type Client = PaperClient & PaperRunsClient;

function runsClient(): Client {
  return {
    getStatus: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listRuns: vi.fn().mockResolvedValue(HISTORY),
  } as unknown as Client;
}

function exportClient(exportPaperFills: PaperFillsExportClient["exportPaperFills"]): PaperFillsExportClient {
  return { exportPaperFills };
}

/** jsdom neither makes blob URLs nor follows downloads, so both are recorded here. */
type Saved = { filename: string; text: Promise<string> };

function recordDownloads(): { saved: Saved[]; revoked: string[]; created: () => number } {
  const saved: Saved[] = [];
  const revoked: string[] = [];
  let created = 0;
  vi.spyOn(URL, "createObjectURL").mockImplementation((blob: Blob | MediaSource) => {
    created += 1;
    saved.push({ filename: "", text: (blob as Blob).text() });
    return `blob:paper-fills-${created}`;
  });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation((url: string) => {
    revoked.push(url);
  });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    const last = saved[saved.length - 1];
    if (last !== undefined) {
      last.filename = this.download;
    }
  });
  return { saved, revoked, created: () => created };
}

/** An RFC 4180 reader for the tests: records and their fields. */
function parseCsv(text: string): string[][] {
  const records: string[][] = [];
  let field = "";
  let fields: string[] = [];
  let quoted = false;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') {
        field += '"';
        i += 1;
      } else if (ch === '"') {
        quoted = false;
      } else {
        field += ch;
      }
    } else if (ch === '"' && field === "") {
      quoted = true;
    } else if (ch === ",") {
      fields.push(field);
      field = "";
    } else if (ch === "\r" && text[i + 1] === "\n") {
      fields.push(field);
      records.push(fields);
      fields = [];
      field = "";
      i += 1;
    } else {
      field += ch;
    }
  }
  expect(field).toBe("");
  expect(fields).toEqual([]);
  return records;
}

async function openPanel(fillsExport: PaperFillsExportClient): Promise<HTMLElement> {
  render(<LastRunsPanel client={runsClient()} fillsExport={fillsExport} />);
  await waitFor(() => expect(screen.getByTestId("paper-last-runs-table")).toBeDefined());
  return screen.getByTestId("paper-fills-export");
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("the documented schema", () => {
  it("writes exactly the columns docs/export-schema.md documents, in its order, with its number types", () => {
    const documented = documentedColumns();
    expect(documented.map(([number]) => number)).toEqual(documented.map((_entry, index) => index + 1));
    expect(documented.map(([, column]) => column)).toEqual([...PAPER_FILLS_CSV_COLUMNS]);
    expect(new Set(documented.filter(([, , type]) => type === "number").map(([, column]) => column))).toEqual(
      PAPER_FILLS_CSV_NUMBER_COLUMNS,
    );
    const [header] = parseCsv(toPaperFillsCsv(exported([])));
    expect(header).toEqual(documented.map(([, column]) => column));
  });
});

describe("the CSV file", () => {
  it("is RFC 4180 with CRLF after every record and every cell as sent, but for the guard", () => {
    const csv = toPaperFillsCsv(exported());

    expect(csv.endsWith("\r\n")).toBe(true);
    expect(csv.replace(/"[^"]*(?:""[^"]*)*"/g, "").split("\n").every((line, i, all) => i === all.length - 1 || line.endsWith("\r"))).toBe(true);
    const [header, seed, buy, hostile] = parseCsv(csv);
    expect(header).toEqual([...PAPER_FILLS_CSV_COLUMNS]);
    expect(seed).toEqual(SEED);
    // Numbers keep every digit the engine sent: trailing zeros, no rounding.
    expect(buy).toEqual(BUY);
    expect(buy[PAPER_FILLS_CSV_COLUMNS.indexOf("qty")]).toBe("0.10000000");
    // A comma, quote, CR or LF is quoted and the field comes back whole.
    expect(csv).toContain('"a,b\r\nc\td"');
    expect(hostile[PAPER_FILLS_CSV_COLUMNS.indexOf("note")]).toBe("a,b\r\nc\td");
    expect(csv).toContain(`"'=HYPERLINK(""http://x"",""y"")"`);
  });

  it("guards every text cell that starts with a formula character and leaves number cells exact", () => {
    const [, , , hostile] = parseCsv(toPaperFillsCsv(exported()));
    const cell = (column: (typeof PAPER_FILLS_CSV_COLUMNS)[number]) => hostile[PAPER_FILLS_CSV_COLUMNS.indexOf(column)];

    expect(cell("fill_id")).toBe(`'=HYPERLINK("http://x","y")`);
    expect(cell("order_coid")).toBe("'-2+3");
    expect(cell("pack_id")).toBe("'+cmd");
    expect(cell("fee_asset")).toBe("'@SUM(A1)");
    // The guard is the rehearsal export's own.
    expect(cell("fill_id")).toBe(guardFormula(HOSTILE[PAPER_FILLS_CSV_COLUMNS.indexOf("fill_id")]));
    expect([cell("qty"), cell("price"), cell("fee"), cell("ts_ms")]).toEqual(["0.00000001", "3059.98", "0", "1772409600124"]);
    for (const record of parseCsv(toPaperFillsCsv(exported()))) {
      for (const value of record) {
        expect(/^[=+\-@\t\r]/.test(value)).toBe(false);
      }
    }
  });

  it("guards a number cell that isn't a plain number, so even a negative never reaches a spreadsheet raw", () => {
    const odd = row({ row_type: "starting_cash", venue: "coinbase", mode: "paper", amount: "-5", fee: "+1", qty: "@1" });
    const [, record] = parseCsv(toPaperFillsCsv(exported([odd])));

    expect(record[PAPER_FILLS_CSV_COLUMNS.indexOf("amount")]).toBe("'-5");
    expect(record[PAPER_FILLS_CSV_COLUMNS.indexOf("fee")]).toBe("'+1");
    expect(record[PAPER_FILLS_CSV_COLUMNS.indexOf("qty")]).toBe("'@1");
  });

  it("names the file krellbot-paper-fills-<UTC yyyymmddHHMMSS>.csv", () => {
    expect(paperFillsFilename(NOW)).toBe(FILENAME);
    expect(paperFillsFilename()).toBe(FILENAME);
  });
});

describe("the export button on Paper runs", () => {
  it("is offered only with an export client, in plain words", async () => {
    const block = await openPanel(exportClient(vi.fn().mockResolvedValue(exported())));

    expect(within(block).getByRole("button", { name: BUTTON })).toBeDefined();
    expect(within(block).getByRole("status").textContent).toBe(
      "Every paper fill as a CSV, with each paper wallet's starting cash. Simulated fills, not live trades.",
    );
    // The table and its own controls are untouched: the export sits outside them.
    expect(within(screen.getByTestId("paper-last-runs-table")).queryByRole("button", { name: BUTTON })).toBeNull();
    cleanup();

    render(<LastRunsPanel client={runsClient()} />);
    await waitFor(() => expect(screen.getByTestId("paper-last-runs-table")).toBeDefined());
    expect(screen.queryByRole("button", { name: BUTTON })).toBeNull();
    expect(screen.queryByTestId("paper-fills-export")).toBeNull();
  });

  it("saves the whole file under its dated name and says how many fills it holds", async () => {
    const downloads = recordDownloads();
    const exportPaperFills = vi.fn().mockResolvedValue(exported());
    const block = await openPanel(exportClient(exportPaperFills));

    fireEvent.click(within(block).getByRole("button", { name: BUTTON }));

    await waitFor(() => expect(downloads.saved).toHaveLength(1));
    expect(exportPaperFills).toHaveBeenCalledTimes(1);
    expect(downloads.saved[0].filename).toBe(FILENAME);
    expect(await downloads.saved[0].text).toBe(toPaperFillsCsv(exported()));
    expect(downloads.revoked).toEqual(["blob:paper-fills-1"]);
    expect(document.querySelectorAll("a[download]")).toHaveLength(0);
    await waitFor(() =>
      expect(within(block).getByRole("status").textContent).toBe(`Saved 2 paper fills to ${FILENAME}.`),
    );
    expect(within(block).queryByRole("alert")).toBeNull();
  });

  it("says plainly when there are no fills yet, and when records couldn't be read", async () => {
    recordDownloads();
    const exportPaperFills = vi
      .fn()
      .mockResolvedValueOnce(exported([SEED]))
      .mockResolvedValueOnce(exported([SEED, BUY], 2))
      .mockResolvedValueOnce(exported([SEED, BUY], 1));
    const block = await openPanel(exportClient(exportPaperFills));
    const button = within(block).getByRole("button", { name: BUTTON });
    const status = within(block).getByRole("status");

    fireEvent.click(button);
    await waitFor(() =>
      expect(status.textContent).toBe(`No paper fills yet. Saved ${FILENAME} with the starting cash row only.`),
    );
    fireEvent.click(button);
    await waitFor(() =>
      expect(status.textContent).toBe(
        `Saved 1 paper fill to ${FILENAME}. 2 fill records couldn't be read and aren't in the file.`,
      ),
    );
    fireEvent.click(button);
    await waitFor(() =>
      expect(status.textContent).toBe(
        `Saved 1 paper fill to ${FILENAME}. 1 fill record couldn't be read and isn't in the file.`,
      ),
    );
  });

  it("runs one export at a time and says it is preparing the file", async () => {
    const downloads = recordDownloads();
    let answer: (value: PaperFillsExport) => void = () => {};
    const exportPaperFills = vi.fn(() => new Promise<PaperFillsExport>((done) => (answer = done)));
    const block = await openPanel(exportClient(exportPaperFills));
    const button = within(block).getByRole<HTMLButtonElement>("button", { name: BUTTON });

    fireEvent.click(button);
    fireEvent.click(button);

    await waitFor(() => expect(button.disabled).toBe(true));
    expect(within(block).getByRole("status").textContent).toBe("Preparing the paper fills file…");
    expect(exportPaperFills).toHaveBeenCalledTimes(1);
    await act(async () => answer(exported()));
    await waitFor(() => expect(button.disabled).toBe(false));
    expect(downloads.saved).toHaveLength(1);
  });

  it.each([
    [
      "secret_detected",
      "Export refused: a paper fill holds what looks like a private key or license token. No file was saved.",
    ],
    ["http_403", "Export refused: this page's session has ended. Reload the page, then export again. No file was saved."],
    ["network", "Couldn't reach Krellbot. No file was saved."],
    ["unexpected_format", "The export didn't match the documented file format, so no file was saved."],
    ["export_failed", "Krellbot couldn't build the file. No file was saved."],
  ])("a %s refusal saves nothing and says why in plain words, the code only under a closed Details", async (code, words) => {
    const downloads = recordDownloads();
    const block = await openPanel(exportClient(vi.fn().mockRejectedValue(new PaperFillsExportError(code, "refused"))));

    fireEvent.click(within(block).getByRole("button", { name: BUTTON }));

    const alert = await within(block).findByRole("alert");
    expect(alert.textContent).toBe(words);
    expect(downloads.created()).toBe(0);
    const details = within(block).getByTestId<HTMLDetailsElement>("paper-fills-export-details");
    expect(details.open).toBe(false);
    expect(details.querySelector("code")?.textContent).toBe(code);
    expect(details.closest("p")).toBeNull();
    // Outside the closed Details, no raw code: plain words only.
    const visible = Array.from(block.children)
      .filter((child) => child.tagName !== "DETAILS")
      .map((child) => child.textContent ?? "")
      .join(" ");
    expect(visible).not.toMatch(/[a-z]_[a-z]/);
    expect(within(block).getByRole("status").textContent).not.toMatch(/^Saved/);
  });

  it("a browser that won't take the file saves nothing and leaves no download link behind", async () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:paper-fills-refused");
    const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {
      throw new Error("download blocked");
    });
    const block = await openPanel(exportClient(vi.fn().mockResolvedValue(exported())));

    fireEvent.click(within(block).getByRole("button", { name: BUTTON }));

    const alert = await within(block).findByRole("alert");
    expect(alert.textContent).toBe("Your browser didn't take the file. No file was saved.");
    expect(revoke).toHaveBeenCalledWith("blob:paper-fills-refused");
    expect(document.querySelectorAll("a[download]")).toHaveLength(0);
  });
});

describe("the HTTP client", () => {
  const wire = {
    schema_version: "1",
    export_schema: "1",
    mode: "paper",
    presentation: "simulated",
    disclaimer: "Paper fills from simulated trading, not live fills or market performance",
    columns: [...PAPER_FILLS_CSV_COLUMNS],
    rows: [SEED, BUY],
    fills: 1,
    skipped_fills: 3,
  };

  it("is its own client: the Paper runs client keeps only its reads", () => {
    expect(Object.keys(createPaperFillsExportHttpClient())).toEqual(["exportPaperFills"]);
    expect("exportPaperFills" in createLastRunsHttpClient()).toBe(false);
  });

  it("posts to the export route with the home export's CSRF header and adapts the rows", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(wire), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const result = await createPaperFillsExportHttpClient().exportPaperFills();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/paper/fills/export");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("include");
    expect(Object.keys(init.headers as Record<string, string>)).toContain("X-Krellbot-CSRF");
    expect(init.body).toBe("{}");
    expect(result).toEqual({ columns: [...PAPER_FILLS_CSV_COLUMNS], rows: [SEED, BUY], fills: 1, skippedFills: 3 });
    vi.unstubAllGlobals();
  });

  it("turns a refusal into its code, never its text", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(new Response(JSON.stringify({ ok: false, code: "secret_detected" }), { status: 400 }))
        .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "csrf required" }), { status: 403 }))
        .mockRejectedValueOnce(new TypeError("Failed to fetch")),
    );
    const client = createPaperFillsExportHttpClient();

    await expect(client.exportPaperFills()).rejects.toMatchObject({ code: "secret_detected" });
    await expect(client.exportPaperFills()).rejects.toMatchObject({ code: "http_403" });
    await expect(client.exportPaperFills()).rejects.toMatchObject({ code: "network" });
    vi.unstubAllGlobals();
  });

  it.each([
    ["other columns", { ...wire, columns: [...PAPER_FILLS_CSV_COLUMNS].reverse() }],
    ["a missing column", { ...wire, columns: PAPER_FILLS_CSV_COLUMNS.slice(1) }],
    ["a short row", { ...wire, rows: [SEED.slice(1)] }],
    ["a number cell", { ...wire, rows: [SEED.map((cell, i) => (i === 20 ? 1000 : cell))] }],
    ["not paper", { ...wire, mode: "live" }],
    ["no body", null],
  ])("refuses a body with %s, never writing it", (_case, body) => {
    expect(() => adaptPaperFillsExport(body)).toThrow(PaperFillsExportError);
    try {
      adaptPaperFillsExport(body);
    } catch (reason) {
      expect((reason as PaperFillsExportError).code).toBe("unexpected_format");
    }
  });
});

describe("on the Workstation", () => {
  /** A Run screen with nothing armed: Paper runs reads one run and the export goes over HTTP. */
  function stubEngine(): { posts: string[] } {
    const posts: string[] = [];
    const wire = {
      schema_version: "1",
      export_schema: "1",
      mode: "paper",
      presentation: "simulated",
      columns: [...PAPER_FILLS_CSV_COLUMNS],
      rows: [SEED, BUY],
      fills: 1,
      skipped_fills: 0,
    };
    const bodies: Record<string, unknown> = {
      "/api/v1/paper/history": HISTORY,
      "/api/v1/paper/left-in-place": { schema_version: "1", runs: [] },
      "/api/v1/portfolio/history": { schema_version: "1", equity: [], deployments: [] },
      "/api/v1/operations/unresolved-orders": { schema_version: "1", orders: [] },
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input instanceof Request ? input.url : input).split("?")[0];
        if (path === "/api/v1/paper/fills/export" && init?.method === "POST") {
          posts.push(path);
          return new Response(JSON.stringify(wire), { status: 200 });
        }
        if (path in bodies) {
          return new Response(JSON.stringify(bodies[path]), { status: 200 });
        }
        throw new TypeError("Failed to fetch");
      }),
    );
    return { posts };
  }

  it("Paper runs offers the export and saves the documented file through the engine's route", async () => {
    chooseAdvancedRunMode();
    const { posts } = stubEngine();
    const downloads = recordDownloads();
    const paper = {
      ...runsClient(),
      getStatus: vi.fn(async () => ({ schema_version: "1", armed: false, armed_count: 0 })),
    } as unknown as PaperClient;
    render(<WorkstationShell paperClient={paper} />);
    await act(async () => {
      await Promise.resolve();
    });
    clickShellNav("Run");

    const panel = await screen.findByTestId("paper-last-runs-panel");
    const button = await within(panel).findByRole("button", { name: BUTTON });
    fireEvent.click(button);

    await waitFor(() => expect(downloads.saved).toHaveLength(1));
    expect(posts).toEqual(["/api/v1/paper/fills/export"]);
    expect(downloads.saved[0].filename).toBe(FILENAME);
    expect(await downloads.saved[0].text).toBe(toPaperFillsCsv(exported([SEED, BUY])));
  });
});

import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { WindowExportRefused, createHttpClient } from "./client";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

// A synthetic backtest fixture, never market performance.
const receipt = {
  engine_version: "0.9.7", venue: "kraken", pair: "SUIUSD", tf: "1h",
  pack_sha256: "a".repeat(64), data_manifest_sha256: "b".repeat(64),
  from: "1970-01-01", to: "1970-01-01", fee_bps: 12, slippage_bps: 5, slippage_mult: 1,
  metrics: { trade_count: 0 }, equity_curve: [0, 0, 0, 0],
};
const PART_DAY = [3600000, 7200000, 10800000, 14400000];

function stored(stamps: number[] = PART_DAY, legacy: Record<string, unknown> = receipt): StoredResult {
  return { legacy_receipt: legacy, trace: stamps.map((bar_ts) => ({ bar_ts, input: { close: 10 }, conditions: [] })) };
}

/** The server's bytes for a document: sorted keys, compact, and Python's spelling of the float multiplier. */
function serverBytes(document: Record<string, unknown>): string {
  const sorted = (value: unknown): unknown =>
    value !== null && typeof value === "object" && !Array.isArray(value)
      ? Object.fromEntries(Object.keys(value).sort().map((key) => [key, sorted((value as Record<string, unknown>)[key])]))
      : value;
  return JSON.stringify(sorted(document)).replace('"slippage_mult":1,', '"slippage_mult":1.0,');
}

const WINDOW = { ...receipt, export_schema: "krellbot.research-window.v1", from_ms: 3600000, to_ms: 14400000 };

function readBlob(blob: Blob): Promise<string> {
  if (typeof blob.text === "function") return blob.text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = reject;
    reader.readAsText(blob);
  });
}

function browserDownloads() {
  // jsdom cannot create blob URLs or perform browser downloads.
  const create = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:exact-window");
  const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  return { create, revoke, click };
}

async function openStored(result: StoredResult, client: Partial<ResearchClient> = {}) {
  const full: ResearchClient = {
    submitRun: vi.fn(), getJob: vi.fn(), cancelJob: vi.fn(),
    getResult: vi.fn(async () => result),
    getResultDownload: vi.fn(async () => new Response(serverBytes(receipt))),
    getWindowDownload: vi.fn(async () => new Response(serverBytes(WINDOW))),
    ...client,
  };
  render(<ResearchView client={full} openedJob={{ id: "stored" }} />);
  await screen.findByTestId("research-export");
  return full;
}

const button = () => screen.getByTestId<HTMLButtonElement>("research-export-window");
const status = () => screen.getByTestId("research-export-window-status").textContent;
const alertText = () => screen.queryByTestId("research-export-window-error")?.textContent ?? null;

describe("Research exact window export", () => {
  it("hands over the server's own file only after it matches the screen, then reports it complete", async () => {
    const request = deferred<Response>();
    const download = vi.fn<NonNullable<ResearchClient["getWindowDownload"]>>(() => request.promise);
    await openStored(stored(), { getWindowDownload: download });
    const { create, click } = browserDownloads();

    fireEvent.click(button());
    expect(button().getAttribute("aria-busy")).toBe("true");
    expect(button().textContent).toBe("Exporting window\u2026");
    expect(button().disabled).toBe(true);
    expect(status()).toBe("Exporting window\u2026");
    fireEvent.click(button());
    expect(download).toHaveBeenCalledTimes(1);
    expect(download).toHaveBeenCalledWith("stored");

    const wire = serverBytes(WINDOW);
    await act(async () => { request.resolve(new Response(wire)); });

    await waitFor(() => expect(status()).toBe("Export complete"));
    expect(click).toHaveBeenCalledTimes(1);
    const anchor = click.mock.instances[0] as unknown as HTMLAnchorElement;
    expect(anchor.download).toBe("research-window-stored.json");
    expect(anchor.href).toBe("blob:exact-window");
    expect(await readBlob(create.mock.calls[0][0] as Blob)).toBe(wire);
    expect(button().getAttribute("aria-busy")).toBe("false");
    expect(button().textContent).toBe("Export exact window");
    expect(alertText()).toBeNull();
  });

  it("names the exact window it exports and leaves the canonical receipt and raw disclosure as they are", async () => {
    const result = stored();
    const client = await openStored(result);

    const range = screen.getByTestId("research-export-window-range");
    expect(range.textContent).toBe(
      `Exact window: first bar opens ${plainTime(3600000).text}, last bar opens ${plainTime(14400000).text}.`,
    );
    expect([...range.querySelectorAll("time")].map((time) => [time.dateTime, time.title])).toEqual([
      ["1970-01-01T01:00:00.000Z", "1970-01-01T01:00:00.000Z"],
      ["1970-01-01T04:00:00.000Z", "1970-01-01T04:00:00.000Z"],
    ]);
    expect(button().getAttribute("aria-describedby")).toBe(range.id);
    expect(button().disabled).toBe(false);
    expect(screen.getByTestId("research-export").textContent).toBe(JSON.stringify(result));
    browserDownloads();
    fireEvent.click(screen.getByRole("button", { name: "Export result" }));
    await waitFor(() => expect(client.getResultDownload).toHaveBeenCalledTimes(1));
    expect(vi.mocked(client.getResultDownload).mock.calls[0]).toEqual(["stored"]);
    expect(client.getWindowDownload).not.toHaveBeenCalled();
  });

  it("says why the server refused and what to do next, and offers no file", async () => {
    const words =
      "This run scored bars of a holdout, so its exact window is not exported. " +
      "Export result still downloads the saved receipt.";
    await openStored(stored(), {
      getWindowDownload: vi.fn(async () => { throw new WindowExportRefused("export_window_holdout", words); }),
    });
    const { create, click } = browserDownloads();

    fireEvent.click(button());

    await waitFor(() => expect(alertText()).toBe(words));
    expect(screen.getByTestId("research-export-window-error").getAttribute("role")).toBe("alert");
    expect(status()).toBe("Export failed");
    expect(create).not.toHaveBeenCalled();
    expect(click).not.toHaveBeenCalled();
  });

  it.each([
    ["another end", { ...WINDOW, to_ms: 18000000 }],
    ["another fee", { ...WINDOW, fee_bps: 13 }],
    ["no schema", { ...receipt, from_ms: 3600000, to_ms: 14400000 }],
  ])("does not hand over a file with %s than the screen", async (_name, served) => {
    await openStored(stored(), { getWindowDownload: vi.fn(async () => new Response(serverBytes(served))) });
    const { create, click } = browserDownloads();

    fireEvent.click(button());

    await waitFor(() => expect(status()).toBe("Export failed"));
    expect(alertText()).toBe(
      "The exported window does not match the result on screen, so no file was saved. " +
        "Reload the page and open this result again.",
    );
    expect(create).not.toHaveBeenCalled();
    expect(click).not.toHaveBeenCalled();
  });

  it("says a failed request failed, with a next step, and clears it on retry", async () => {
    const retry = deferred<Response>();
    const download = vi.fn<NonNullable<ResearchClient["getWindowDownload"]>>()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockImplementationOnce(() => retry.promise);
    await openStored(stored(), { getWindowDownload: download });
    browserDownloads();

    fireEvent.click(button());
    await waitFor(() => expect(status()).toBe("Export failed"));
    expect(alertText()).toBe(
      "Export failed (Failed to fetch). Try Export exact window again. " +
        "If it fails again, reload the page and open this result again.",
    );
    fireEvent.click(button());
    expect(alertText()).toBeNull();
    expect(status()).toBe("Exporting window\u2026");
    await act(async () => { retry.resolve(new Response(serverBytes(WINDOW))); });
    await waitFor(() => expect(status()).toBe("Export complete"));
  });

  it.each([
    ["no bars", []],
    ["bars out of order", [7200000, 3600000]],
    ["a bar before 1970", [-3600000, 3600000]],
    ["a bar on another day than the receipt", [3600000, 86400000]],
    ["a bar time that is not whole milliseconds", [3600000.5, 14400000]],
  ])("offers no exact window for a result with %s", async (_name, stamps) => {
    const client = await openStored(stored(stamps));

    expect(screen.getByTestId("research-export-window-range").textContent).toBe(
      "Exact window unavailable for this result.",
    );
    expect(button().disabled).toBe(true);
    fireEvent.click(button());
    expect(client.getWindowDownload).not.toHaveBeenCalled();
  });

  it("offers no exact window for a receipt that already states a time", async () => {
    await openStored(stored(PART_DAY, { ...receipt, from_ms: 0 }));

    expect(button().disabled).toBe(true);
  });

  it("keeps epoch zero as a legitimate first bar", async () => {
    await openStored(stored([0, 3600000]));

    expect(screen.getByTestId("research-export-window-range").textContent).toBe(
      `Exact window: first bar opens 1970-01-01T00:00:00.000Z, last bar opens ${plainTime(3600000).text}.`,
    );
    expect(button().disabled).toBe(false);
  });

  it("shows the seconds of a bar that does not open on a whole minute", async () => {
    await openStored(stored([3600000, 3630000]));

    const last = screen.getByTestId("research-export-window-range").querySelectorAll("time")[1];
    expect(last.textContent).toBe(plainTime(3630000, { seconds: true }).text);
    expect(last.dateTime).toBe("1970-01-01T01:00:30.000Z");
  });

  it("shows no exact window control for a client that cannot export one", async () => {
    await openStored(stored(), { getWindowDownload: undefined });

    expect(screen.queryByTestId("research-export-window")).toBeNull();
    expect(screen.queryByTestId("research-export-window-range")).toBeNull();
    expect(screen.getByRole("button", { name: "Export result" })).toBeTruthy();
  });
});

describe("Research export outcomes belong to the result they exported", () => {
  async function runOnce(client: ResearchClient) {
    for (const [label, value] of [
      [/dataset path/i, "LOCAL-EXPORT-FIXTURE.csv"],
      [/fee basis points/i, "12"],
      [/^from$/i, "3600000"],
      [/^to$/i, "14400000"],
    ] as const) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    }
    fireEvent.click(screen.getByRole("button", { name: "Run" }));
  }

  function runClient(overrides: Partial<ResearchClient>): ResearchClient {
    return {
      submitRun: vi.fn().mockResolvedValue({ id: "export-job", state: "running" }),
      getJob: vi.fn().mockResolvedValue({ id: "export-job", state: "succeeded" }),
      // Each read answers a new result object, as a new run does.
      getResult: vi.fn(async () => stored()),
      cancelJob: vi.fn().mockResolvedValue(undefined),
      getResultDownload: vi.fn(async () => new Response(serverBytes(receipt))),
      ...overrides,
    };
  }

  const resultStatus = () => screen.getByTestId("research-export-result-busy-status").textContent;

  async function nextResult(client: ResearchClient, reads: number) {
    await runOnce(client);
    await waitFor(() => expect(client.getResult).toHaveBeenCalledTimes(reads));
    // Named "Exporting result…" while an earlier export is still busy.
    await screen.findByTestId("research-export-result");
  }

  it("does not report a new result as exported after an Export result completed", async () => {
    const client = runClient({});
    render(<ResearchView client={client} />);
    await nextResult(client, 1);
    browserDownloads();
    fireEvent.click(screen.getByRole("button", { name: "Export result" }));
    await waitFor(() => expect(resultStatus()).toBe("Export complete"));

    await nextResult(client, 2);

    expect(resultStatus()).toBe("");
  });

  it("never reports a failed Export result as complete, and names a next step", async () => {
    const client = runClient({ getResultDownload: vi.fn(async () => { throw new Error("download failed: 500"); }) });
    render(<ResearchView client={client} />);
    await nextResult(client, 1);

    fireEvent.click(screen.getByRole("button", { name: "Export result" }));
    await waitFor(() => expect(resultStatus()).toBe("Export failed"));
    expect(screen.getByTestId("research-export-error").textContent).toBe("download failed: 500");
    expect(screen.getByTestId("research-export-next-step").textContent).toBe(
      "Try Export result again. If it fails again, reload the page and open this result again.",
    );

    await nextResult(client, 2);

    expect(resultStatus()).toBe("");
    expect(screen.queryByTestId("research-export-next-step")).toBeNull();
  });

  it("says nothing about an Export result that settles after another result shows", async () => {
    const request = deferred<Response>();
    const client = runClient({ getResultDownload: vi.fn(() => request.promise) });
    render(<ResearchView client={client} />);
    await nextResult(client, 1);
    browserDownloads();
    fireEvent.click(screen.getByRole("button", { name: "Export result" }));

    await nextResult(client, 2);
    await act(async () => { request.resolve(new Response(serverBytes(receipt))); });

    expect(resultStatus()).toBe("");
  });

  it.each([
    ["completes", (request: ReturnType<typeof deferred<Response>>) => request.resolve(new Response(serverBytes(WINDOW)))],
    ["fails", (request: ReturnType<typeof deferred<Response>>) => request.reject(new TypeError("Failed to fetch"))],
  ])("says nothing about an exact window export that %s after another result shows", async (_name, settle) => {
    const request = deferred<Response>();
    const client = runClient({ getWindowDownload: vi.fn(() => request.promise) });
    render(<ResearchView client={client} />);
    await nextResult(client, 1);
    browserDownloads();
    fireEvent.click(button());

    await nextResult(client, 2);
    await act(async () => { settle(request); });

    await waitFor(() => expect(button().getAttribute("aria-busy")).toBe("false"));
    expect(status()).toBe("");
    expect(alertText()).toBeNull();
  });

  it("does not report a new result's exact window as exported", async () => {
    const client = runClient({ getWindowDownload: vi.fn(async () => new Response(serverBytes(WINDOW))) });
    render(<ResearchView client={client} />);
    await nextResult(client, 1);
    browserDownloads();
    fireEvent.click(button());
    await waitFor(() => expect(status()).toBe("Export complete"));

    await nextResult(client, 2);

    expect(status()).toBe("");
  });
});

describe("createHttpClient getWindowDownload", () => {
  it("reads the window route with the session, and leaves the canonical download's request as it was", async () => {
    const fetchMock = vi.fn(async () => new Response("{}"));
    vi.stubGlobal("fetch", fetchMock);
    const client = createHttpClient();

    await client.getWindowDownload?.("job/abc");
    await client.getResultDownload("job/abc");

    const [windowUrl, windowInit] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(windowUrl).toBe("/api/v1/jobs/job%2Fabc/result/window/download");
    expect(windowInit.method).toBe("GET");
    expect(windowInit.credentials).toBe("include");
    expect(Object.keys(windowInit.headers as Record<string, string>)).toEqual(["X-Krellbot-CSRF"]);
    const [canonicalUrl, canonicalInit] = fetchMock.mock.calls[1] as unknown as [string, RequestInit];
    expect(canonicalUrl).toBe("/api/v1/jobs/job%2Fabc/result/download");
    expect(Object.keys(canonicalInit.headers as Record<string, string>)).toEqual(["X-Krellbot-CSRF"]);
  });

  it.each(["export_window_unavailable", "export_window_holdout", "holdout_locks_unreadable"])(
    "throws the server's refusal %s in its own words",
    async (code) => {
      const words = `The fixed words for ${code}, with a next step.`;
      vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ code, message: words }), { status: 409 })));

      const refusal = await createHttpClient().getWindowDownload?.("job-abc").catch((err: unknown) => err);

      expect(refusal).toBeInstanceOf(WindowExportRefused);
      expect((refusal as WindowExportRefused).code).toBe(code);
      expect((refusal as WindowExportRefused).message).toBe(words);
    },
  );

  it.each([
    [403, JSON.stringify({ detail: "session required" })],
    [500, "Internal Server Error"],
    [409, JSON.stringify({ code: "export_window_unavailable" })],
    [404, JSON.stringify({ code: "not_found", message: "job not found" })],
    [400, JSON.stringify({ code: "invalid_request", message: "This download takes no query parameters." })],
  ])("throws a plain failure for a %s answer that is not a refusal of the window", async (statusCode, body) => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(body, { status: statusCode })));

    const failure = await createHttpClient().getWindowDownload?.("job-abc").catch((err: unknown) => err);

    expect(failure).not.toBeInstanceOf(WindowExportRefused);
    expect((failure as Error).message).toBe(`download failed: ${statusCode}`);
  });
});

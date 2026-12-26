// The viewer's zone is pinned away from UTC, so the window's UTC times never depend on the host.
process.env.TZ = "America/New_York";

import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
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
const receipt = { venue: "kraken", pair: "SUIUSD", tf: "1h", from: "1970-01-01", to: "1970-01-01", fee_bps: 12 };
const PART_DAY = [3600000, 7200000, 10800000, 14400000];
// The server's bytes for the part-day window: the receipt's keys and the three it adds, sorted.
const WIRE =
  '{"export_schema":"krellbot.research-window.v1","fee_bps":12,"from":"1970-01-01","from_ms":3600000,' +
  '"pair":"SUIUSD","tf":"1h","to":"1970-01-01","to_ms":14400000,"venue":"kraken"}';

function stored(stamps: number[] = PART_DAY): StoredResult {
  return { legacy_receipt: receipt, trace: stamps.map((bar_ts) => ({ bar_ts, input: { close: 10 }, conditions: [] })) };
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
    getResultDownload: vi.fn(async () => new Response("{}")),
    getWindowDownload: vi.fn(async () => new Response(WIRE)),
    ...client,
  };
  render(<ResearchView client={full} openedJob={{ id: "stored" }} />);
  await screen.findByTestId("research-export");
  return full;
}

const button = () => screen.getByTestId<HTMLButtonElement>("research-export-window");
const range = () => screen.getByTestId("research-export-window-range").textContent;
const status = () => screen.getByTestId("research-export-window-status").textContent;
const alertText = () => screen.queryByTestId("research-export-window-error")?.textContent ?? null;

describe("Research exact window export", () => {
  it("hands over the server's own file once it arrives, then reports it complete", async () => {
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
    expect(click).not.toHaveBeenCalled();

    await act(async () => { request.resolve(new Response(WIRE)); });

    await waitFor(() => expect(status()).toBe("Export complete"));
    expect(click).toHaveBeenCalledTimes(1);
    const anchor = click.mock.instances[0] as unknown as HTMLAnchorElement;
    expect(anchor.download).toBe("research-window-stored.json");
    expect(anchor.href).toBe("blob:exact-window");
    expect(await (create.mock.calls[0][0] as Blob).text()).toBe(WIRE);
    expect(button().getAttribute("aria-busy")).toBe("false");
    expect(button().textContent).toBe("Export exact window");
    expect(alertText()).toBeNull();
  });

  it("names the exact window in UTC and leaves Export result on the canonical receipt", async () => {
    const client = await openStored(stored());

    expect(range()).toBe("Exact window (UTC): first bar opens 1970-01-01 01:00, last bar opens 1970-01-01 04:00.");
    const note = screen.getByTestId("research-export-window-range");
    expect([...note.querySelectorAll("time")].map((time) => time.dateTime)).toEqual([
      "1970-01-01T01:00:00.000Z",
      "1970-01-01T04:00:00.000Z",
    ]);
    expect(button().getAttribute("aria-describedby")).toBe(note.id);
    browserDownloads();
    fireEvent.click(screen.getByRole("button", { name: "Export result" }));
    await waitFor(() => expect(client.getResultDownload).toHaveBeenCalledTimes(1));
    expect(vi.mocked(client.getResultDownload).mock.calls[0]).toEqual(["stored"]);
    expect(client.getWindowDownload).not.toHaveBeenCalled();
  });

  it.each([
    // In New York both bars open at 1:00 AM, either side of the autumn clock change.
    ["across a clock change", [Date.UTC(2026, 10, 1, 5), Date.UTC(2026, 10, 1, 6)], "2026-11-01 05:00", "2026-11-01 06:00"],
    ["from epoch zero", [0, 3600000], "1970-01-01 00:00", "1970-01-01 01:00"],
    ["from before 1970", [-3600000, 3600000], "1969-12-31 23:00", "1970-01-01 01:00"],
    ["off a whole minute", [3600000, 3630000], "1970-01-01 01:00", "1970-01-01 01:00:30"],
  ])("names a window %s by its UTC times", async (_name, stamps, first, last) => {
    await openStored(stored(stamps));

    expect(range()).toBe(`Exact window (UTC): first bar opens ${first}, last bar opens ${last}.`);
    expect(button().disabled).toBe(false);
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
    await act(async () => { retry.resolve(new Response(WIRE)); });
    await waitFor(() => expect(status()).toBe("Export complete"));
  });

  it.each([
    ["no bars", []],
    ["bars out of order", [7200000, 3600000]],
    ["a bar time that is not whole milliseconds", [3600000.5, 14400000]],
    ["a bar time no date can hold", [3600000, 9e15]],
  ])("offers no exact window for a result with %s, and says why and what to do", async (_name, stamps) => {
    const client = await openStored(stored(stamps));

    expect(range()).toBe(
      "This result keeps no readable bar times, so its exact window is unknown. Run the backtest again to export it.",
    );
    expect(button().disabled).toBe(true);
    fireEvent.click(button());
    expect(client.getWindowDownload).not.toHaveBeenCalled();
  });

  it("shows no exact window control for a client that cannot export one", async () => {
    await openStored(stored(), { getWindowDownload: undefined });

    expect(screen.queryByTestId("research-export-window")).toBeNull();
    expect(screen.queryByTestId("research-export-window-range")).toBeNull();
    expect(screen.getByRole("button", { name: "Export result" })).toBeTruthy();
  });
});

describe("Research export outcomes belong to the result they exported", () => {
  function runClient(overrides: Partial<ResearchClient>): ResearchClient {
    return {
      submitRun: vi.fn().mockResolvedValue({ id: "export-job", state: "running" }),
      getJob: vi.fn().mockResolvedValue({ id: "export-job", state: "succeeded" }),
      // Each read answers a new result object, as a new run does.
      getResult: vi.fn(async () => stored()),
      cancelJob: vi.fn().mockResolvedValue(undefined),
      getResultDownload: vi.fn(async () => new Response("{}")),
      getWindowDownload: vi.fn(async () => new Response(WIRE)),
      ...overrides,
    };
  }

  const resultButton = () => screen.getByTestId<HTMLButtonElement>("research-export-result");
  const resultStatus = () => screen.getByTestId("research-export-result-busy-status").textContent;

  async function nextResult(client: ResearchClient, reads: number) {
    for (const [label, value] of [
      [/dataset path/i, "LOCAL-EXPORT-FIXTURE.csv"],
      [/fee basis points/i, "12"],
      [/^from$/i, "3600000"],
      [/^to$/i, "14400000"],
    ] as const) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    }
    fireEvent.click(screen.getByRole("button", { name: "Run" }));
    await waitFor(() => expect(client.getResult).toHaveBeenCalledTimes(reads));
    await screen.findByTestId("research-export-result");
  }

  it.each([
    ["completed", (): Promise<Response> => Promise.resolve(new Response("{}"))],
    ["failed", (): Promise<Response> => Promise.reject(new Error("download failed: 500"))],
  ])("reports an Export result that %s for its result only, a failure with a next step", async (outcome, answer) => {
    const client = runClient({ getResultDownload: vi.fn(answer) });
    render(<ResearchView client={client} />);
    await nextResult(client, 1);
    browserDownloads();

    fireEvent.click(resultButton());
    await waitFor(() => expect(resultStatus()).toBe(outcome === "completed" ? "Export complete" : "Export failed"));
    if (outcome === "failed") {
      expect(screen.getByTestId("research-export-error").textContent).toBe("download failed: 500");
      expect(screen.getByTestId("research-export-next-step").textContent).toBe(
        "Try Export result again. If it fails again, reload the page and open this result again.",
      );
    }

    await nextResult(client, 2);

    expect(resultStatus()).toBe("");
    expect(screen.queryByTestId("research-export-error")).toBeNull();
    expect(screen.queryByTestId("research-export-next-step")).toBeNull();
  });

  it.each([
    ["completes", (request: ReturnType<typeof deferred<Response>>) => request.resolve(new Response("{}"))],
    ["fails", (request: ReturnType<typeof deferred<Response>>) => request.reject(new Error("download failed: 500"))],
  ])("leaves the next result's Export result free and silent while an earlier one %s", async (_name, settle) => {
    const request = deferred<Response>();
    const download = vi.fn<ResearchClient["getResultDownload"]>()
      .mockImplementationOnce(() => request.promise)
      .mockImplementationOnce(() => new Promise<Response>(() => {}));
    const client = runClient({ getResultDownload: download });
    render(<ResearchView client={client} />);
    await nextResult(client, 1);
    browserDownloads();
    fireEvent.click(resultButton());

    await nextResult(client, 2);

    expect(resultButton().disabled).toBe(false);
    expect(resultButton().getAttribute("aria-busy")).toBe("false");
    expect(resultStatus()).toBe("");
    await act(async () => { settle(request); });
    expect(resultStatus()).toBe("");
    expect(screen.queryByTestId("research-export-error")).toBeNull();
    // The next result exports on its own.
    fireEvent.click(resultButton());
    expect(download).toHaveBeenCalledTimes(2);
    expect(resultStatus()).toBe("Exporting result\u2026");
  });

  it.each([
    ["completes", (request: ReturnType<typeof deferred<Response>>) => request.resolve(new Response(WIRE))],
    ["fails", (request: ReturnType<typeof deferred<Response>>) => request.reject(new TypeError("Failed to fetch"))],
  ])("leaves the next result's exact window free and silent while an earlier export %s", async (_name, settle) => {
    const request = deferred<Response>();
    const client = runClient({ getWindowDownload: vi.fn(() => request.promise) });
    render(<ResearchView client={client} />);
    await nextResult(client, 1);
    browserDownloads();
    fireEvent.click(button());

    await nextResult(client, 2);

    expect(button().disabled).toBe(false);
    expect(status()).toBe("");
    await act(async () => { settle(request); });
    expect(status()).toBe("");
    expect(alertText()).toBeNull();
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

  it("throws the route's refusal in its own words", async () => {
    const words = "This result was saved before Krellbot kept the records that confirm an exact window.";
    const body = JSON.stringify({ code: "export_window_unrecorded", message: words });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(body, { status: 409 })));

    const refusal = await createHttpClient().getWindowDownload?.("job-abc").catch((err: unknown) => err);

    expect(refusal).toBeInstanceOf(WindowExportRefused);
    expect((refusal as WindowExportRefused).code).toBe("export_window_unrecorded");
    expect((refusal as WindowExportRefused).message).toBe(words);
  });

  it.each([
    [403, JSON.stringify({ detail: "session required" })],
    [500, "Internal Server Error"],
    [409, JSON.stringify({ code: "export_window_unavailable" })],
  ])("throws a plain failure for a %s answer that is not a refusal", async (statusCode, body) => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(body, { status: statusCode })));

    const failure = await createHttpClient().getWindowDownload?.("job-abc").catch((err: unknown) => err);

    expect(failure).not.toBeInstanceOf(WindowExportRefused);
    expect((failure as Error).message).toBe(`download failed: ${statusCode}`);
  });
});

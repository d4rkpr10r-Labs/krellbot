import { createHttpClient } from "./client";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const receipt = {
  engine_version:"0.9.7", venue:"kraken", pair:"SUIUSD", tf:"1h",
  pack_sha256:"a".repeat(64), data_manifest_sha256:"b".repeat(64),
  from:"1970-01-01", to:"1970-01-01", fee_bps:12, slippage_bps:5, slippage_mult:1,
  metrics:{ trade_count:0 }, equity_curve:[0,0,0,0],
};
function fixture(stamps = [3600000, 7200000, 10800000, 14400000]): StoredResult {
  return {legacy_receipt:receipt, trace:stamps.map(bar_ts => ({bar_ts, input:{close:10}, conditions:[]}))};
}

async function load(stored = fixture(), response = receipt, download?: ResearchClient["getResultDownload"]) {
  const wire = JSON.stringify(response, null, 2);
  const blobs: Blob[] = [];
  const client: ResearchClient = {
    submitRun:vi.fn(), getJob:vi.fn(), cancelJob:vi.fn(),
    getResult:async () => stored,
    getResultDownload:download ?? (async (_, profile) => new Response(profile === "canonical" ? wire : JSON.stringify({
      ...response, export_schema:"krellbot.research-window.v1", from_ms:3600000, to_ms:14400000,
    }), { headers:{"Content-Type":"application/json"} })),
  };
  class LocalUrl extends URL {
    static createObjectURL(blob: Blob) { blobs.push(blob); return "blob:fixture"; }
    static revokeObjectURL() {}
  }
  vi.stubGlobal("URL", LocalUrl);
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  render(<ResearchView client={client} openedJob={{id:"stored"}}/>);
  const disclosure = await screen.findByTestId("research-export");
  fireEvent.click(screen.getByTestId("research-receipt-detail").querySelector("summary")!);
  return {wire, blobs, raw:JSON.parse(disclosure.textContent!), button:screen.getByTestId("research-export-result")};
}

function text(blob: Blob): Promise<string> {
  if (typeof blob.text === "function") return blob.text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = reject;
    reader.readAsText(blob);
  });
}

it("exports the exact scored intraday window, never the next form values, while retaining the original bytes", async () => {
  const stored = fixture();
  const {wire, blobs, raw, button} = await load(stored);
  const exact = {...receipt, export_schema:"krellbot.research-window.v1", from_ms:3600000, to_ms:14400000};
  expect(raw).toEqual({...stored, legacy_receipt:exact});
  fireEvent.change(screen.getByLabelText(/^from$/i), {target:{value:"0"}});
  fireEvent.change(screen.getByLabelText(/^to$/i), {target:{value:"77777777"}});
  fireEvent.click(button);
  await waitFor(() => expect(blobs).toHaveLength(1));
  expect(JSON.parse(await text(blobs[0]))).toEqual(exact);
  expect(JSON.stringify(stored.legacy_receipt)).toBe(JSON.stringify(receipt));
  expect(stored.legacy_receipt).not.toHaveProperty("from_ms");
  fireEvent.click(screen.getByRole("button",{name:"Download canonical receipt"}));
  await waitFor(() => expect(blobs).toHaveLength(2));
  expect(await text(blobs[1])).toBe(wire);
});

it("keeps zero as a legitimate one-bar epoch window", async () => {
  const {raw} = await load(fixture([0]));
  expect(raw.legacy_receipt).toMatchObject({from_ms:0, to_ms:0});
});

it.each([[[]], [[7200000,3600000]], [[-1]], [[86400000]]])(
  "marks unavailable or contradictory bounds unknown instead of inventing dates %#", async (stamps) => {
    const {raw} = await load(fixture(stamps));
    expect(raw.legacy_receipt).not.toHaveProperty("from_ms");
    expect(screen.getByText(/Exact export window unavailable/)).toBeTruthy();
  },
);

it("refuses a windowed export when the downloaded receipt no longer matches the loaded result", async () => {
  const {button,blobs} = await load(fixture(), {...receipt,fee_bps:23});
  fireEvent.click(button);
  await screen.findByTestId("research-export-error");
  expect(blobs).toHaveLength(0);
  expect(screen.getByTestId("research-export-result-busy-status").textContent).toBe("Export failed");
});

it("requests canonical bytes when a window-v1 job has no usable boundaries", async () => {
  const fetchDownload = vi.fn(async (_url: string, init: RequestInit) => {
    const profile = new Headers(init.headers).get("X-Krellbot-Research-Export");
    return profile === "canonical"
      ? new Response(JSON.stringify(receipt, null, 2))
      : new Response("window unavailable", { status: 409 });
  });
  vi.stubGlobal("fetch", fetchDownload);
  const {button, blobs, wire} = await load(fixture([]), receipt, createHttpClient().getResultDownload);
  fireEvent.click(button);
  const result = screen.getByTestId("research-export-result-busy-status");
  await waitFor(() => expect(result.textContent).toBe("Export complete"));
  expect(fetchDownload).toHaveBeenCalledTimes(1);
  expect(blobs).toHaveLength(1);
  expect(await text(blobs[0]!)).toBe(wire);
});

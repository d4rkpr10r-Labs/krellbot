import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SpotStopVariant } from "./SpotStopVariant";
import type { PaperRun } from "./client";

vi.mock("../../session", () => ({ getCsrf: () => "test-token" }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const sha = "f".repeat(64);
const csv = "ts_ms,open,high,low,close,volume\n100000,10,12,8,9,100\n160000,9,10,8,8,100";
const answer = {
  schema_version: "1",
  status: "inspected",
  scenario_sha256: sha,
  index: 1,
  bar_ts_ms: 100000,
  interval_ms: 60000,
  source: "unverified_csv",
  size: "unknown",
  stop: "9",
  take_profit: "11",
  first: "unknown",
  child_ts_ms: 100000,
  csv_sha256: sha,
  inspection_sha256: sha,
};
async function inspect(reply: Response | Promise<Response> = Response.json(answer)) {
  const run = { venue: "kraken", pair: "SUIUSD", pack_id: "test" } as PaperRun;
  const replay = {
    ...run,
    schema_version: "1",
    status: "simulated",
    stop_model: { id: "static_v1" },
    bar_count: 2,
    first_stop: { index: 1, bar_ts: 100000, trigger: "9", price: "8" },
    scenario_sha256: sha,
  };
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json(replay))
    .mockResolvedValueOnce(reply);
  vi.stubGlobal("fetch", fetch);
  render(<SpotStopVariant run={run} />);
  fireEvent.click(screen.getByText("Replay a stop rule"));
  fireEvent.click(screen.getByRole("button", { name: "Run stop replay" }));
  fireEvent.click(await screen.findByText("Inspect a bar"));
  expect((screen.getByLabelText("Stop price") as HTMLInputElement).value).toBe("9");
  fireEvent.change(screen.getByLabelText("Take-profit price"), { target: { value: "11" } });
  fireEvent.change(screen.getByLabelText("Lower-timeframe CSV"), { target: { value: csv } });
  fireEvent.click(screen.getByRole("button", { name: "Check order" }));
  return fetch;
}

it("inspects a hypothetical bracket using the selected replay and preserves ambiguity", async () => {
  const fetch = await inspect();
  expect((await screen.findByText(/Order unknown/)).textContent).toMatch(/same candle/i);
  const [url, req] = fetch.mock.calls[1];
  expect(url).toBe("/api/v1/paper/intrabar-detail");
  expect(req.headers["X-Krellbot-CSRF"]).toBe("test-token");
  expect(JSON.parse(req.body)).toMatchObject({
    scenario_sha256: sha,
    index: 1,
    csv,
    stop: "9",
    take_profit: "11",
  });
  fireEvent.change(screen.getByLabelText("Stop price"), { target: { value: "7" } });
  expect(screen.queryByText(/Order unknown/)).toBeNull();
});

it("refuses a result bound to a different replay", async () => {
  await inspect(Response.json({ ...answer, scenario_sha256: "0".repeat(64) }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/verify/);
  expect(screen.queryByText(/Order unknown/)).toBeNull();
});

it("refuses a result whose echoed levels or outcome label differ from the request", async () => {
  for (const change of [{ stop: "9.0" }, { take_profit: "11.0" }, { first: "maybe" }, { first: "toString" }]) {
    await inspect(Response.json({ ...answer, ...change }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/verify/);
    expect(screen.queryByText(/min candles/)).toBeNull();
    cleanup();
  }
});

it("names the true reason for a refused check instead of asking for a fresh replay", async () => {
  const readOnly = "Tailscale sessions are read-only. Change this in Settings from a local session on this computer.";
  for (const [reply, reason] of [
    [
      Response.json(
        { code: "remote_read_only", ok: false, effect: "refused", message: readOnly, detail: readOnly },
        { status: 403 },
      ),
      /Tailscale session is read-only.*local session/,
    ],
    [Response.json({ detail: "csrf required" }, { status: 403 }), /session has ended.*Reload the page/],
    // Tailscale after a restart: a fresh replay would be refused too, so only logging in again helps.
    [Response.json({ detail: "session required" }, { status: 401 }), /session has ended.*log in again/],
    [Response.json({ code: "invalid_detail_request" }, { status: 400 }), /whole bar number.*plain decimals/],
  ] as const) {
    await inspect(reply);
    const alert = (await screen.findByRole("alert")).textContent;
    expect(alert).toMatch(reason);
    expect(alert).not.toMatch(/Refresh the replay/);
    cleanup();
  }
});

it("keeps the check button focusable while it runs and sends the check once", async () => {
  const fields = () =>
    [/Bar index/, "Stop price", "Take-profit price", "Lower-timeframe CSV"].map(
      (name) => (screen.getByLabelText(name) as HTMLInputElement).readOnly,
    );
  let reply: (response: Response) => void = () => {};
  const fetch = await inspect(new Promise<Response>((resolve) => (reply = resolve)));
  const button = screen.getByRole("button", { name: "Checking…" });
  button.focus();
  expect(document.activeElement).toBe(button);
  expect(button.getAttribute("aria-disabled")).toBe("true");
  expect(fields()).toEqual([true, true, true, true]);
  fireEvent.click(button);
  expect(fetch).toHaveBeenCalledTimes(2);
  await act(async () => reply(Response.json(answer)));
  expect(await screen.findByText(/Order unknown/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Check order" }).getAttribute("aria-disabled")).toBe("false");
  expect(fields()).toEqual([false, false, false, false]);
});

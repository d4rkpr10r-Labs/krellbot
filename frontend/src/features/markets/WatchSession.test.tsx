import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ProviderAge } from "./ProviderAge";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));

const ticket = "c".repeat(64);
const start = { action: "start", mode: "rest", spot: false };
const step = { action: "step", ticket };
const stop = { action: "stop", ticket };
const sample = { events: 2, spot: 1, gaps: 0 };
const button = (name: string) => screen.getByRole("button", { name });
const startName = "Start continuous capture";
const stopName = "Stop capture";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function pending() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((ready) => { resolve = ready; });
  return { promise, resolve };
}

async function panel(reply: (action: string) => Response | Promise<Response>) {
  const commands: unknown[] = [];
  const requests: RequestInit[] = [];
  vi.stubGlobal("fetch", vi.fn((url, init) => {
    if (url === "/api/v1/observation-age") return Promise.resolve(Response.json({ source: "public_worker_v1", items: [] }));
    expect(url).toBe("/api/v1/observation-session");
    const body = JSON.parse(init.body);
    requests.push(init);
    commands.push(body);
    return Promise.resolve(reply(body.action));
  }));
  const view = render(<ProviderAge />);
  fireEvent.click(screen.getByText("Local book age"));
  await screen.findByText("No public worker readings recorded.");
  expect(commands).toEqual([]);
  expect(screen.getByLabelText("Book transport")).toHaveProperty("value", "rest");
  expect(screen.getByLabelText(/Include watched Coinbase/)).toHaveProperty("checked", false);
  return { ...view, commands, requests };
}

it("runs one authenticated pass at a time, stops and never reuses a ticket", async () => {
  const slow = pending();
  let passes = 0;
  const { commands, requests } = await panel((action) => {
    if (action === "start") return Response.json({ ticket });
    if (action === "stop") return Response.json({ stopped: true });
    return ++passes === 1 ? slow.promise : Response.json(sample);
  });
  vi.useFakeTimers();
  fireEvent.change(screen.getByLabelText("Book transport"), { target: { value: "compare" } });
  fireEvent.click(screen.getByLabelText(/Include watched Coinbase/));
  fireEvent.click(button(startName));
  const selected = { ...start, mode: "compare", spot: true };
  await act(() => vi.advanceTimersByTimeAsync(9000));
  expect(commands).toEqual([selected, step]);
  expect(screen.getByLabelText("Book transport")).toHaveProperty("disabled", true);
  slow.resolve(Response.json(sample));
  await act(() => vi.advanceTimersByTimeAsync(900));
  expect(screen.getByText(/Last pass/).textContent).toContain("2 event observations · 1 spot · 0 gaps");
  expect(commands).toEqual([selected, step]);
  await act(() => vi.advanceTimersByTimeAsync(300));
  expect(commands).toEqual([selected, step, step]);
  fireEvent.click(button(stopName));
  await act(() => vi.advanceTimersByTimeAsync(9000));
  expect(commands).toEqual([selected, step, step, stop]);
  expect(requests.at(-1)?.keepalive).toBe(true);
  for (const request of requests) expect(request).toMatchObject({
    credentials: "same-origin", cache: "no-store", method: "POST", redirect: "error",
    headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": "csrf" },
  });
});

it("revokes a late start after the panel closes without a first read", async () => {
  const late = pending();
  const { commands } = await panel(() => late.promise);
  fireEvent.click(button(startName));
  expect(commands).toEqual([start]);
  fireEvent.click(screen.getByText("Local book age"));
  await waitFor(() => expect(screen.queryByRole("button", { name: stopName })).toBeNull());
  late.resolve(Response.json({ ticket }));
  await waitFor(() => expect(commands).toEqual([start, stop]));
});

it("stops on navigation while the current pass finishes", async () => {
  const late = pending();
  const { commands } = await panel((action) => action === "step" ? late.promise : Response.json({ ticket }));
  fireEvent.click(button(startName));
  await waitFor(() => expect(commands).toEqual([start, step]));
  vi.useFakeTimers();
  fireEvent(window, new Event("pagehide"));
  late.resolve(Response.json(sample));
  await act(() => vi.advanceTimersByTimeAsync(9000));
  expect(commands).toEqual([start, step, stop]);
  expect(screen.queryByText(/Last pass/)).toBeNull();
  expect(button(startName)).toHaveProperty("disabled", false);
});

it.each([403, 409, 502, 200])("refuses a bad start (%s) without retry or private echo", async (status) => {
  const { commands } = await panel(() => Response.json({ ticket: "private" }, { status }));
  fireEvent.click(button(startName));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).not.toContain("private");
  if (status === 409) expect(alert.textContent).toContain("busy");
  expect(commands).toEqual([start]);
  expect(button(startName)).toHaveProperty("disabled", false);
});

it("stops on an invalid pass and cannot display invented coverage", async () => {
  const { commands } = await panel((action) => Response.json(action === "step" ? { ...sample, events: true } : { ticket }));
  fireEvent.click(button(startName));
  await screen.findByRole("alert");
  expect(commands).toEqual([start, step, stop]);
  expect(screen.queryByText(/Last pass/)).toBeNull();
});

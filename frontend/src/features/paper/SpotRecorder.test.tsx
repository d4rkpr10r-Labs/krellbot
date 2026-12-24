import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SpotBooks } from "./SpotBooks";

vi.mock("../../session", () => ({ getCsrf: () => "test-token" }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const watch = { venue: "kraken", pair: "XXBTZUSD", recent: [] };
const rows = [
  { sequence: 1, source_sequence: null, observed_ms: 1790000000000, gap: "invalid_book" },
  { sequence: 2, source_sequence: null, observed_ms: 1790000015000, gap: null },
];

it("adds a pair, captures due books only on request, and removes without deleting evidence", async () => {
  const views = [[], [watch], [{ ...watch, recent: rows }], []];
  const fetch = vi.fn(async (_path: string, _init: RequestInit) =>
    Response.json({ schema_version: "1", items: views.shift() }),
  );
  vi.stubGlobal("fetch", fetch);
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  fireEvent.click(await screen.findByRole("button", { name: "Watch pair" }));
  expect(await screen.findByText(/No observations/)).toBeTruthy();
  expect(fetch).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole("button", { name: "Record due books" }));
  expect(await screen.findByText(/Invalid book/)).toBeTruthy();
  expect(screen.getByText(/#2/).textContent).toContain("sequence unknown");
  fireEvent.click(screen.getByRole("button", { name: "Stop watching kraken XXBTZUSD" }));
  await waitFor(() => expect(screen.queryByText(/#2/)).toBeNull());
  expect(fetch.mock.calls.map((call) => call[0])).toEqual([
    "/api/v1/paper/spot-books",
    "/api/v1/paper/spot-books?action=watch&venue=kraken&pair=XXBTZUSD",
    "/api/v1/paper/spot-books?action=capture",
    "/api/v1/paper/spot-books?action=unwatch&venue=kraken&pair=XXBTZUSD",
  ]);
  for (const call of fetch.mock.calls.slice(1))
    expect(call[1]).toMatchObject({ method: "POST", headers: { "X-Krellbot-CSRF": "test-token" } });
});

it("never turns unreadable evidence into an empty watchlist", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ code: "unavailable" }, { status: 409 })));
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  expect((await screen.findByRole("alert")).textContent).toMatch(/unavailable/);
  expect(screen.queryByText(/No observations/)).toBeNull();
});

it("explains offline and read-only refusals instead of a generic failure", async () => {
  const replies = [
    Response.json({ schema_version: "1", items: [watch] }),
    Response.json({ code: "prediction_offline" }, { status: 403 }),
    Response.json({ schema_version: "1", items: [watch] }),
    Response.json({ code: "remote_read_only" }, { status: 403 }),
  ];
  vi.stubGlobal("fetch", vi.fn(async () => replies.shift()));
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  fireEvent.click(await screen.findByRole("button", { name: "Record due books" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/Offline mode is on/);
  fireEvent.click(screen.getByRole("button", { name: "Refresh recordings" }));
  fireEvent.click(await screen.findByRole("button", { name: "Record due books" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/Tailscale session is read-only/);
});

it("keeps an unreadable recording listed, labels failed reads and names skipped exchanges", async () => {
  const failed = { sequence: 3, source_sequence: null, observed_ms: 1790000030000, gap: "read_failed" };
  const coinbase = { venue: "coinbase", pair: "ETH-USD", recent: [failed] };
  const views = [
    { schema_version: "1", items: [{ ...watch, recent: null }, coinbase] },
    { schema_version: "1", items: [coinbase], pass: { captured: 0, gaps: 0, backlog: {}, busy: ["coinbase"] } },
  ];
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(views.shift())));
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  expect(await screen.findByText(/can't be read by this version/)).toBeTruthy();
  expect(screen.getByText(/#3/).textContent).toContain("Read failed or arrived out of order");
  fireEvent.click(screen.getByRole("button", { name: "Record due books" }));
  await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/Skipped coinbase/));
});

async function openRecorder() {
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
}

it("keeps every control and each pair's row through a failed read and a new observation", async () => {
  const later = { sequence: 3, source_sequence: null, observed_ms: 1790000030000, gap: null };
  const replies = [
    Response.json({ schema_version: "1", items: [{ ...watch, recent: rows }] }),
    Response.json({ code: "spot_capture_unavailable" }, { status: 409 }),
    Response.json({ schema_version: "1", items: [{ ...watch, recent: [...rows, later] }] }),
  ];
  vi.stubGlobal("fetch", vi.fn(async () => replies.shift()));
  await openRecorder();
  const heading = await screen.findByRole("heading", { name: /kraken XXBTZUSD/ });
  const second = screen.getByText(/#2/);
  fireEvent.click(screen.getByRole("button", { name: "Refresh recordings" }));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toMatch(/can't be read/);
  expect(alert.textContent).toMatch(/Record due books repairs it/);
  for (const name of ["Watch pair", "Record due books", "Stop watching kraken XXBTZUSD"])
    expect(screen.getByRole("button", { name })).toBeTruthy();
  expect(screen.getByText(/#2/)).toBe(second);
  fireEvent.click(screen.getByRole("button", { name: "Refresh recordings" }));
  expect(await screen.findByText(/#3/)).toBeTruthy();
  expect(screen.getByRole("heading", { name: /kraken XXBTZUSD/ })).toBe(heading);
  expect(screen.queryByRole("alert")).toBeNull();
});

it("offers a new watch list when this version can't read the old one", async () => {
  const fetch = vi.fn(async (_path: string, _init: RequestInit) =>
    fetch.mock.calls.length === 1
      ? Response.json({ code: "spot_watchlist_unreadable" }, { status: 409 })
      : Response.json({ schema_version: "1", items: [] }),
  );
  vi.stubGlobal("fetch", fetch);
  await openRecorder();
  expect((await screen.findByRole("alert")).textContent).toMatch(/can't read the watch list.*old file is kept/);
  expect(screen.getByRole("button", { name: "Record due books" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Start a new watch list" }));
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  expect(screen.queryByRole("button", { name: "Start a new watch list" })).toBeNull();
  expect(fetch.mock.calls[1][0]).toBe("/api/v1/paper/spot-books?action=reset");
  expect(fetch.mock.calls[1][1]).toMatchObject({ method: "POST", headers: { "X-Krellbot-CSRF": "test-token" } });
});

it("keeps Start a new watch list in place while it runs, then moves focus to Watch pair", async () => {
  let reply: (response: Response) => void = () => {};
  const fetch = vi.fn((_path: string, _init: RequestInit) =>
    fetch.mock.calls.length === 1
      ? Promise.resolve(Response.json({ code: "spot_watchlist_unreadable" }, { status: 409 }))
      : new Promise<Response>((resolve) => {
          reply = resolve;
        }),
  );
  vi.stubGlobal("fetch", fetch);
  await openRecorder();
  const start = await screen.findByRole("button", { name: "Start a new watch list" });
  start.focus();
  fireEvent.click(start);
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  // While the request runs, the button and focus stay where they were.
  expect(screen.getByRole("button", { name: "Start a new watch list" })).toBe(start);
  expect(document.activeElement).toBe(start);
  reply(Response.json({ schema_version: "1", items: [] }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Start a new watch list" })).toBeNull());
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Watch pair" }));
});

it("says a watch list change couldn't be confirmed when the archive can't answer", async () => {
  const unavailable = () => Response.json({ code: "spot_capture_unavailable" }, { status: 409 });
  const replies = [
    Response.json({ schema_version: "1", items: [{ ...watch, pair: "XBTUSD" }] }),
    unavailable(),
    unavailable(),
    Response.json({ code: "spot_watchlist_unreadable" }, { status: 409 }),
    unavailable(),
  ];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_path: string, _init: RequestInit) => replies.shift() as Response),
  );
  await openRecorder();
  await screen.findByRole("button", { name: "Stop watching kraken XBTUSD" });
  const said = async (name: string) => {
    fireEvent.click(screen.getByRole("button", { name }));
    return (await screen.findByRole("alert")).textContent;
  };
  const change = "Krellbot couldn't confirm the change to the watch list. Refresh to check it.";
  expect(await said("Watch pair")).toBe(change);
  expect(await said("Stop watching kraken XBTUSD")).toBe(change);
  expect(await said("Refresh recordings")).toMatch(/can't read the watch list/);
  expect(await said("Start a new watch list")).toBe(
    "Krellbot couldn't confirm that a new watch list started. Refresh to check it.",
  );
});

it("names the watch list file and offers no new list when the file can't be opened", async () => {
  const unopened = () => Response.json({ code: "spot_watchlist_unavailable" }, { status: 409 });
  const replies = [
    Response.json({ code: "spot_watchlist_unreadable" }, { status: 409 }),
    ...Array.from({ length: 4 }, unopened),
  ];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_path: string, _init: RequestInit) => replies.shift() as Response),
  );
  await openRecorder();
  const start = await screen.findByRole("button", { name: "Start a new watch list" });
  start.focus();
  fireEvent.click(start);
  // A new list can't replace a path that can't be opened, so its button goes and focus moves on.
  await waitFor(() => expect(screen.queryByRole("button", { name: "Start a new watch list" })).toBeNull());
  // Focus moves in an effect after the button goes, so the test waits for it too.
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Watch pair" })));
  // The fault may pass, as when too many files are open, so moving the file comes last.
  const said =
    "Krellbot can't open the watch list, markets/spot-watch-v1.json in your Krellbot folder, so it records " +
    "and changes nothing. Refresh to try again. If it keeps happening, make it a file Krellbot can read, or " +
    "move it out of the markets folder to start an empty list.";
  expect(screen.getByRole("alert").textContent).toBe(said);
  for (const name of ["Record due books", "Watch pair", "Refresh recordings"]) {
    fireEvent.click(screen.getByRole("button", { name }));
    expect((await screen.findByRole("alert")).textContent).toBe(said);
  }
  expect(replies).toEqual([]);
  expect(screen.queryByRole("button", { name: "Start a new watch list" })).toBeNull();
});

it("explains a failed request in fixed words and never shows the failure's own text", async () => {
  const failures = [
    () => Promise.reject(new TypeError("Failed to fetch")),
    async () => new Response("<html>Upstream proxy error</html>", { status: 200 }),
    async () => new Response("null", { status: 200, headers: { "Content-Type": "application/json" } }),
    async () => new Response("<html>Bad gateway</html>", { status: 502 }),
  ];
  const fetch = vi.fn(async () => {
    const next = failures.shift();
    return next ? next() : Response.json({ schema_version: "1", items: [] });
  });
  vi.stubGlobal("fetch", fetch);
  await openRecorder();
  const seen = [(await screen.findByRole("alert")).textContent];
  for (let n = 0; n < 3; n++) {
    fireEvent.click(screen.getByRole("button", { name: "Refresh recordings" }));
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(n + 2));
    seen.push((await screen.findByRole("alert")).textContent);
  }
  expect(seen).toEqual([
    "Krellbot didn't answer. Check that it is still running, then refresh.",
    "Krellbot sent a reply this page can't read. Reload the page.",
    "Krellbot sent a reply this page can't read. Reload the page.",
    "Recordings are unavailable right now. Refresh to try again.",
  ]);
  expect(document.body.textContent).not.toMatch(/Failed to fetch|html|proxy|gateway|null|JSON|properties/i);
});

it("shows seconds, counts in words, announces a pass and stays focusable while busy", async () => {
  let finish: (reply: Response) => void = () => {};
  const pass = { captured: 1, gaps: 1, backlog: { "spot-kraken": 0, "spot-coinbase": 0 }, busy: [] };
  const fetch = vi.fn((_path: string, _init: RequestInit) =>
    fetch.mock.calls.length === 1
      ? Promise.resolve(Response.json({ schema_version: "1", items: [{ ...watch, recent: rows }] }))
      : new Promise<Response>((resolve) => {
          finish = resolve;
        }),
  );
  vi.stubGlobal("fetch", fetch);
  await openRecorder();
  expect((await screen.findByText(/#1/)).textContent).toMatch(/:20 [AP]M/);
  const status = screen.getByRole("status");
  expect(status.textContent).toBe("");
  expect(screen.getByText(/#2/).textContent).toMatch(/:35 [AP]M/);
  const record = screen.getByRole("button", { name: "Record due books" });
  fireEvent.click(record);
  fireEvent.click(record);
  expect(record.getAttribute("aria-disabled")).toBe("true");
  expect((record as HTMLButtonElement).disabled).toBe(false);
  expect(fetch).toHaveBeenCalledTimes(2);
  finish(Response.json({ schema_version: "1", items: [{ ...watch, recent: rows }], pass }));
  await waitFor(() => expect(status.textContent).toBe("1 snapshot · 1 gap · 0 still due"));
  expect(screen.getByRole("status")).toBe(status);
  expect(record.getAttribute("aria-disabled")).toBe("false");
});

it("warns that continuous observation can run prediction strategies", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ schema_version: "1", items: [] })));
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  const option = await screen.findByText("--spot-budget");
  expect(option.parentElement?.textContent).toContain("prediction paper runs");
});

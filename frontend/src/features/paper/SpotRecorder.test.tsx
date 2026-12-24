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
  expect((await screen.findByRole("status")).textContent).toMatch(/Skipped coinbase/);
});

it("warns that continuous observation can run prediction strategies", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ schema_version: "1", items: [] })));
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  const option = await screen.findByText("--spot-budget");
  expect(option.parentElement?.textContent).toContain("prediction paper runs");
});

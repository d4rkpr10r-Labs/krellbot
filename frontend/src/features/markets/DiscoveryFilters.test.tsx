import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { discover, firstPage } from "./browseFilters";
import type { Market } from "./client";
import { MarketsView } from "./MarketsView";

const at = Date.UTC(2026, 11, 2);
const time = (hours: number) => new Date(at + hours * 3_600_000).toISOString();
const row: Market = {
  provider: "kalshi", market_id: "TEMP-1", title: "High temperature", status: "open",
  created_time: time(-1), close_time: time(1), volume: "100.00", liquidity: "10", spread: "0.05", yes_ask: "0.5000",
};
const later: Market = {
  ...row, title: "Storms", market_id: "STORM-2", created_time: time(-48),
  close_time: time(12), volume: "250.10", spread: "0.01", liquidity: "1",
};
const unknown: Market = {
  provider: "kalshi", market_id: "NEW-3", title: "Unknown data", status: "open", close_time: null,
};
const meta = { origin: "Kalshi public data", observed_at_ms: at, stale: false };

afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.history.replaceState({}, "", "/"); });

it("filters by exact provider values and sorts unknowns last without mutating the page", () => {
  const a = { ...row, volume: "9007199254740992.8" };
  const b = { ...later, volume: "9007199254740992.81" };
  const page = [unknown, a, b];
  expect(discover(page, { ...firstPage, volume: "9007199254740992.801" }, at)).toEqual([b]);
  expect(discover(page, { ...firstPage, sort: "volume" }, at)).toEqual([b, a, unknown]);
  expect(discover(page, { ...firstPage, spread: ".05", liquidity: "10" }, at)).toEqual([a]);
  expect(discover(page, { ...firstPage, sort: "spread" }, at)).toEqual([b, a, unknown]);
  expect(discover(page, { ...firstPage, spread: "1.1" }, at)).toEqual([]);
  expect(discover(page, { ...firstPage, liquidity: "0" }, at)).toEqual([a, b]);
  expect(page).toEqual([unknown, a, b]);
});

it("uses the observation window, distinguishes creation from opening and excludes past closes", () => {
  const openOnly = { ...unknown, open_time: time(-1) };
  const older = { ...later, open_time: time(-1) };
  const closed = { ...row, close_time: time(0), created_time: time(1) };
  const page = [unknown, older, row, openOnly, closed];
  expect(discover(page, { ...firstPage, opened: "1" }, at)).toEqual([row, openOnly]);
  expect(discover(page, { ...firstPage, closing: "1" }, at)).toEqual([row]);
  expect(discover(page, { ...firstPage, closing: "24", sort: "closing" }, at)).toEqual([row, older]);
});

it("combines activity, time, sorting and search locally and resets the entire filter", async () => {
  const fetch = vi.fn(async () => Response.json({ ...meta, markets: [unknown, row, later], next_cursor: null }));
  vi.stubGlobal("fetch", fetch);
  render(<MarketsView />);
  const browse = within(screen.getByRole("region", { name: "Market browser" }));
  expect(await browse.findByRole("link", { name: row.title })).toBeDefined();
  fireEvent.change(browse.getByLabelText("Sort by"), { target: { value: "volume" } });
  expect(browse.getAllByRole("link")[0].textContent).toContain(later.title);
  fireEvent.click(browse.getByText("Activity and timing filters"));
  fireEvent.change(browse.getByLabelText("Min. liquidity"), { target: { value: "5" } });
  fireEvent.change(browse.getByLabelText("Listed in the past"), { target: { value: "24" } });
  fireEvent.change(browse.getByRole("searchbox"), { target: { value: "temp" } });
  expect(browse.getByText("1 of 3 contracts")).toBeDefined();
  expect(browse.getByRole("link").textContent).toContain("0.5000");
  fireEvent.click(browse.getByRole("button", { name: "Clear filters" }));
  expect(browse.getAllByRole("link")).toHaveLength(3);
  expect(browse.getByDisplayValue("Default order")).toBeDefined();
  expect(fetch).toHaveBeenCalledOnce();
});

it("resolves category and question once for two contracts on a Kalshi event only when requested", async () => {
  const event_ticker = "WEATHER-26";
  const rows = [row, later].map(m => ({ ...m, yes_label: m.title, event_ticker }));
  const fetch = vi.fn(async (path: string) => {
    const selected = rows.find(m => path.includes("/" + m.market_id + "?"));
    return Response.json(selected ? { ...meta, ...selected, title: "Tomorrow?", category: "Weather", series_ticker: "W" }
      : { ...meta, markets: rows, next_cursor: null });
  });
  vi.stubGlobal("fetch", fetch);
  render(<MarketsView />);
  await screen.findByRole("link", { name: row.title });
  fireEvent.click(screen.getByText("Activity and timing filters"));
  expect(fetch).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole("button", { name: "Load categories" }));
  await screen.findByRole("option", { name: "Weather" });
  fireEvent.change(screen.getByLabelText("Category, series or event"), { target: { value: "Weather" } });
  expect(screen.getAllByRole("link", { name: /Tomorrow/ })).toHaveLength(2);
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("keeps locally loaded category and title filters out of cross-page requests", async () => {
  const event_ticker = "WEATHER-26";
  const summary = { ...row, event_ticker };
  const fetch = vi.fn(async (path: string) => Response.json(path.includes("/TEMP-1?")
    ? { ...meta, ...summary, category: "Weather", title: "Tomorrow?" }
    : { ...meta, markets: [summary], next_cursor: null }));
  vi.stubGlobal("fetch", fetch);
  render(<MarketsView />);
  await screen.findByRole("link", { name: row.title });
  fireEvent.click(screen.getByText("Activity and timing filters"));
  fireEvent.click(screen.getByRole("button", { name: "Load categories" }));
  await screen.findByRole("option", { name: "Weather" });
  const group = screen.getByLabelText("Category, series or event");
  const search = screen.getByRole("searchbox");
  const submit = screen.getByRole<HTMLButtonElement>("button", { name: "Search across pages" });
  fireEvent.change(group, { target: { value: "Weather" } });
  expect(submit.disabled).toBe(true);
  expect(screen.getByText(/Loaded event labels apply to this page/)).toBeDefined();
  fireEvent.change(group, { target: { value: "" } });
  fireEvent.change(search, { target: { value: "Tomorrow" } });
  expect(submit.disabled).toBe(true);
  expect(fetch).toHaveBeenCalledTimes(2);
  fireEvent.change(group, { target: { value: event_ticker } });
  fireEvent.change(search, { target: { value: "" } });
  expect(submit.disabled).toBe(false);
  fireEvent.click(submit);
  expect(fetch.mock.calls[2][0]).toContain("group=WEATHER-26");
});

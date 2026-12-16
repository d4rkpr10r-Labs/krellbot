import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";
import { PredictionRunsPanel } from "./PaperMarkets";

const snapshot = { origin: "Kalshi public data", observed_at_ms: 1730000000000, stale: false };
const market = {
  provider: "kalshi", market_id: "WEATHER-70", title: "Will the temperature exceed 70°F?",
  yes_label: "Above 70°F", status: "open", close_time: null, category: "Weather",
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState({}, "", "/");
});

it("returns to the filtered provider page after inspecting a contract and can clear the filters", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    if (path.includes("/book?")) {
      return Response.json({ ...snapshot, yes_asks: [], yes_bids: [], no_asks: [], no_bids: [] });
    }
    if (path.includes("/WEATHER-70?")) return Response.json({ ...snapshot, ...market });
    if (!path.includes("cursor=")) return Response.json({ ...snapshot, markets: [], next_cursor: "second" });
    return Response.json({ ...snapshot, markets: [market], next_cursor: null });
  }));
  render(<MarketsView />);
  fireEvent.click(await screen.findByRole("button", { name: "Next page" }));
  const question = await screen.findByRole("link", { name: /Above 70°F/ });
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "above" } });
  fireEvent.change(screen.getByLabelText("Category, series or event"), { target: { value: "Weather" } });
  fireEvent.click(question);
  fireEvent.click(await screen.findByRole("link", { name: "Back to Kalshi contracts" }));
  expect(await screen.findByRole("link", { name: /Above 70°F/ })).toBeDefined();
  expect(screen.getByText("Page 2")).toBeDefined();
  expect(screen.getByDisplayValue("above")).toBeDefined();
  expect(screen.getByDisplayValue("Weather")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
  expect(screen.queryByDisplayValue("above")).toBeNull();
  expect(screen.getByDisplayValue("All groups")).toBeDefined();
});

it("preserves a draft estimate when closing setup or reviewing the pack option", async () => {
  window.history.replaceState({}, "", "/?view=markets&market=WEATHER-70");
  vi.stubGlobal("fetch", vi.fn(async (path: string) => Response.json(path.includes("/book?")
    ? { ...snapshot, yes_asks: [], yes_bids: [], no_asks: [], no_bids: [] }
    : { ...snapshot, ...market })));
  render(<MarketsView />);
  fireEvent.click(await screen.findByRole("button", { name: "Paper trade this market" }));
  fireEvent.change(screen.getByLabelText("Estimate source"), { target: { value: "my forecast" } });
  fireEvent.click(screen.getByRole("button", { name: "Hide setup" }));
  expect(screen.queryByRole("button", { name: "Start paper run" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Paper trade this market" }));
  fireEvent.change(screen.getByLabelText("Strategy setup"), { target: { value: "pack" } });
  expect(screen.getByLabelText("Strategy pack JSON")).toBeDefined();
  fireEvent.change(screen.getByLabelText("Strategy setup"), { target: { value: "manual" } });
  expect(screen.getByDisplayValue("my forecast")).toBeDefined();
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("can browse markets from Run without loading the local prediction ledger", () => {
  const browse = vi.fn();
  vi.stubGlobal("fetch", vi.fn());
  render(<PredictionRunsPanel onBrowseMarkets={browse} />);
  fireEvent.click(screen.getByRole("button", { name: "Browse markets" }));
  expect(browse).toHaveBeenCalledOnce();
  expect(fetch).not.toHaveBeenCalled();
});

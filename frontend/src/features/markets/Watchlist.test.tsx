import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";
vi.mock("../../session", () => ({ getCsrf: () => "test-token" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.history.replaceState({}, "", "/"); });
it("saves across pages and reopens the list with coverage after remount", async () => {
  const saved = new Map<string, { market_id: string; title: string }>();
  vi.stubGlobal("fetch", vi.fn(async (path: string, init: RequestInit) => {
    if (path.endsWith("/prediction-watchlist")) {
      if (init.method === "POST") {
        expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("test-token");
        const row = JSON.parse(String(init.body));
        if (row.action === "remove") saved.delete(row.market_id);
        else saved.set(row.market_id, { ...row, saved_at_ms: 1730000000000 });
      }
      return Response.json({ items: [...saved.values()], coverage: { kalshi: saved.size, polymarket: 0 } });
    }
    const id = path.includes("cursor") ? "SECOND" : "FIRST";
    return Response.json({ origin: "Fixture", observed_at_ms: 1730000000000, stale: false,
      markets: [{ title: id, market_id: id, provider: "kalshi", status: "open" }], next_cursor: id === "FIRST" ? "next" : null });
  }));
  const view = render(<MarketsView />);
  fireEvent.click(await screen.findByRole("button", { name: "Watch FIRST" }));
  await screen.findByText("Kalshi 1 · Polymarket 0");
  fireEvent.click(screen.getByRole("button", { name: "Next page" }));
  fireEvent.click(await screen.findByRole("button", { name: "Watch SECOND" }));
  await screen.findByText("Kalshi 2 · Polymarket 0");
  view.unmount();
  render(<MarketsView />);
  fireEvent.click(screen.getByRole("button", { name: "Open watchlist" }));
  expect(await screen.findByText("Kalshi 2 · Polymarket 0")).toBeDefined();
  expect(screen.getByRole("link", { name: "Kalshi · SECOND" }).getAttribute("href")).toContain("market=SECOND");
  fireEvent.click(screen.getByRole("button", { name: "Remove SECOND" }));
  await screen.findByText("Kalshi 1 · Polymarket 0");
});

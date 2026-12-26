import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.history.replaceState({}, "", "/"); });

it("previews the same Polymarket condition ID as cross-page search without an extra request", async () => {
  const market = { provider: "polymarket", status: "open", close_time: null };
  const condition = "0x" + "ab".repeat(32);
  const fetch = vi.fn(async () => Response.json({
    origin: "Fixture", observed_at_ms: Date.now(), stale: false, next_cursor: null,
    markets: [
      { ...market, market_id: "123", title: "Wind?", condition_id: condition },
      { ...market, market_id: "456", title: "Rain?", condition_id: "0x" + "cd".repeat(32) },
    ],
  }));
  vi.stubGlobal("fetch", fetch);
  window.history.replaceState({}, "", "/?view=markets&provider=polymarket");
  render(<MarketsView />);
  await screen.findByText("Rain?");
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: condition.toUpperCase() } });
  expect(screen.queryByText("Wind?")).not.toBeNull();
  expect(screen.queryByText("Rain?")).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
});

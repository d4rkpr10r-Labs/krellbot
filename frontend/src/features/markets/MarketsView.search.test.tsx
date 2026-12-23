import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";

const source = { origin: "Fixture", observed_at_ms: 1730000000000, stale: false };
afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.history.replaceState({}, "", "/"); });

it.each(["kalshi", "polymarket"])("searches %s beyond loaded contracts and keeps filters on continuation", async provider => {
  const calls: URLSearchParams[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    const query = new URL(path, window.location.href).searchParams;
    calls.push(query);
    const title = query.has("cursor") ? "Wind later?" : query.has("q") ? "Wind today?" : "Rain?";
    const market = { market_id: "123", provider, title, status: "open", close_time: null };
    return Response.json({ ...source, markets: [market], next_cursor: query.has("cursor") ? null : "abc",
      search: query.has("q") ? { pages_checked: 3, contracts_checked: 41, complete: query.has("cursor") } : undefined });
  }));
  window.history.replaceState({}, "", "/?view=markets&provider=" + provider);
  render(<MarketsView />);
  expect(await screen.findByText("Rain?")).toBeDefined();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "wind" } });
  fireEvent.change(screen.getByLabelText("Closing within"), { target: { value: "24h" } });
  expect(calls).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Search across pages" }));
  expect(await screen.findByText("Wind today?")).toBeDefined();
  expect(screen.getByText(/41 contracts across 3 pages/)).toBeDefined();
  expect(screen.getByText(/More pages available/)).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Next page" }));
  expect(await screen.findByText("Wind later?")).toBeDefined();
  expect(calls[2].get("cursor")).toBe("abc");
  expect(calls[2].get("q")).toBe("wind");
  expect(calls[2].get("closes")).toBe("24h");
  fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
  await waitFor(() => expect(screen.getByText("Rain?")).toBeDefined());
  expect(calls[3].has("cursor")).toBe(false);
  expect(calls[3].has("q")).toBe(false);
});

it.each(["loop", "busy"])("does not announce a complete or reusable continuation on a %s response", async mode => {
  const cursors: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    const query = new URL(path, window.location.href).searchParams;
    const cursor = query.get("cursor") ?? "";
    if (query.has("q")) cursors.push(cursor);
    const next_cursor = mode === "busy" ? null : cursor === "A" ? "B" : "A";
    return Response.json({ ...source, markets: [], next_cursor, provider_busy: mode === "busy" && query.has("q"),
      search: query.has("q") ? { pages_checked: 1,contracts_checked: 1,complete: false,missing_close:0,groups:[] } : undefined });
  }));
  render(<MarketsView />);
  await screen.findByText("No contracts on this page.");
  fireEvent.change(screen.getByRole("searchbox"), {target:{value:"wind"}});
  fireEvent.click(screen.getByRole("button", {name:"Search across pages"}));
  if (mode === "loop") {
    for (let n=1;n<=2;n++) {
      await screen.findByText(new RegExp("Page "+n));
      await screen.findByText(/More pages available/);
      fireEvent.click(screen.getByRole("button",{name:"Next page"}));
    }
    await screen.findByText(/repeated a page/i);
    const next=screen.getByRole("button",{name:"Next page"}) as HTMLButtonElement;
    expect(next.disabled).toBe(true);
    fireEvent.click(next);
    expect(cursors).toEqual(["","A","B"]);
  }
  await screen.findByText(/Search incomplete/);
  expect(screen.queryByText(/More pages available/)).toBeNull();
});

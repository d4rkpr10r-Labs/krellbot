import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MarketsView } from "./MarketsView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  history.replaceState({}, "", "/");
});

const shortcuts = [
  ["Watchlist", "Watchlist"],
  ["Feed", "Discovery feed"],
  ["Paper runs", "Prediction paper runs"],
  ["Wallets", "Wallet research"],
] as const;

it("puts contract search before the tools, and lets a keyboard user jump without changing the search or loading tools", async () => {
  const fetch = vi.fn(async () => Response.json({ origin: "Fixture", observed_at_ms: 100, stale: false,
    markets: [], next_cursor: null }));
  vi.stubGlobal("fetch", fetch);
  render(<MarketsView />);
  await screen.findByText("No contracts on this page.");
  const box = screen.getByRole<HTMLInputElement>("searchbox");
  fireEvent.change(box, {target: {value: "industrial output"}});
  const url = location.href;
  const nav = screen.getByRole("navigation", {name: "Market shortcuts"});
  for (const [name, label] of shortcuts) {
    const panel = screen.getByRole("region", {name: label});
    expect(box.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(within(nav).getByRole("button", {name}));
    expect(document.activeElement).toBe(panel);
  }
  expect(box.value).toBe("industrial output");
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(location.href).toBe(url);
});

it("keeps an invalid contract link visible before any tools without issuing a provider read", () => {
  history.replaceState({}, "", "/?view=markets&provider=polymarket&market=invalid");
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<MarketsView />);
  const message = screen.getByRole("alert");
  const panel = screen.getByRole("region", { name: "Discovery feed" });
  expect(message.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(fetch).not.toHaveBeenCalled();
});

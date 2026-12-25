import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MarketsView } from "./MarketsView";

vi.mock("../../session", () => ({ getCsrf: () => "fixture-token" }));

const scrolled = vi.fn();
const scrollIntoView = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView");
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  scrolled.mockReset();
  if (scrollIntoView) Object.defineProperty(Element.prototype, "scrollIntoView", scrollIntoView);
  else delete (Element.prototype as Partial<Element>).scrollIntoView;
  history.replaceState({}, "", "/");
});

/** The local research panels, which open or load only on request. */
const RESEARCH = ["Prediction paper runs", "Wallet research", "Discovery feed", "Watchlist",
  "Forecast evaluation", "Unverified forecast history", "Cross-venue research"];

/** Each jump, the region it lands in, and that region's own control, which the jump leaves alone. */
const JUMPS = [
  ["Paper runs", "Prediction paper runs", "Prediction paper runs"],
  ["Wallets", "Wallet research", "Open wallet research"],
  ["Feed", "Discovery feed", "Read watchlist feed"],
  ["Watchlist", "Watchlist", "Open watchlist"],
] as const;

const before = (first: Node, second: Node) => Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);

function serveEmptyPage() {
  const fetch = vi.fn(async () => Response.json({ origin: "Fixture", observed_at_ms: 100, stale: false,
    markets: [], next_cursor: null }));
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

it("puts contract search ahead of every local research panel", async () => {
  serveEmptyPage();
  render(<MarketsView />);
  await screen.findByText("No contracts on this page.");
  const search = screen.getByRole("searchbox", { name: "Search contracts" });
  for (const name of RESEARCH) expect(before(search, screen.getByRole("region", { name })), name).toBe(true);
  expect(before(search, screen.getByText("Historical trades and candles"))).toBe(true);
});

it("moves focus into each panel without opening it, reading, resetting the search or changing the URL", async () => {
  Element.prototype.scrollIntoView = scrolled;
  const fetch = serveEmptyPage();
  render(<MarketsView />);
  await screen.findByText("No contracts on this page.");
  const search = screen.getByRole<HTMLInputElement>("searchbox", { name: "Search contracts" });
  fireEvent.change(search, { target: { value: "industrial output" } });
  const url = location.href;
  const jumps = screen.getByRole("navigation", { name: "Market shortcuts" });
  expect(within(jumps).getAllByRole("button").map(button => button.textContent)).toEqual(JUMPS.map(([name]) => name));
  for (const [name, label, control] of JUMPS) {
    const region = screen.getByRole("region", { name: label });
    fireEvent.click(within(jumps).getByRole("button", { name }));
    const focused = document.activeElement as HTMLElement;
    expect(region.contains(focused), name).toBe(true);
    // Focus lands on the panel or its heading, never on a command a held key could press.
    expect(focused.matches("button, input, select, textarea, a[href], summary"), name).toBe(false);
    expect(scrolled).toHaveBeenLastCalledWith({ block: "start" });
    expect(scrolled.mock.contexts.at(-1)).toBe(focused);
    expect(within(region).getByRole("button", { name: control }).getAttribute("aria-expanded"), name).not.toBe("true");
  }
  expect(search.value).toBe("industrial output");
  expect(screen.getByRole<HTMLSelectElement>("combobox", { name: "Provider" }).value).toBe("kalshi");
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(location.href).toBe(url);
});

/** What a browser does on a click: focus the nearest focusable ancestor of what was clicked, else leave the page body focused. */
function click(node: HTMLElement) {
  fireEvent.mouseDown(node);
  const focusable = node.closest<HTMLElement>("[tabindex], button, a[href], input, select, textarea");
  if (focusable) focusable.focus();
  else (document.activeElement as HTMLElement | null)?.blur();
  fireEvent.click(node);
}

it("leaves the watchlist unfocusable once focus moves on from a jump, so a click on it still drops focus to the page", async () => {
  serveEmptyPage();
  render(<MarketsView />);
  await screen.findByText("No contracts on this page.");
  const watchlist = screen.getByRole("region", { name: "Watchlist" });
  const blank = within(watchlist).getByRole("button", { name: "Open watchlist" }).parentElement!;
  fireEvent.click(within(screen.getByRole("navigation", { name: "Market shortcuts" })).getByRole("button", { name: "Watchlist" }));
  expect(document.activeElement).toBe(watchlist);
  screen.getByRole("searchbox", { name: "Search contracts" }).focus();
  click(blank);
  expect(document.activeElement).toBe(document.body);
});

it("shows an open contract's details before the local research panels", async () => {
  history.replaceState({}, "", "/?view=markets&provider=kalshi&market=WEATHER-70");
  vi.stubGlobal("fetch", vi.fn(async (path: string) => Response.json(path.includes("/book?")
    ? { origin: "Fixture", observed_at_ms: 100, stale: false, yes_asks: [], yes_bids: [], no_asks: [], no_bids: [] }
    : { origin: "Fixture", observed_at_ms: 100, stale: false, provider: "kalshi", market_id: "WEATHER-70",
      title: "Will it rain?", status: "open", close_time: null })));
  render(<MarketsView />);
  const details = await screen.findByRole("region", { name: "Contract details" });
  await within(details).findByRole("heading", { name: "Will it rain?" });
  for (const name of RESEARCH) expect(before(details, screen.getByRole("region", { name })), name).toBe(true);
});

it("shows an invalid contract link's message before the local research panels without reading a provider", () => {
  history.replaceState({}, "", "/?view=markets&provider=polymarket&market=invalid");
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<MarketsView />);
  const message = screen.getByRole("alert");
  expect(message.textContent).toMatch(/unknown provider or contract ID/);
  for (const name of RESEARCH) expect(before(message, screen.getByRole("region", { name })), name).toBe(true);
  expect(fetch).not.toHaveBeenCalled();
});

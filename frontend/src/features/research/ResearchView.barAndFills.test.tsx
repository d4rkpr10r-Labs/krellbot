import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";

afterEach(cleanup);

const name = "Inspect bar and fills";
const buy = { side: "buy", price: "21.00000000005", qty: "0.002300", fee: "0.0001932000001", is_stop: false };
const sell = { side: "sell", price: "14.1250", qty: "0.002300", fee: "0.00012995", is_stop: true };

async function saved(pair: string, opening: unknown, getFills: ResearchClient["getFills"]) {
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(), getFills,
    getResult: async () => ({
      legacy_receipt: { venue: "coinbase", pair },
      trace: [
        { bar_ts: 1000, input: { open: 19, close: 20 }, target: { reason: "entry", long: true, stop_price: 16.75 } },
        { bar_ts: 2000, input: { ts_ms: 2000, open: opening, close: 22 }, target: { reason: "flat" } },
        { bar_ts: 3000, input: { ts_ms: 3000, open: 14.25, close: 15 }, target: { reason: "flat" } },
      ],
    }),
  };
  render(<ResearchView client={client} openedJob={{ id: "saved" }} />);
  const list = within(await screen.findByTestId("research-trace-scroll"));
  expect(screen.queryByRole("button", { name })).toBeNull();
  return (stamp: string) => fireEvent.click(list.getByRole("button", { name: stamp }));
}

function inspect() {
  const detail = within(screen.getByTestId("research-bar-detail"));
  const button = detail.getByRole("button", { name });
  expect(button.getAttribute("aria-expanded")).toBe("false");
  expect(detail.queryByRole("region", { name })).toBeNull();
  fireEvent.click(button);
  expect(button.getAttribute("aria-expanded")).toBe("true");
  return within(detail.getByRole("region", { name }));
}

it("keeps the selected bar open price distinct from each exact fill and resets on navigation", async () => {
  const read = vi.fn().mockResolvedValue({ fills: { 2000: [buy], 3000: [sell] } });
  const select = await saved("ETH-USDC", "20.99999999995", read);
  expect(read).not.toHaveBeenCalled();
  select("2000");
  await screen.findByTestId("research-bar-fill");
  const entry = inspect();
  expect(entry.getByText("1970-01-01T00:00:02.000Z")).toBeDefined();
  expect(entry.getByText("Open").nextElementSibling?.textContent).toBe("20.99999999995 USDC");
  expect(entry.getByText("Close").nextElementSibling?.textContent).toBe("22 USDC");
  expect(entry.getByText("0.002300 ETH")).toBeDefined();
  expect(entry.getByText("21.00000000005 USDC")).toBeDefined();
  expect(entry.getByText("0.0001932000001 USDC")).toBeDefined();

  select("3000");
  const exit = inspect();
  expect(exit.getByText("Open").nextElementSibling?.textContent).toBe("14.25 USDC");
  expect(exit.getByText("14.1250 USDC")).toBeDefined();
  expect(exit.getByText("0.00012995 USDC")).toBeDefined();
  expect(exit.queryByText("0.0001932000001 USDC")).toBeNull();
  expect(screen.getByTestId("research-bar-stop").textContent).toContain("16.75");
  expect(read).toHaveBeenCalledTimes(1);
});

it("preserves both fill legs in wire order and the receipt's quote on a single bar", async () => {
  const select = await saved("SOLUSD", 20, vi.fn().mockResolvedValue({ fills: { 2000: [buy, sell] } }));
  select("2000");
  await screen.findByText("Decision: stay flat");
  const fees = inspect().getAllByText("Fee").map(term => term.nextElementSibling?.textContent);
  expect(fees).toEqual(["0.0001932000001 USD", "0.00012995 USD"]);
});

it.each([undefined, "n/a", Infinity])("does not infer a missing opening price (%s) or unavailable fills", async open => {
  const select = await saved("", open, vi.fn().mockResolvedValue(null));
  select("2000");
  await screen.findByText("Decision: unavailable");
  const detail = inspect();
  expect(detail.getByText("Open").nextElementSibling?.textContent).toBe("unknown");
  expect(detail.getByText("Close").nextElementSibling?.textContent).toBe("22 (unit unknown)");
  expect(detail.getByText("Fills unavailable.")).toBeDefined();
  expect(detail.queryByText("Fee")).toBeNull();
});

it("distinguishes a confirmed empty bar from a read failure", async () => {
  const select = await saved("ETH-USD", 21, vi.fn().mockResolvedValue({ fills: {} }));
  select("2000");
  await screen.findByText("Decision: stay flat");
  expect(inspect().getByText("No simulated fills on this bar.")).toBeDefined();
});

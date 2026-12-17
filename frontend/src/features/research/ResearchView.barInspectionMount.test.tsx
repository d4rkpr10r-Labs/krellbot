import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";

afterEach(cleanup);

it("defers exact bar fields until inspection and preserves the expanded text for that bar", async () => {
  const opening = vi.fn(() => "19.9876543210123");
  const next = vi.fn(() => "23.00400");
  const getFills = vi.fn(async () => ({ fills: {
    "2000": [{ side: "buy" as const, qty: "0.20", price: "19.99", fee: "0.000001234500", is_stop: false }],
  } }));
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(), getFills,
    getResult: async () => ({
      legacy_receipt: { venue: "coinbase", pair: "ETH-USDC" },
      trace: [
        { bar_ts: 1000, input: { close: 19 }, target: { reason: "entry", long: true } },
        { bar_ts: 2000, input: { get open() { return opening(); }, close: 21 }, target: { reason: "flat" } },
        { bar_ts: 3000, input: { get open() { return next(); }, close: 24 }, target: { reason: "flat" } },
      ],
    }),
  };
  render(<ResearchView client={client} openedJob={{ id: "saved" }} />);
  const trace = within(await screen.findByTestId("research-trace-scroll"));
  // The raw receipt is already serialized. Only measure work caused by selection.
  opening.mockClear();
  next.mockClear();
  const name = "Inspect bar and fills";
  fireEvent.click(trace.getByRole("button", { name: "2000" }));
  await screen.findByTestId("research-bar-fill");
  expect(screen.getByText("close: 21")).toBeDefined();
  const toggle = screen.getByRole("button", { name });
  const body = document.getElementById(toggle.getAttribute("aria-controls")!)!;
  expect(opening).not.toHaveBeenCalled();
  expect(body.childElementCount).toBe(0);
  expect(body.hidden).toBe(true);

  toggle.focus();
  fireEvent.click(toggle);
  expect(document.activeElement).toBe(toggle);
  expect(screen.getByRole("region", { name })).toBe(body);
  expect(opening).toHaveBeenCalled();
  const price = within(body).getByText("19.9876543210123 USDC");
  expect(within(body).getByText("0.000001234500 USDC")).toBeDefined();
  fireEvent.click(toggle);
  expect(body.hidden).toBe(true);
  fireEvent.click(toggle);
  expect(within(body).getByText("19.9876543210123 USDC")).toBe(price);

  fireEvent.click(trace.getByRole("button", { name: "3000" }));
  expect(body.isConnected).toBe(false);
  expect(next).not.toHaveBeenCalled();
  const second = screen.getByRole("button", { name });
  expect(second.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(second);
  expect(within(screen.getByRole("region", { name })).getByText("23.00400 USDC")).toBeDefined();
  expect(getFills).toHaveBeenCalledTimes(1);
});

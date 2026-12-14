import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";

afterEach(cleanup);

async function load() {
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => ({
      legacy_receipt: {},
      trace: Array.from({ length: 200 }, (_, index) => ({
        bar_ts: index + 1, input: { close: 10 }, target: { reason: index === 150 ? "entry" : "flat" },
      })),
    }),
  };
  render(<ResearchView client={client} openedJob={{ id: "saved" }} />);
  const scroll = await screen.findByTestId("research-trace-scroll");
  return { scroll, rows: scroll.querySelectorAll("button") };
}

it("opens fully visible rows without reading layout after the selection commits", async () => {
  const { scroll, rows } = await load();
  // One row of travel does not move the overscan anchor. Both visible edges
  // are exact, so a cached render offset would misclassify the bottom row.
  let offset = 24;
  let target = rows[20];
  const reads: string[] = [];
  function measure(name: string, value: number) {
    if (target.getAttribute("aria-pressed") === "true") reads.push(name);
    return value;
  }
  Object.defineProperties(scroll, {
    scrollTop: { get: () => measure("scrollTop", offset), set: (y: number) => { offset = y; } },
    clientHeight: { get: () => measure("clientHeight", 480) },
  });
  fireEvent.scroll(scroll);
  for (target of [rows[20], rows[1], rows[10]]) {
    fireEvent.click(target);
    expect(target.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe(target.textContent);
    expect(offset).toBe(24);
  }
  expect(reads).toEqual([]);
});

it.each([[0, 0], [20, 240], [30, 480]])("still reveals clipped or offscreen row %i", async (index, expected) => {
  const { scroll, rows } = await load();
  scroll.scrollTop = 12;
  fireEvent.scroll(scroll);
  fireEvent.click(rows[index]);
  expect(scroll.scrollTop).toBe(expected);
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe(String(index + 1));
});

it("a repeated row click cannot suppress later chart navigation", async () => {
  const { scroll, rows } = await load();
  fireEvent.click(rows[4]);
  fireEvent.click(rows[4]);
  fireEvent.click(screen.getByTestId("research-price-trade-marker-buy"));
  expect(scroll.scrollTop).toBe(150 * 24 - 240);
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe("151");
});

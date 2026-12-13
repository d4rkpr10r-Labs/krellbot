import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";

afterEach(cleanup);

it("does not unregister retained targets while crossing an overscan window", async () => {
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => ({
      legacy_receipt: {},
      trace: Array.from({ length: 200 }, (_, i) => ({ bar_ts: i + 1, input: { close: 10 } })),
    }),
  };
  render(<ResearchView client={client} openedJob={{ id: "saved" }} />);
  const scroll = await screen.findByTestId("research-trace-scroll");
  const row = scroll.querySelectorAll("button")[15];
  row.focus();
  const removed: unknown[] = [];
  const original = Map.prototype.delete;
  const observe = vi.spyOn(Map.prototype, "delete").mockImplementation(function (this: Map<unknown, unknown>, key) {
    if (this.get(key) === row) removed.push(key);
    return original.call(this, key);
  });
  try {
    scroll.scrollTop = 10 * 24;
    fireEvent.scroll(scroll);
    expect(document.activeElement).toBe(row);
    fireEvent.keyDown(row, { key: "ArrowDown" });
    expect(document.activeElement?.textContent).toBe("17");
    expect(removed).toEqual([]);
  } finally {
    observe.mockRestore();
  }
});

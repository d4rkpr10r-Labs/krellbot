import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";

afterEach(() => {
  vi.restoreAllMocks();
  cleanup();
});

async function instrument(index = 0) {
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => ({
      legacy_receipt: {},
      trace: Array.from({ length: 200 }, (_, i) => ({ bar_ts: i + 1, input: { close: 10 + i } })),
    }),
  };
  render(<ResearchView client={client} openedJob={{ id: "saved" }} />);
  const scroll = await screen.findByTestId("research-trace-scroll");
  scroll.querySelectorAll("button")[index].focus();
  const focus = vi.spyOn(HTMLElement.prototype, "focus");
  let reads = 0;
  const writes: number[] = [];
  const viewport = { top: 0, limit: 4320 };
  Object.defineProperty(scroll, "scrollTop", {
    get() { reads++; return viewport.top; },
    set(value: number) {
      writes.push(value);
      viewport.top = Math.min(value, viewport.limit);
    },
  });
  function key(name: string) {
    reads = 0;
    writes.length = 0;
    focus.mockClear();
    expect(fireEvent.keyDown(document.activeElement!, { key: name })).toBe(false);
    return { reads, writes, focus: focus.mock.calls, stamp: document.activeElement?.textContent };
  }
  return { scroll, viewport, key };
}

const move = [[{ preventScroll: true }]];

it("uses the current offset once for a visible row and reads back a real scroll", async () => {
  const { key, viewport } = await instrument(19);
  // One row of manual travel leaves the rendered window at zero.
  viewport.top = 24;
  expect(key("ArrowDown")).toEqual({ reads: 1, writes: [], focus: move, stamp: "21" });
  expect(key("ArrowDown")).toEqual({ reads: 2, writes: [48], focus: move, stamp: "22" });
  expect(key("ArrowUp")).toEqual({ reads: 1, writes: [], focus: move, stamp: "21" });
});

it("reveals a clipped boundary without refocusing the same button", async () => {
  const { key, viewport } = await instrument();
  viewport.top = 0.5;
  expect(key("ArrowUp")).toEqual({ reads: 2, writes: [0], focus: [], stamp: "1" });
  expect(key("Home")).toEqual({ reads: 1, writes: [], focus: [], stamp: "1" });
});

it("anchors distant jumps at the actual browser offset and keeps selection separate", async () => {
  const { scroll, viewport, key } = await instrument();
  fireEvent.click(document.activeElement!);
  viewport.limit = 4319.5;
  expect(key("End")).toEqual({ reads: 2, writes: [4320], focus: move, stamp: "200" });
  // The browser stopped just short of row 181. With eight rows of
  // overscan the first mounted row is 172, one earlier than requested.
  expect(scroll.querySelector("button")?.textContent).toBe("172");
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe("1");
  expect(key("Home")).toEqual({ reads: 2, writes: [0], focus: move, stamp: "1" });
});

it("advances the rendered window after unsignaled manual travel even without a write", async () => {
  const { scroll, viewport, key } = await instrument(19);
  viewport.top = 240;
  expect(key("ArrowDown")).toEqual({ reads: 1, writes: [], focus: move, stamp: "21" });
  expect(scroll.querySelector("button")?.textContent).toBe("3");
});

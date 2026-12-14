import { Profiler } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function load() {
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => ({
      legacy_receipt: {},
      trace: Array.from({ length: 200 }, (_, i) => ({ bar_ts: i + 1, input: { close: 10 } })),
    }),
  };
  const commits = vi.fn();
  render(
    <Profiler id="research" onRender={commits}>
      <ResearchView client={client} openedJob={{ id: "saved" }} />
    </Profiler>,
  );
  const scroll = await screen.findByTestId("research-trace-scroll");
  scroll.querySelector("button")!.focus();
  commits.mockClear();
  return { scroll, commits };
}

it("reuses mounted trace rows during a keyboard walk and small scrolls", async () => {
  const { scroll, commits } = await load();
  for (let stamp = 2; stamp <= 200; stamp++) {
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    expect(document.activeElement?.textContent).toBe(String(stamp));
  }
  expect(scroll.scrollTop).toBe(200 * 24 - 480);
  // 180 rows of travel should reuse a mounted window for at least four
  // rows per update, including the first and last partial windows.
  expect(commits.mock.calls.length).toBeLessThanOrEqual(45);

  scroll.scrollTop = 2400;
  fireEvent.scroll(scroll);
  commits.mockClear();
  for (let px = 1; px < 24; px++) {
    scroll.scrollTop = 2400 + px;
    fireEvent.scroll(scroll);
  }
  expect(commits).not.toHaveBeenCalled();
  const labels = Array.from(scroll.querySelectorAll("button"), row => row.textContent);
  expect(labels).toContain("101");
  expect(labels).toContain("121");
});

async function resizable() {
  const updates = new Map<Element, () => void>();
  vi.stubGlobal("ResizeObserver", class {
    constructor(private readonly update: () => void) {}
    observe(node: Element) { updates.set(node, this.update); }
    disconnect() {}
  });
  const { scroll } = await load();
  function resize(width: number) {
    Object.defineProperty(scroll, "clientWidth", { value: width, configurable: true });
    act(() => updates.get(scroll)!());
  }
  return { scroll, resize };
}

it("keeps the focused row in view when touch and desktop heights change", async () => {
  const { scroll, resize } = await resizable();
  fireEvent.keyDown(document.activeElement!, { key: "End" });
  fireEvent.keyDown(document.activeElement!, { key: "ArrowUp" });
  const row = document.activeElement;
  expect(row?.textContent).toBe("199");
  for (const [width, height] of [[390, 44], [960, 24]]) {
    resize(width);
    expect(document.activeElement).toBe(row);
    expect(scroll.scrollTop).toBeLessThanOrEqual(198 * height);
    expect(scroll.scrollTop + 480).toBeGreaterThanOrEqual(199 * height);
    expect(scroll.scrollTop + 480).toBeLessThanOrEqual(200 * height);
  }
});

it("keeps both partially visible rows on a width-only resize with focus outside the viewport", async () => {
  const { scroll, resize } = await resizable();
  resize(960);
  scroll.scrollTop = 100 * 24;
  fireEvent.scroll(scroll);
  scroll.querySelector("button")!.focus();
  scroll.scrollTop = 107.5 * 24;
  fireEvent.scroll(scroll);
  resize(900);
  expect(scroll.scrollTop).toBe(107.5 * 24);
  const labels = Array.from(scroll.querySelectorAll("button"), row => row.textContent);
  expect(labels).toContain("108");
  expect(labels).toContain("128");
});

it("retains keyboard focus away from the selection when row height changes", async () => {
  const { scroll, resize } = await resizable();
  fireEvent.click(document.activeElement!);
  const detail = screen.getByTestId("research-bar-detail");
  expect(detail.getAttribute("data-bar-ts")).toBe("1");
  fireEvent.keyDown(document.activeElement!, { key: "End" });
  const last = document.activeElement!;
  expect(last.textContent).toBe("200");
  for (const [width, size] of [[390, 44], [960, 24]]) {
    resize(width);
    expect(document.activeElement).toBe(last);
    expect(scroll.scrollTop + 480).toBe(200 * size);
    expect(detail.getAttribute("data-bar-ts")).toBe("1");
  }
  fireEvent.click(last);
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe("200");
});

it("observes the trace viewport on its first visible commit", async () => {
  const observed = new WeakSet<Element>();
  vi.stubGlobal("ResizeObserver", class {
    constructor(private readonly update: () => void) {}
    observe(node: Element) {
      observed.add(node);
      this.update();
    }
    disconnect() {}
  });
  const mounted: boolean[] = [];
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => ({ legacy_receipt: {}, trace: [{ bar_ts: 1, input: { close: 10 } }] }),
  };
  render(
    <Profiler id="first-visible-trace" onRender={() => {
      const node = screen.queryByTestId("research-trace-scroll");
      if (node) mounted.push(observed.has(node));
    }}>
      <ResearchView client={client} openedJob={{ id: "saved" }} />
    </Profiler>,
  );
  await screen.findByTestId("research-trace-scroll");
  expect(mounted[0]).toBe(true);
});

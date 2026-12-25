import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Navigation } from "./Navigation";

const fontsDescriptor = Object.getOwnPropertyDescriptor(document, "fonts");
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  if (fontsDescriptor) Object.defineProperty(document, "fonts", fontsDescriptor);
  else Reflect.deleteProperty(document, "fonts");
});

function phoneStrip() {
  const observed = new Map<Element, () => void>();
  vi.stubGlobal("ResizeObserver", class {
    constructor(private readonly callback: () => void) {}
    observe(node: Element) { observed.set(node, this.callback); }
    disconnect() {
      for (const [node, handler] of observed) if (handler === this.callback) observed.delete(node);
    }
  });
  let finish!: () => void;
  const ready = new Promise<void>(resolve => { finish = resolve; });
  Object.defineProperty(document, "fonts", { configurable: true, value: { ready } });
  const { rerender, unmount } = render(<Navigation active="home" onChange={vi.fn()} />);
  const strip = screen.getByTestId("kbot-nav-primary");
  const tab = strip.querySelector<HTMLElement>('[data-view="home"]')!;
  let content = 532;
  let width = 390;
  Object.defineProperties(strip, {
    clientWidth: { get: () => width },
    scrollWidth: { get: () => content },
  });
  strip.getBoundingClientRect = () => new DOMRect(0, 0, width, 44);
  tab.getBoundingClientRect = () => new DOMRect(59 - strip.scrollLeft, 0, 108, 44);
  const resize = (target: Element) => act(() => { observed.get(target)?.(); });
  resize(strip);
  expect(strip.dataset.fade).toBe("end");
  return {
    strip, tab, rerender, unmount, observed,
    fontsReady: () => act(async () => { finish(); await ready; }),
    resize,
    grow: () => { content = 557; },
    width: (size: number) => { width = size; },
    scroll: (offset: number) => { strip.scrollLeft = offset; fireEvent.scroll(strip); },
  };
}

it("keeps the end visible when the bundled font completes after a manual scroll", async () => {
  const { strip, scroll, fontsReady, grow } = phoneStrip();
  scroll(142);
  expect(strip.dataset.fade).toBe("start");
  grow();
  await fontsReady();
  expect(strip.scrollLeft).toBe(167);
  expect(strip.dataset.fade).toBe("start");
});

it("handles child-only reflow even when the scroll event arrives after layout", () => {
  const { strip, tab, grow, resize, unmount, observed } = phoneStrip();
  strip.scrollLeft = 142;
  grow();
  resize(tab);
  expect(strip.scrollLeft).toBe(167);
  expect(strip.dataset.fade).toBe("start");
  fireEvent.scroll(strip);
  expect(strip.dataset.fade).toBe("start");
  unmount();
  expect(observed.size).toBe(0);
});

it("keeps intentional middle positions through font loading and width changes", async () => {
  const { strip, scroll, grow, width, resize, fontsReady } = phoneStrip();
  scroll(104);
  grow();
  await fontsReady();
  width(360);
  resize(strip);
  expect(strip.scrollLeft).toBe(104);
  expect(strip.dataset.fade).toBe("both");
  scroll(0);
  width(640);
  resize(strip);
  expect(strip.hasAttribute("data-fade")).toBe(false);
});

it("restarts active tab tracking on navigation and reveals a wider linked tab", async () => {
  const { strip, scroll, rerender, fontsReady } = phoneStrip();
  scroll(100);
  const settings = strip.querySelector<HTMLElement>('[data-view="settings"]')!;
  let tabWidth = 80;
  settings.getBoundingClientRect = () => new DOMRect(420 - strip.scrollLeft, 0, tabWidth, 44);
  rerender(<Navigation active="settings" onChange={vi.fn()} />);
  expect(strip.scrollLeft).toBe(110);
  tabWidth += 12;
  await fontsReady();
  expect(strip.scrollLeft).toBe(122);
  expect(strip.dataset.fade).toBe("both");
});

it("honors a slow drag made up of one-pixel scroll events", async () => {
  const { strip, scroll, fontsReady } = phoneStrip();
  for (let offset = 1; offset <= 104; offset++) scroll(offset);
  await fontsReady();
  expect(strip.scrollLeft).toBe(104);
  expect(strip.dataset.fade).toBe("both");
});

it("keeps following the tab when a wider strip clamps the offset the reveal left", async () => {
  const { strip, rerender, resize, width, fontsReady } = phoneStrip();
  const settings = strip.querySelector<HTMLElement>('[data-view="settings"]')!;
  let tabWidth = 80;
  settings.getBoundingClientRect = () => new DOMRect(420 - strip.scrollLeft, 0, tabWidth, 44);
  rerender(<Navigation active="settings" onChange={vi.fn()} />);
  expect(strip.scrollLeft).toBe(110);
  // The strip widens to 450: only 82 px of room remain, and the browser clamps the offset to it.
  width(450);
  strip.scrollLeft = 82;
  resize(strip);
  fireEvent.scroll(strip);
  tabWidth += 40;
  await fontsReady();
  // Still following the tab: the wider label is revealed, 8 px further.
  expect(strip.scrollLeft).toBe(90);
});

it("follows the tab again once the strip has no room left to scroll", async () => {
  const { strip, tab, scroll, resize, width, fontsReady } = phoneStrip();
  scroll(100);
  // One pixel of room is none: the browser clamps the offset and the user's position is gone.
  width(531);
  strip.scrollLeft = 1;
  resize(strip);
  width(390);
  resize(strip);
  tab.getBoundingClientRect = () => new DOMRect(300 - strip.scrollLeft, 0, 150, 44);
  await fontsReady();
  expect(strip.scrollLeft).toBe(60);
});

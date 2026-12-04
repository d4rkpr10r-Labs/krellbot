/**
 * The Preview chip (M46.A9, owner decision D8).
 *
 * Research and Strategy studio each show one "Preview" chip in their page
 * header, with a one-line tooltip saying what may change. Markets and Deploy
 * show none. The chip changes no behaviour.
 * Contract: KRELL-SIGNAL-20261010.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { PaperClient } from "../features/paper/client";
import { PREVIEW_VIEWS, PreviewChip } from "./PreviewChip";
import { WorkstationShell } from "./WorkstationShell";
import { clickShellNav } from "./navTestUtils";

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

beforeAll(() => {
  if (typeof globalThis.ResizeObserver !== "function") {
    globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
  }
});

vi.mock("../session", () => ({
  redeemBootstrap: (): Promise<void> => Promise.resolve(),
  recoverCsrf: (): Promise<boolean> => Promise.resolve(true),
  getCsrf: (): string => "test-csrf",
  issueReconnectToken: (): Promise<never> => Promise.reject(new Error("not stubbed")),
  redeemReconnectToken: (): Promise<void> => Promise.resolve(),
}));

function makePaperClient(): PaperClient {
  return {
    getStatus: vi.fn(async () => ({ schema_version: "1", armed: false })),
    pauseEntries: vi.fn().mockResolvedValue({ schema_version: "1", code: "entries_paused", ok: true }),
    resumeEntries: vi.fn().mockResolvedValue({ schema_version: "1", code: "entries_resumed", ok: true }),
    disarm: vi.fn().mockResolvedValue({ schema_version: "1", code: "disarmed", ok: true }),
  };
}

async function renderShellAt(label: string): Promise<void> {
  render(<WorkstationShell paperClient={makePaperClient()} />);
  await act(async () => {
    await Promise.resolve();
  });
  clickShellNav(label);
}

/** The view's page heading, and the header row it sits in. */
function heading(name: string): HTMLElement {
  return screen.getByRole("heading", { level: 1, name });
}

afterEach(() => {
  cleanup();
  document.head.innerHTML = "";
  window.history.pushState({}, "", "/");
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the chip on its own", () => {
  it("reads Preview, with its tooltip closed until asked and described to a screen reader", () => {
    render(<PreviewChip view="research" />);
    const chip = screen.getByTestId("preview-chip");
    const label = within(chip).getByRole("button", { name: "Preview" });
    const tip = within(chip).getByTestId("preview-chip-tip");

    expect(tip.hidden).toBe(true);
    expect(tip.getAttribute("role")).toBe("tooltip");
    expect(label.getAttribute("aria-describedby")).toBe(tip.id);
    expect(tip.textContent).toBe(PREVIEW_VIEWS.research);
  });

  it("opens on hover and closes when the pointer leaves", () => {
    render(<PreviewChip view="studio" />);
    const chip = screen.getByTestId("preview-chip");
    const tip = screen.getByTestId("preview-chip-tip");

    fireEvent.pointerEnter(chip);
    expect(tip.hidden).toBe(false);
    expect(tip.textContent).toBe(PREVIEW_VIEWS.studio);
    fireEvent.pointerLeave(chip);
    expect(tip.hidden).toBe(true);
  });

  it("Escape closes a tooltip opened by hover while focus is elsewhere", () => {
    render(<PreviewChip view="research" />);
    const chip = screen.getByTestId("preview-chip");
    const tip = screen.getByTestId("preview-chip-tip");

    fireEvent.pointerEnter(chip);
    expect(tip.hidden).toBe(false);
    expect(document.activeElement).toBe(document.body);
    fireEvent.keyDown(document.body, { key: "Tab" });
    expect(tip.hidden).toBe(false);
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(tip.hidden).toBe(true);
  });

  it("opens on keyboard focus or a tap, and closes on Escape or blur", () => {
    render(<PreviewChip view="studio" />);
    const label = screen.getByRole("button", { name: "Preview" });
    const tip = screen.getByTestId("preview-chip-tip");

    fireEvent.focus(label);
    expect(tip.hidden).toBe(false);
    fireEvent.keyDown(label, { key: "Escape" });
    expect(tip.hidden).toBe(true);

    fireEvent.click(label);
    expect(tip.hidden).toBe(false);
    fireEvent.blur(label);
    expect(tip.hidden).toBe(true);
  });

  it("each tooltip is one line saying what may change", () => {
    for (const [view, words] of Object.entries(PREVIEW_VIEWS)) {
      expect(words, view).not.toMatch(/\n/);
      expect(words, view).toMatch(/may change/);
      // One sentence.
      expect(words.split(/[.!?](\s|$)/).filter((part) => part.trim() !== "").length, view).toBe(1);
    }
  });

  it("changes no behaviour: a press submits nothing and goes nowhere", () => {
    const onSubmit = vi.fn((event: Event) => event.preventDefault());
    const before = window.location.href;
    render(
      <form onSubmit={(event) => onSubmit(event.nativeEvent)}>
        <PreviewChip view="research" />
      </form>,
    );
    const label = screen.getByRole("button", { name: "Preview" });
    expect(label.getAttribute("type")).toBe("button");

    fireEvent.click(label);
    expect(onSubmit).not.toHaveBeenCalled();
    expect(window.location.href).toBe(before);
  });
});

describe("where the chip shows", () => {
  it("Research shows one chip beside its page heading, with Research's tooltip", async () => {
    await renderShellAt("Research");
    const row = heading("Research").parentElement as HTMLElement;
    const chips = screen.getAllByTestId("preview-chip");

    expect(chips).toHaveLength(1);
    expect(row.contains(chips[0])).toBe(true);
    expect(chips[0].getAttribute("data-preview-view")).toBe("research");
    expect(within(chips[0]).getByTestId("preview-chip-tip").textContent).toBe(PREVIEW_VIEWS.research);
    // The heading's own name stays the view's name.
    expect(heading("Research").textContent).toBe("Research");
  });

  it("Strategy studio shows one chip beside its page heading, with Studio's tooltip", async () => {
    await renderShellAt("Strategy studio");
    const row = heading("Strategy studio").parentElement as HTMLElement;
    const chips = screen.getAllByTestId("preview-chip");

    expect(chips).toHaveLength(1);
    expect(row.contains(chips[0])).toBe(true);
    expect(chips[0].getAttribute("data-preview-view")).toBe("studio");
    expect(within(chips[0]).getByTestId("preview-chip-tip").textContent).toBe(PREVIEW_VIEWS.studio);
    // The studio's own page still renders under it.
    expect(screen.getByTestId("studio-selected-node")).toBeTruthy();
  });

  it("Markets shows no chip", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("{}", { status: 503, headers: { "Content-Type": "application/json" } })),
    );
    await renderShellAt("Markets");
    await waitFor(() => expect(heading("Markets")).toBeTruthy());
    expect(screen.queryAllByTestId("preview-chip")).toHaveLength(0);
  });

  it("Deploy shows no chip", async () => {
    await renderShellAt("Deploy");
    expect(heading("Deploy")).toBeTruthy();
    expect(screen.queryAllByTestId("preview-chip")).toHaveLength(0);
  });

  it("Run and Strategies show no chip either", async () => {
    await renderShellAt("Strategies");
    expect(heading("Strategies")).toBeTruthy();
    expect(screen.queryAllByTestId("preview-chip")).toHaveLength(0);
    clickShellNav("Run");
    expect(screen.queryAllByTestId("preview-chip")).toHaveLength(0);
  });
});

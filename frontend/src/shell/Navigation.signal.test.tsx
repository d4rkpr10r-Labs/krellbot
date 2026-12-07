/**
 * Navigation — scoped Signal presentation vocabulary evidence.
 * Contract: KRELL-SIGNAL-20261010.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { MORE_VIEWS, Navigation, PRIMARY_VIEWS } from "./Navigation";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const cssSource = readFileSync(
  resolve(__dirname, "Navigation.signal.css"),
  "utf8",
);

describe("Navigation Signal presentation (KRELL-SIGNAL-20261010)", () => {
  it("mounts the scoped Signal root with the shared navigation semantics", () => {
    render(<Navigation active="home" onChange={() => {}} />);
    const nav = screen.getByTestId("kbot-nav");
    expect(nav).toBeInstanceOf(HTMLElement);
    expect(nav.classList.contains("kbot-shell__nav-root")).toBe(true);
    expect(nav.getAttribute("role")).toBe("navigation");
    expect(nav.getAttribute("aria-label")).toBe("Workstation navigation");
  });

  it("renders primary VIEWS and More toggle with the scoped item vocabulary", () => {
    render(<Navigation active="home" onChange={() => {}} />);
    const primary = screen.getByTestId("kbot-nav-primary");
    const items = Array.from(primary.querySelectorAll(".kbot-nav__item"));
    expect(items.map((button) => button.textContent?.trim())).toEqual(
      PRIMARY_VIEWS.map((view) => view.label),
    );
    for (const item of items) {
      expect(item.classList.contains("kbot-shell__nav-item")).toBe(true);
    }
    expect(screen.getByTestId("kbot-nav-more-toggle")).toBeDefined();
  });

  it("marks only the active tab with the scoped active class and ARIA state", () => {
    render(<Navigation active="research" onChange={() => {}} />);
    fireEvent.click(screen.getByTestId("kbot-nav-more-toggle"));
    const nav = screen.getByTestId("kbot-nav");
    const active = screen.getByRole("button", { name: "Research" });
    expect(active.classList.contains("kbot-shell__nav-item--active")).toBe(
      true,
    );
    expect(active.getAttribute("aria-pressed")).toBe("true");
    expect(active.getAttribute("aria-current")).toBe("page");
    expect(
      nav.querySelectorAll(".kbot-shell__nav-item--active"),
    ).toHaveLength(1);
    for (const view of PRIMARY_VIEWS) {
      const other = screen.getByRole("button", { name: view.label });
      expect(other.classList.contains("kbot-shell__nav-item--active")).toBe(
        false,
      );
      expect(other.getAttribute("aria-pressed")).toBe("false");
      expect(other.getAttribute("aria-current")).toBeNull();
    }
  });

  it("reports every view selection through the existing onChange wiring", () => {
    const onChange = vi.fn();
    render(<Navigation active="home" onChange={onChange} />);
    for (const view of PRIMARY_VIEWS) {
      fireEvent.click(screen.getByRole("button", { name: view.label }));
    }
    for (const view of MORE_VIEWS) {
      // Picking a destination closes the menu, so open it for each one.
      fireEvent.click(screen.getByTestId("kbot-nav-more-toggle"));
      fireEvent.click(screen.getByRole("button", { name: view.label }));
    }
    expect(onChange.mock.calls).toEqual(
      [...PRIMARY_VIEWS, ...MORE_VIEWS].map((view) => [view.id]),
    );
  });

  it("leaves status reporting to StatusStrip instead of duplicating Local preview inside nav", () => {
    render(<Navigation active="home" onChange={() => {}} />);
    expect(screen.queryByTestId("nav-local-preview")).toBeNull();
    expect(screen.queryByTestId("nav-local-preview-note")).toBeNull();
  });

  it("scopes every stylesheet rule under the approved nav root selector", () => {
    render(<Navigation active="home" onChange={() => {}} />);
    expect(screen.getByTestId("kbot-nav")).toBeInstanceOf(HTMLElement);
    const stripped = cssSource.replace(/\/\*[\s\S]*?\*\//g, "");
    const blocks = Array.from(stripped.matchAll(/([^{}]+)\{([^{}]*)\}/g));
    expect(blocks.length).toBeGreaterThan(0);
    for (const block of blocks) {
      expect(block[1]).toContain(".kbot-shell__nav-root");
    }
    for (const scoped of [
      ".kbot-shell__nav-item",
      ".kbot-shell__nav-item--active",
      ".kbot-nav__primary",
      ".kbot-nav__more",
    ]) {
      expect(cssSource).toContain(`${".kbot-shell__nav-root"} ${scoped}`);
    }
  });

  it("keeps the approved Signal token fallbacks and the narrow-viewport layer", () => {
    render(<Navigation active="home" onChange={() => {}} />);
    expect(screen.getByTestId("kbot-nav-primary")).toBeInstanceOf(HTMLElement);
    expect(cssSource).toContain('var(--font-ui, "Manrope"');
    expect(cssSource).toContain("var(--seafoam, #a8d8d1)");
    expect(cssSource).toContain("var(--sage, #b3dda8)");
    expect(cssSource).toContain("var(--surface, #14222e)");
    expect(cssSource).toContain("var(--line, #22465d)");
    expect(cssSource).toContain("@media (max-width: 640px)");
    expect(cssSource).toMatch(/min-height:\s*44px/);
    expect(cssSource).toMatch(/overflow-wrap:\s*anywhere/);
    expect(cssSource).not.toContain("#a3ff12");
    expect(cssSource).not.toContain("lime");
    expect(cssSource).not.toContain("cyan");
  });
});

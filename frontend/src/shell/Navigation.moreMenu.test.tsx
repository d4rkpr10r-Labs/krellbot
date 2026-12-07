/**
 * More is a dropdown menu (M41.3): it opens on the toggle, and a pick,
 * Escape or a press outside closes it. A pick and Escape return focus to
 * the toggle. While a More view is active and the menu is shut, the toggle
 * stands in for that view: it is current and in the tab order. Opened from
 * the keyboard, focus moves into the menu; focus leaving the toggle and the
 * menu closes it; Escape pressed in another control leaves focus there.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Navigation } from "./Navigation";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function toggle(): HTMLElement {
  return screen.getByTestId("kbot-nav-more-toggle");
}

function menuOpen(): boolean {
  return screen.getByTestId("kbot-nav-more").getAttribute("data-open") === "1";
}

describe("the More menu opens and closes like a dropdown", () => {
  it("picking a destination closes the menu and returns focus to the toggle", () => {
    const onChange = vi.fn();
    render(<Navigation active="home" onChange={onChange} />);
    fireEvent.click(toggle());
    expect(menuOpen()).toBe(true);
    expect(toggle().getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Operations" }));
    expect(onChange).toHaveBeenCalledWith("operations");
    expect(menuOpen()).toBe(false);
    expect(toggle().getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(toggle());
  });

  it("Escape closes the menu and returns focus to the toggle", () => {
    render(<Navigation active="home" onChange={() => {}} />);
    fireEvent.click(toggle());
    const research = screen.getByRole("button", { name: "Research" });
    research.focus();
    // fireEvent returns false when the handler prevented the default.
    expect(fireEvent.keyDown(research, { key: "Escape" })).toBe(false);
    expect(menuOpen()).toBe(false);
    expect(document.activeElement).toBe(toggle());
  });

  it("leaves Escape alone while the menu is shut, or with a modifier", () => {
    render(<Navigation active="home" onChange={() => {}} />);
    expect(fireEvent.keyDown(document.body, { key: "Escape" })).toBe(true);
    fireEvent.click(toggle());
    expect(fireEvent.keyDown(document.body, { key: "Escape", shiftKey: true })).toBe(true);
    expect(menuOpen()).toBe(true);
  });

  it("a press outside closes it, and a press inside the menu does not", () => {
    render(
      <div>
        <p data-testid="page">Page</p>
        <Navigation active="home" onChange={() => {}} />
      </div>,
    );
    fireEvent.click(toggle());
    fireEvent.pointerDown(screen.getByTestId("kbot-nav-more"));
    expect(menuOpen()).toBe(true);
    fireEvent.pointerDown(screen.getByTestId("page"));
    expect(menuOpen()).toBe(false);
  });

  it("the toggle opens and shuts the menu", () => {
    render(<Navigation active="home" onChange={() => {}} />);
    fireEvent.click(toggle());
    expect(menuOpen()).toBe(true);
    fireEvent.click(toggle());
    expect(menuOpen()).toBe(false);
  });
});

describe("a More view is marked on the toggle", () => {
  it("opens with the menu shut, the toggle current and in the tab order", () => {
    render(<Navigation active="markets" onChange={() => {}} />);
    expect(menuOpen()).toBe(false);
    expect(toggle().getAttribute("aria-current")).toBe("true");
    expect(toggle().tabIndex).toBe(0);
    fireEvent.click(toggle());
    // With the menu open, the open view takes the tab stop back.
    expect(toggle().tabIndex).toBe(-1);
    expect(
      screen.getByRole("button", { name: "Markets" }).getAttribute("aria-current"),
    ).toBe("page");
  });

  it("a primary view leaves the toggle unmarked and out of the tab order", () => {
    render(<Navigation active="settings" onChange={() => {}} />);
    expect(toggle().getAttribute("aria-current")).toBeNull();
    expect(toggle().tabIndex).toBe(-1);
  });

  it("a view reached from outside the strip closes the menu", () => {
    const { rerender } = render(<Navigation active="home" onChange={() => {}} />);
    fireEvent.click(toggle());
    expect(menuOpen()).toBe(true);
    // The palette or a link changes the view while focus is outside the nav.
    (document.activeElement as HTMLElement | null)?.blur();
    rerender(<Navigation active="operations" onChange={() => {}} />);
    expect(menuOpen()).toBe(false);
  });

  it("arrowing into the menu keeps it open while the views change", () => {
    const onChange = vi.fn();
    const { rerender } = render(<Navigation active="settings" onChange={onChange} />);
    fireEvent.click(toggle());
    toggle().focus();
    fireEvent.keyDown(toggle(), { key: "ArrowRight" });
    expect(onChange).toHaveBeenCalledWith("research");
    rerender(<Navigation active="research" onChange={onChange} />);
    expect(menuOpen()).toBe(true);
    expect(document.activeElement?.textContent).toBe("Research");
    // Arrowing back out to a primary tab closes it.
    fireEvent.keyDown(screen.getByRole("button", { name: "Research" }), { key: "ArrowLeft" });
    fireEvent.keyDown(toggle(), { key: "ArrowLeft" });
    expect(onChange).toHaveBeenLastCalledWith("settings");
    rerender(<Navigation active="settings" onChange={onChange} />);
    expect(menuOpen()).toBe(false);
  });
});

/** Enter on the focused toggle, as a browser delivers it: the key, then the click it makes. */
function pressEnterOnToggle(): void {
  toggle().focus();
  fireEvent.keyDown(toggle(), { key: "Enter" });
  fireEvent.click(toggle());
}

describe("the More menu from the keyboard", () => {
  it("Enter on the toggle opens the menu with focus on the first destination", () => {
    const onChange = vi.fn();
    render(<Navigation active="home" onChange={onChange} />);
    pressEnterOnToggle();
    expect(menuOpen()).toBe(true);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Research" }));
    // Focus enters the menu without opening a view.
    expect(onChange).not.toHaveBeenCalled();
  });

  it("with a More view open, Enter focuses that view inside the menu", () => {
    render(<Navigation active="operations" onChange={() => {}} />);
    pressEnterOnToggle();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Operations" }));
  });

  it("a pointer click opens the menu and leaves focus where it was", () => {
    render(<Navigation active="home" onChange={() => {}} />);
    toggle().focus();
    fireEvent.click(toggle());
    expect(menuOpen()).toBe(true);
    expect(document.activeElement).toBe(toggle());
  });

  it("arrows still walk the menu after Enter, and Escape inside returns focus to the toggle", () => {
    const onChange = vi.fn();
    render(<Navigation active="home" onChange={onChange} />);
    pressEnterOnToggle();
    const research = screen.getByRole("button", { name: "Research" });
    fireEvent.keyDown(research, { key: "ArrowRight" });
    expect(onChange).toHaveBeenLastCalledWith("markets");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Markets" }));
    expect(fireEvent.keyDown(document.activeElement!, { key: "Escape" })).toBe(false);
    expect(menuOpen()).toBe(false);
    expect(document.activeElement).toBe(toggle());
  });

  it("Tab or Shift+Tab off the menu closes it and leaves focus where it lands", () => {
    render(
      <div>
        <button type="button">Before</button>
        <Navigation active="home" onChange={() => {}} />
        <button type="button">After</button>
      </div>,
    );
    for (const name of ["After", "Workspace"]) {
      pressEnterOnToggle();
      const research = screen.getByRole("button", { name: "Research" });
      const landing = screen.getByRole("button", { name });
      fireEvent.focusOut(research, { relatedTarget: landing });
      landing.focus();
      expect(menuOpen()).toBe(false);
      expect(document.activeElement).toBe(landing);
      // A later Escape does nothing to focus.
      expect(fireEvent.keyDown(landing, { key: "Escape" })).toBe(true);
      expect(document.activeElement).toBe(landing);
    }
  });

  it("moving between the toggle and the menu keeps it open", () => {
    render(<Navigation active="home" onChange={() => {}} />);
    pressEnterOnToggle();
    const research = screen.getByRole("button", { name: "Research" });
    fireEvent.focusOut(research, { relatedTarget: toggle() });
    expect(menuOpen()).toBe(true);
    fireEvent.focusOut(toggle(), { relatedTarget: research });
    expect(menuOpen()).toBe(true);
  });

  it("Escape in another control shuts the menu and leaves focus and the key there", () => {
    render(
      <div>
        <input aria-label="Elsewhere" />
        <Navigation active="home" onChange={() => {}} />
      </div>,
    );
    // Opened by a click that focused nothing, then focus moved to a field.
    fireEvent.click(toggle());
    const field = screen.getByRole("textbox", { name: "Elsewhere" });
    field.focus();
    expect(menuOpen()).toBe(true);
    expect(fireEvent.keyDown(field, { key: "Escape" })).toBe(true);
    expect(menuOpen()).toBe(false);
    expect(document.activeElement).toBe(field);
  });
});

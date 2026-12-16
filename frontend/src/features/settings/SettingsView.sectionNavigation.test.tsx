import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SettingsView } from "./SettingsView";

afterEach(cleanup);

function openKeys() {
  const onNavigate = vi.fn();
  const onSectionChange = vi.fn();
  render(
    <SettingsView
      section="keys"
      onNavigate={onNavigate}
      onSectionChange={onSectionChange}
      sessionPending
    />,
  );
  return { onNavigate, onSectionChange };
}

it("offers both paper paths before an exchange key is set up", () => {
  const { onNavigate } = openKeys();
  fireEvent.click(screen.getByRole("button", { name: "Try a crypto strategy" }));
  fireEvent.click(screen.getByRole("button", { name: "Browse prediction markets" }));
  expect(onNavigate.mock.calls).toEqual([["workstation"], ["markets"]]);
});

it("moves focus through sections without replacing a form until activation", () => {
  const { onSectionChange } = openKeys();
  const keys = screen.getByTestId("settings-nav-keys");
  const safety = screen.getByTestId("settings-nav-safety");
  const about = screen.getByTestId("settings-nav-about");
  keys.focus();
  fireEvent.keyDown(keys, { key: "ArrowRight" });
  expect(document.activeElement).toBe(safety);
  fireEvent.keyDown(safety, { key: "End" });
  expect(document.activeElement).toBe(about);
  fireEvent.keyDown(about, { key: "Home" });
  expect(document.activeElement).toBe(keys);
  fireEvent.keyDown(keys, { key: "ArrowDown" });
  expect(document.activeElement).toBe(safety);
  expect(onSectionChange).not.toHaveBeenCalled();
  expect(keys.getAttribute("aria-current")).toBe("true");
  safety.click();
  expect(onSectionChange).toHaveBeenCalledWith("safety");
});

/**
 * `mountOnFirstOpen`: a read-only body stays empty until the section first
 * opens, then stays mounted. A section that starts open, by `defaultOpen`, a
 * stored open state or `forceOpen`, renders its body in the first render.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it } from "vitest";
import { DisclosureSection, type DisclosureSectionProps } from "./DisclosureSection";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

const KEY = "krellbot.test.disclosure.deferred";

function section(props: Partial<DisclosureSectionProps> = {}) {
  return (
    <DisclosureSection title="Exact values" data-testid="deferred" mountOnFirstOpen {...props}>
      <p>every digit</p>
    </DisclosureSection>
  );
}

it("leaves the body empty until the first open, then keeps the same text mounted while collapsed", () => {
  render(section());
  const body = screen.getByTestId("deferred-body");
  expect(body.childElementCount).toBe(0);
  fireEvent.click(screen.getByTestId("deferred-toggle"));
  const text = screen.getByText("every digit");
  fireEvent.click(screen.getByTestId("deferred-toggle"));
  expect(body.hidden).toBe(true);
  expect(screen.getByText("every digit")).toBe(text);
});

// The first render, before any effect runs.
it.each([
  ["defaultOpen", { defaultOpen: true }],
  ["a stored open state", { storageKey: KEY }],
  ["forceOpen", { forceOpen: true }],
])("renders the body at once when %s opens the section", (_, props) => {
  window.localStorage.setItem(KEY, "1");
  expect(renderToStaticMarkup(section(props))).toContain("every digit");
});

it("keeps a stored closed state empty until opened, and stores the open", () => {
  window.localStorage.setItem(KEY, "0");
  expect(renderToStaticMarkup(section({ storageKey: KEY, defaultOpen: true }))).not.toContain("every digit");
  render(section({ storageKey: KEY, defaultOpen: true }));
  expect(screen.getByTestId("deferred-body").childElementCount).toBe(0);
  fireEvent.click(screen.getByTestId("deferred-toggle"));
  expect(screen.getByText("every digit")).toBeDefined();
  expect(window.localStorage.getItem(KEY)).toBe("1");
});

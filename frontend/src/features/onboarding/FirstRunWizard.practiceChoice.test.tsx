import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { FirstRunWizard } from "./FirstRunWizard";

afterEach(cleanup);

it("names both local practice choices in the welcome heading before either action", () => {
  const browse = vi.fn();
  render(<FirstRunWizard onBrowseMarkets={browse} />);
  const heading = screen.getByRole("heading", { level: 1 });
  expect(heading.textContent).toMatch(/pretend trading bot/i);
  expect(heading.textContent).toMatch(/prediction markets/i);
  expect(screen.getByText(/practice locally with simulated money.*no exchange account needed/i)).toBeDefined();
  expect(screen.getByRole("button", { name: "Let’s go" }).getAttribute("aria-describedby"))
    .toBe("wizard-crypto-title wizard-crypto-intro");
  expect(screen.getByRole("button", { name: "Browse markets" })).toBeDefined();
  expect(browse).not.toHaveBeenCalled();
});

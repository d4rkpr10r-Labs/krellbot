import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForecastPanel } from "./ForecastPanel";
import { copy, examples, json, workstation } from "./forecastEstimateFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const GOOD = examples.list_after.forecasts[0];
const UNREADABLE = "Its source, input version or times could not be read.";
/** One stored value in each, damaged past what a page can show. The rest of the record is sound. */
const DAMAGED: Record<string, Record<string, unknown>> = {
  "a data time after the last date a browser can show": { as_of_ms: 8_640_000_000_000_001 },
  "a negative data time": { as_of_ms: -1 },
  "an expiry after the last date a browser can show": { expires_at_ms: 8_640_000_000_000_001 },
  "a source that is not text": { source: 7 },
  "no input version": { input_version: null },
};

it("lists every readable declaration, and says which one's evidence could not be read, whatever is damaged", async () => {
  for (const [name, change] of Object.entries(DAMAGED)) {
    const damaged = { ...copy(GOOD), market_id: "124", ...change };
    workstation({ list: () => json({ forecasts: [copy(GOOD), damaged] }) });
    render(<ForecastPanel />);
    fireEvent.click(screen.getByRole("button", { name: "Forecast evaluation" }));
    const list = (await screen.findByText(/^Declared forecasts \(2\)/, {}, { timeout: 2000 })).closest("details")!;
    const [good, bad] = within(list).getAllByRole("listitem");
    expect(good.textContent, name).toContain("Source: My list of ten comparable rulings · past-outcomes-v1/8-of-10"
      + " · as of 1970-01-01T00:16:00Z · expires 1970-01-01T01:16:00Z");
    // The damaged record keeps its contract, status and probability, and only its evidence line says what is missing.
    expect(bad.textContent, name).toContain("Polymarket · 124");
    expect(bad.textContent, name).toContain("At resolution · YES 75% · declared 1970-01-01T00:16:40.017Z · Outcome pending");
    expect(bad.textContent, name).toContain(UNREADABLE);
    expect(good.textContent, name).not.toContain(UNREADABLE);
    expect(screen.queryByRole("alert"), name).toBeNull();
    cleanup();
  }
});

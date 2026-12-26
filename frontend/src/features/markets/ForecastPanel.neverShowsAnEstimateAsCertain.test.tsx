import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForecastPanel } from "./ForecastPanel";
import { estimateProbability, inputVersion } from "./forecastEstimate";
import { copy, examples, fill, json, openEstimate, reviewed, TYPED, workstation } from "./forecastEstimateFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

/** Counts at either end, and the percentage each shows: never 0% or 100%, as the page promises. */
const ENDS: [number, number, string][] = [
  [19_998, 19_998, "99.995%"],
  [1_000_000, 1_000_000, "99.9999%"],
  [999_999, 1_000_000, "99.9998%"],
  [0, 19_998, "0.005%"],
  [0, 1_000_000, "0.0001%"],
];

it("shows an estimate near either end with enough digits that it never reads 0% or 100%", async () => {
  for (const [yes, cases, percent] of ENDS) {
    const forecast = { ...examples.preview.forecast, probability_yes: estimateProbability(yes, cases),
      input_version: inputVersion(yes, cases) };
    const listed = { forecasts: [{ ...copy(examples.list_after.forecasts[0]), ...forecast }] };
    workstation({
      preview: () => json({ forecast, sha256: examples.preview.sha256 }),
      list: (_, nth) => json(nth > 1 ? listed : examples.list_before),
    });
    render(<ForecastPanel />);
    await openEstimate();
    fill({ ...TYPED, cases: String(cases), yes: String(yes) });
    fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
    await reviewed();
    const review = within(screen.getByRole("group", { name: /^Register this forecast/ }));
    expect(review.getByText("YES probability").parentElement!.lastElementChild!.textContent)
      .toBe(`${percent}, registered as ${forecast.probability_yes}`);
    fireEvent.click(review.getByRole("button", { name: "Register forecast" }));
    await screen.findByText(/^Registered the estimate for Polymarket 123 at resolution\. It is listed/);
    const row = within(screen.getByText(/^Declared forecasts/).closest("details")!).getByRole("listitem");
    expect(row.textContent, `${yes} of ${cases}`).toContain(`At resolution · YES ${percent} · declared`);
    expect(row.textContent).not.toMatch(/YES (0|100)%/);
    cleanup();
  }
});

it("still shows a declared 0 or 1 as 0% or 100%, and a typed value too close to 1 for a float as its exact digits", async () => {
  const row = copy(examples.list_after.forecasts[0]);
  const rows = [["124", "1"], ["125", "0.0"], ["126", "0.999999999999999999"]]
    .map(([market_id, probability_yes]) => ({ ...row, market_id, probability_yes }));
  workstation({ list: () => json({ forecasts: rows }) });
  render(<ForecastPanel />);
  fireEvent.click(screen.getByRole("button", { name: "Forecast evaluation" }));
  const list = (await screen.findByText(/^Declared forecasts \(3\)/)).closest("details")!;
  expect(within(list).getAllByRole("listitem").map(item => item.textContent!.match(/YES [^·]*%/)![0]))
    .toEqual(["YES 100%", "YES 0%", "YES 99.9999999999999999%"]);
});

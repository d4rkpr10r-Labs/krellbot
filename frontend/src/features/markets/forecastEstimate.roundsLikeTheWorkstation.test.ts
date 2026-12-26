import { expect, it } from "vitest";
import { estimateProbability, inputVersion, plainSource, validCounts, validSource } from "./forecastEstimate";
// The workstation's own estimates, pinned by tests/test_forecast_estimate_page_examples.py.
import examples from "./forecastEstimateExamples.json";

it("works out every recorded estimate exactly as the workstation does, ties and extremes included", () => {
  expect(examples.probabilities.length).toBeGreaterThan(10);
  for (const [yes, cases, expected] of examples.probabilities as [number, number, string][]) {
    expect(estimateProbability(yes, cases), `${yes} of ${cases}`).toBe(expected);
  }
  expect(inputVersion(8, 10)).toBe(examples.preview.forecast.input_version);
});

it("stays strictly between 0 and 1 at every count the method accepts", () => {
  for (const [yes, cases] of [[0, 1], [1, 1], [0, 1_000_000], [1_000_000, 1_000_000]]) {
    const text = estimateProbability(yes, cases);
    expect(text).toMatch(/^0\.\d{12}$/);
    expect(text).not.toBe("0.000000000000");
  }
});

it("accepts only whole counts from 1 to 1,000,000 cases with no more YES cases than that", () => {
  expect(validCounts(0, 1) && validCounts(1_000_000, 1_000_000)).toBe(true);
  for (const [yes, cases] of [[0, 0], [2, 1], [-1, 5], [0, 1_000_001], [0.5, 2], [1, 2.5], [NaN, 3], [1, Infinity]]) {
    expect(validCounts(yes, cases), `${yes} of ${cases}`).toBe(false);
  }
});

it("sends a source as plain, printable text of up to 200 characters", () => {
  expect(plainSource("  My\tlist\u00a0of\n\nrulings  ")).toBe("My list of rulings");
  expect(validSource("My list of rulings")).toBe(true);
  // Characters, not UTF-16 units, as the workstation counts them.
  expect(validSource("🗳".repeat(200))).toBe(true);
  expect(validSource("x".repeat(201))).toBe(false);
  for (const text of ["", "bell\u0007", "right\u202eleft", "soft\u00adhyphen", "line\u2028break", "private\ue000use"]) {
    expect(validSource(text), JSON.stringify(text)).toBe(false);
  }
});

import { describe, expect, it } from "vitest";
import { cashOnScreen } from "./cashOnScreen";

describe("free cash as the screen shows it", () => {
  it("rounds the wallet's exact cash half to even to the cent", () => {
    expect(cashOnScreen("1007.1200060")).toBe("1,007.12");
    expect(cashOnScreen("674.9092118")).toBe("674.91");
    expect(cashOnScreen("0.125")).toBe("0.12");
    expect(cashOnScreen("0.135")).toBe("0.14");
    expect(cashOnScreen("1000")).toBe("1,000.00");
    expect(cashOnScreen("-117.3570248")).toBe("-117.36");
  });

  it("reads a true zero as 0.00 and nonzero cash that rounds to zero as under 0.01", () => {
    expect(cashOnScreen("0")).toBe("0.00");
    expect(cashOnScreen("0.00000")).toBe("0.00");
    expect(cashOnScreen("0.000844600")).toBe("under 0.01");
    expect(cashOnScreen("0.005")).toBe("under 0.01");
  });

  it("refuses anything that is not a plain decimal", () => {
    expect(() => cashOnScreen("1e-3")).toThrow();
  });
});

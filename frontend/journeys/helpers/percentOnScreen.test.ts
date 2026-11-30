import { describe, expect, it } from "vitest";
import { percentOnScreen } from "./percentOnScreen";

describe("a Research percentage as the screen shows it", () => {
  it("rounds the receipt's exact number half to even to two places on its digits", () => {
    expect(percentOnScreen(17.993412198450123)).toBe("17.99");
    expect(percentOnScreen(-38.645877245307396)).toBe("-38.65");
    expect(percentOnScreen(20776.405264237626)).toBe("20776.41");
    expect(percentOnScreen(0.125)).toBe("0.12");
    expect(percentOnScreen(0.135)).toBe("0.14");
    expect(percentOnScreen(2.675)).toBe("2.68");
    expect(percentOnScreen("12.5")).toBe("12.50");
  });

  it("reads exponent spellings and never shows -0.00", () => {
    expect(percentOnScreen(1e-7)).toBe("0.00");
    expect(percentOnScreen(-0.004)).toBe("0.00");
    expect(percentOnScreen(1e21)).toBe("1000000000000000000000.00");
  });
});

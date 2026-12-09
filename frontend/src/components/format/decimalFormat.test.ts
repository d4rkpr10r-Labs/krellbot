import { describe, expect, it } from "vitest";
import {
  axisDecimals,
  exactTitle,
  formatMoney,
  formatMoneyNumber,
  formatPercent,
  formatPrice,
  formatQuantity,
  formatQuoteCents,
  formatTick,
  formatWholeOrCents,
  isUnderText,
  quoteCents,
  roundHalfEven,
  tickDecimals,
} from "./decimalFormat";

describe("rounding an exact decimal string half to even", () => {
  it("rounds a tie to the even digit, like the engine's Decimal", () => {
    expect(roundHalfEven("0.125", 2)).toBe("0.12");
    expect(roundHalfEven("0.135", 2)).toBe("0.14");
    expect(roundHalfEven("2.5", 0)).toBe("2");
    expect(roundHalfEven("3.5", 0)).toBe("4");
    expect(roundHalfEven("0.1250000001", 2)).toBe("0.13");
  });

  it("works on the digits, never a float: 1.005 is a tie, not 1.00499…", () => {
    expect(roundHalfEven("1.005", 2)).toBe("1.00");
    expect(roundHalfEven("1.015", 2)).toBe("1.02");
    expect(roundHalfEven("882.6429752", 2)).toBe("882.64");
    expect(roundHalfEven("670.0054152", 2)).toBe("670.01");
  });

  it("keeps the sign of a negative and drops it when the result is zero", () => {
    expect(roundHalfEven("-117.3570248", 2)).toBe("-117.36");
    expect(roundHalfEven("-0.004", 2)).toBe("0.00");
    expect(roundHalfEven("-0.005", 2)).toBe("0.00");
    expect(roundHalfEven("-0.0051", 2)).toBe("-0.01");
  });

  it("pads short values and carries into the whole part", () => {
    expect(roundHalfEven("1000", 2)).toBe("1000.00");
    expect(roundHalfEven("9.995", 2)).toBe("10.00");
    expect(roundHalfEven("0.5", 2)).toBe("0.50");
  });

  it("keeps every digit of a huge value", () => {
    expect(roundHalfEven("123456789012345678901234567890.125", 2)).toBe("123456789012345678901234567890.12");
  });

  it("reads exponent notation the engine's Decimal can print", () => {
    expect(roundHalfEven("0E-8", 2)).toBe("0.00");
    expect(roundHalfEven("1.2345E+3", 2)).toBe("1234.50");
    expect(roundHalfEven("5E-3", 2)).toBe("0.00");
  });

  it("is null for anything that is not a decimal", () => {
    expect(roundHalfEven("", 2)).toBeNull();
    expect(roundHalfEven("abc", 2)).toBeNull();
    expect(roundHalfEven("1.2.3", 2)).toBeNull();
    expect(roundHalfEven(".", 2)).toBeNull();
    expect(roundHalfEven("NaN", 2)).toBeNull();
    expect(roundHalfEven("1e999999", 2)).toBeNull();
  });
});

describe("money in the quote's cents", () => {
  it("knows each quote's cents: two places for fiat and stablecoins, none for JPY, none known for coins", () => {
    expect(quoteCents("USD")).toBe(2);
    expect(quoteCents("USDT")).toBe(2);
    expect(quoteCents("USDC")).toBe(2);
    expect(quoteCents("EUR")).toBe(2);
    expect(quoteCents("GBP")).toBe(2);
    expect(quoteCents("CAD")).toBe(2);
    expect(quoteCents("AUD")).toBe(2);
    expect(quoteCents("JPY")).toBe(0);
    expect(quoteCents("BTC")).toBeNull();
    expect(quoteCents("ETH")).toBeNull();
  });

  it("rounds cash, P&L and fees to cents with the quote after the number", () => {
    expect(formatMoney("882.6429752", "USD")).toBe("882.64 USD");
    expect(formatMoney("-117.3570248", "USD")).toBe("-117.36 USD");
    expect(formatMoney("1007.1200060", "USDT")).toBe("1,007.12 USDT");
    expect(formatMoney("1000", "USD")).toBe("1,000.00 USD");
    expect(formatMoney("1000", "")).toBe("1,000.00");
  });

  it("reads a true zero as 0.00, and an amount under a cent as under 0.01, never a bare minus", () => {
    expect(formatMoney("0", "USD")).toBe("0.00 USD");
    expect(formatMoney("0.00000000", "USD")).toBe("0.00 USD");
    expect(formatMoney("-0", "USD")).toBe("0.00 USD");
    expect(formatMoney("0.000844600", "USD")).toBe("under 0.01 USD");
    expect(formatMoney("-0.004", "USD")).toBe("under 0.01 USD");
    expect(formatMoney("0.005", "USD")).toBe("under 0.01 USD");
    expect(formatMoney("0.0051", "USD")).toBe("0.01 USD");
  });

  it("rounds JPY to whole yen and keeps up to 8 trimmed places for a coin quote", () => {
    expect(formatMoney("1234.5", "JPY")).toBe("1,234 JPY");
    expect(formatMoney("0.4", "JPY")).toBe("under 1 JPY");
    expect(formatMoney("0.012345678912", "BTC")).toBe("0.01234568 BTC");
    expect(formatMoney("0.50000000", "ETH")).toBe("0.5 ETH");
    expect(formatMoney("2", "ETH")).toBe("2 ETH");
    expect(formatMoney("0.000000001", "BTC")).toBe("under 0.00000001 BTC");
  });

  it("is null for a value that is not a decimal", () => {
    expect(formatMoney("n/a", "USD")).toBeNull();
  });

  it("can leave the quote off for a place that names the asset already", () => {
    expect(formatMoneyNumber("10000.125", "USD")).toBe("10,000.12");
    expect(formatMoneyNumber("0.001", "USD")).toBe("under 0.01");
  });

  it("keeps Portfolio's cents: two places half to even, no quote, null for non-decimals", () => {
    expect(formatQuoteCents("3001.860006")).toBe("3,001.86");
    expect(formatQuoteCents("-540.225")).toBe("-540.22");
    expect(formatQuoteCents("-0.004")).toBe("0.00");
    expect(formatQuoteCents("unavailable")).toBeNull();
  });
});

describe("unit prices, quantities and percentages", () => {
  it("shows a price exactly as sent up to 8 places, neither padded nor trimmed", () => {
    expect(formatPrice("0.0812")).toBe("0.0812");
    expect(formatPrice("0.08120000")).toBe("0.08120000");
    expect(formatPrice("62408.91")).toBe("62408.91");
    expect(formatPrice("1634.1")).toBe("1634.1");
    expect(formatPrice("1634.10")).toBe("1634.10");
    expect(formatPrice("165.67", "USD")).toBe("165.67 USD");
    expect(formatPrice("100")).toBe("100");
    expect(formatPrice(" 3.8 ")).toBe("3.8");
    expect(formatPrice("x")).toBeNull();
  });

  it("rounds a price past 8 places half to even to 8, trailing zeros trimmed", () => {
    expect(formatPrice("0.000012345678")).toBe("0.00001235");
    expect(formatPrice("165.670000004", "USD")).toBe("165.67 USD");
    expect(formatPrice("0.123456785")).toBe("0.12345678");
    expect(formatPrice("0.123456775")).toBe("0.12345678");
    expect(formatPrice("1.5E-3")).toBe("0.0015");
  });

  it("reads a nonzero price or quantity that rounds to zero at 8 places as under 0.00000001, never 0", () => {
    expect(formatPrice("0.000000004")).toBe("under 0.00000001");
    expect(formatPrice("1e-9", "USD")).toBe("under 0.00000001 USD");
    expect(formatQuantity("0.000000004", "BTC")).toBe("under 0.00000001 BTC");
    expect(formatQuantity("-0.000000004", "BTC")).toBe("under 0.00000001 BTC");
    expect(formatQuantity("0.000000000", "BTC")).toBe("0 BTC");
    expect(formatQuantity("0.000000005")).toBe("under 0.00000001");
    expect(formatQuantity("0.000000006")).toBe("0.00000001");
    expect(isUnderText("under 0.00000001 BTC")).toBe(true);
    expect(isUnderText("0.00000001 BTC")).toBe(false);
  });

  it("shows a base quantity exactly as sent up to 8 places, and rounds a longer one", () => {
    expect(formatQuantity("2.15644000")).toBe("2.15644000");
    expect(formatQuantity("0.00540")).toBe("0.00540");
    expect(formatQuantity("26.56026")).toBe("26.56026");
    expect(formatQuantity("3.000", "SOL")).toBe("3.000 SOL");
    expect(formatQuantity("0.00000")).toBe("0.00000");
    expect(formatQuantity("62.538182660")).toBe("62.53818266");
    expect(formatQuantity("0.123456789")).toBe("0.12345679");
    expect(formatQuantity("0.100000000000000001", "ETH")).toBe("0.1 ETH");
  });

  it("shows a computed percentage with exactly two places", () => {
    expect(formatPercent(17.993412198450123)).toBe("17.99%");
    expect(formatPercent(66.66666666666666)).toBe("66.67%");
    expect(formatPercent(5)).toBe("5.00%");
    expect(formatPercent(-10.08598743856209)).toBe("-10.09%");
    expect(formatPercent("12.345")).toBe("12.34%");
    expect(formatPercent(-0.001)).toBe("0.00%");
    expect(formatPercent(1e-7)).toBe("0.00%");
    expect(formatPercent(Number.NaN)).toBeNull();
    expect(formatPercent(Number.POSITIVE_INFINITY)).toBeNull();
  });

  it("rounds an approximate amount to cents and drops .00 when the cents are zero", () => {
    expect(formatWholeOrCents("250")).toBe("250");
    expect(formatWholeOrCents("250.00")).toBe("250");
    expect(formatWholeOrCents("92.592")).toBe("92.59");
    expect(formatWholeOrCents("0.125")).toBe("0.12");
    expect(formatWholeOrCents("12.5")).toBe("12.50");
    expect(formatWholeOrCents("0.004")).toBe("under 0.01");
    expect(formatWholeOrCents("bad")).toBeNull();
  });
});

describe("the exact value behind a rounded one", () => {
  it("is offered only when the screen shows something other than the exact text", () => {
    expect(exactTitle("882.6429752", "USD", "882.64 USD")).toBe("882.6429752 USD");
    expect(exactTitle("0.000844600", "USD", "under 0.01 USD")).toBe("0.000844600 USD");
    expect(exactTitle("165.67", "USD", "165.67 USD")).toBeUndefined();
    expect(exactTitle("2.5", "", "2.50")).toBe("2.5");
    expect(exactTitle("2.5", "", null)).toBeUndefined();
  });
});

describe("chart axis labels", () => {
  it("labels ticks to the precision their step needs, no more", () => {
    // The step between ticks, shown within 1%: -0.31 / -2.78 / -5.26, not -0.3100 / -5.2566.
    expect(tickDecimals([-0.31, -2.78, -5.2566])).toBe(2);
    expect(tickDecimals([1001, 1000, 999])).toBe(0);
    expect(tickDecimals([3002, 2000, 998.65])).toBe(0);
    expect(tickDecimals([0.3, 0.2, 0.1])).toBe(1);
    expect(tickDecimals([0.004, 0.002, 0])).toBe(3);
    expect(tickDecimals([2.5, 1.25, 0])).toBe(2);
    expect(tickDecimals([62408.91, 61000, 59591.09])).toBe(0);
    expect(tickDecimals([5])).toBe(0);
    expect(tickDecimals([])).toBe(0);
  });

  it("labels a flat series at its own value's places, since its padded step is not real", () => {
    expect(axisDecimals([26.56026, 26.56026], [27.56026, 26.56026, 25.56026])).toBe(5);
    expect(axisDecimals([0], [1, 0, -1])).toBe(0);
    expect(axisDecimals([-0.31, -5.2566], [-0.31, -2.7833, -5.2566])).toBe(2);
  });

  it("never shows a negative zero", () => {
    expect(formatTick(-0.31, 0)).toBe("0");
    expect(formatTick(-5.2566, 1)).toBe("-5.3");
    expect(formatTick(-0.00001, 2)).toBe("0.00");
    expect(formatTick(Number.NaN, 2)).toBe("—");
  });
});

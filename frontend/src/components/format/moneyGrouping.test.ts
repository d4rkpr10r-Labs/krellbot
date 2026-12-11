import { describe, expect, it } from "vitest";
import {
  formatMoney,
  formatMoneyNumber,
  formatQuoteCents,
  formatWholeOrCents,
  groupThousands,
} from "./decimalFormat";

describe("grouping a decimal string's whole part", () => {
  it("puts a comma between each three whole digits and leaves every digit as it was", () => {
    expect(groupThousands("1000.00")).toBe("1,000.00");
    expect(groupThousands("1234567.891234")).toBe("1,234,567.891234");
    expect(groupThousands("999.99")).toBe("999.99");
    expect(groupThousands("100000")).toBe("100,000");
    expect(groupThousands("-1007.12")).toBe("-1,007.12");
    expect(groupThousands("0.00001234")).toBe("0.00001234");
  });

  it("keeps every digit of a value no float could hold", () => {
    expect(groupThousands("123456789012345678901234567890.12")).toBe(
      "123,456,789,012,345,678,901,234,567,890.12",
    );
  });

  it("leaves anything that is not a plain decimal untouched", () => {
    expect(groupThousands("under 0.01")).toBe("under 0.01");
    expect(groupThousands("1e5")).toBe("1e5");
    expect(groupThousands("")).toBe("");
    expect(groupThousands("n/a")).toBe("n/a");
  });

  it("drops the commas to give back the same digits", () => {
    for (const exact of ["1000.00", "1234567.891234", "-98765432.10", "12", "0.5"]) {
      expect(groupThousands(exact).replaceAll(",", "")).toBe(exact);
    }
  });

  it("groups a very long value in one pass, every group three digits", () => {
    // 200,000 digits: a look-ahead from every digit to the end would take seconds here.
    const whole = "9876543210".repeat(20_000);
    const started = performance.now();
    const grouped = groupThousands(`-${whole}.125`);
    const took = performance.now() - started;
    expect(grouped.replaceAll(",", "")).toBe(`-${whole}.125`);
    const [first, ...rest] = grouped.slice(1, -".125".length).split(",");
    expect(first.length).toBeGreaterThanOrEqual(1);
    expect(first.length).toBeLessThanOrEqual(3);
    expect(rest.every((group) => /^\d{3}$/.test(group))).toBe(true);
    expect(took).toBeLessThan(1000);
  });
});

describe("money on screen uses grouping separators", () => {
  it("groups cash, P&L and fees in the quote's cents: 1,000.00 USD, not 1000.00 USD", () => {
    expect(formatMoney("1000", "USD")).toBe("1,000.00 USD");
    expect(formatMoney("1007.1200060", "USDT")).toBe("1,007.12 USDT");
    expect(formatMoney("-1234567.891", "USD")).toBe("-1,234,567.89 USD");
    expect(formatMoney("1234.5", "JPY")).toBe("1,234 JPY");
    expect(formatMoney("1234.012345678912", "BTC")).toBe("1,234.01234568 BTC");
  });

  it("still rounds on the digits, half to even, before it groups", () => {
    expect(formatMoney("1000.005", "USD")).toBe("1,000.00 USD");
    expect(formatMoney("1000.015", "USD")).toBe("1,000.02 USD");
    expect(formatMoney("9999.995", "USD")).toBe("10,000.00 USD");
  });

  it("leaves amounts under a thousand and under a cent as they were", () => {
    expect(formatMoney("882.6429752", "USD")).toBe("882.64 USD");
    expect(formatMoney("0", "USD")).toBe("0.00 USD");
    expect(formatMoney("0.000844600", "USD")).toBe("under 0.01 USD");
  });

  it("groups the same way without the quote, in Portfolio's cents, and in an approximate amount", () => {
    expect(formatMoneyNumber("10000.125", "USD")).toBe("10,000.12");
    expect(formatQuoteCents("3001.860006")).toBe("3,001.86");
    expect(formatWholeOrCents("2500")).toBe("2,500");
    expect(formatWholeOrCents("12345.678")).toBe("12,345.68");
    expect(formatWholeOrCents("250")).toBe("250");
  });
});

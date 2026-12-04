/**
 * M14.7 / M23.4: live preflight offers kraken + coinbase; Binance stays paper-only.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { paperPairOptions } from "../paper/marketAvailability";
import { VENUES } from "../strategies/ownedStrategy";
import { LivePreflight } from "./LivePreflight";

afterEach(() => {
  cleanup();
});

describe("LivePreflight Binance honesty", () => {
  it("offers kraken and coinbase live venues and keeps Binance paper-only", () => {
    render(<LivePreflight />);
    const select = screen.getByTestId("live-preflight-account") as HTMLSelectElement;
    const values = Array.from(select.querySelectorAll("option")).map(
      (option) => (option as HTMLOptionElement).value,
    );
    expect(values).toEqual(["kraken", "coinbase"]);
    expect(values).not.toContain("binance");
    expect(values).not.toContain("gate");
    expect(values).not.toContain("pionex");
    expect(values).not.toContain("okx");
    expect(values).not.toContain("bybit");
    expect(values).not.toContain("kucoin");
    expect(values).not.toContain("ourbit");
    expect(values).not.toContain("toobit");
    expect(values).not.toContain("xt");
    expect(values).not.toContain("mexc");
    expect(values).not.toContain("deepcoin");
    expect(values).not.toContain("lbank");
    expect(values).not.toContain("bitget");
    expect(values).not.toContain("htx");
    expect(values).not.toContain("btcc");
    expect(values).not.toContain("cryptocom");
    const table = screen.getByTestId("live-preflight-paper-only-venues");
    expect(table.tagName).toBe("TABLE");
    for (const venue of ["kraken", "coinbase"]) {
      const row = screen.getByTestId(`live-preflight-venue-${venue}`);
      expect(row.textContent).toMatch(/Qualified for live trading/);
      expect(row.textContent).toMatch(/stay off while this release is paper-only/);
    }
    const paperOnly = [
      ["binance", "Binance", "BTCUSDT"],
      ["gate", "Gate", "BTC-USDT"],
      ["pionex", "Pionex", "BTC-USDT"],
      ["okx", "OKX", "BTC-USDT"],
      ["bybit", "Bybit", "BTCUSDT"],
      ["kucoin", "KuCoin", "BTC-USDT"],
      ["ourbit", "Ourbit", "BTCUSDT"],
      ["toobit", "Toobit", "BTCUSDT"],
      ["xt", "XT", "BTCUSDT"],
      ["mexc", "MEXC", "BTCUSDT"],
      ["deepcoin", "Deepcoin", "BTC-USDT"],
      ["lbank", "LBank", "BTC-USDT"],
      ["bitget", "Bitget", "BTCUSDT"],
      ["htx", "HTX", "BTCUSDT"],
      ["btcc", "BTCC", "BTCUSDT"],
      ["cryptocom", "Crypto.com", "BTC-USDT"],
      ["binanceus", "Binance.US", "BTCUSD"],
      ["phemex", "Phemex", "BTCUSDT"],
      ["bingx", "BingX", "BTC-USDT"],
      ["coinex", "CoinEx", "BTCUSDT"],
      ["bitmart", "BitMart", "BTC-USDT"],
      ["weex", "WEEX", "BTCUSDT"],
    ] as const;
    for (const [venue, name, pair] of paperOnly) {
      const row = screen.getByTestId(`live-preflight-venue-${venue}`);
      expect(row.querySelector("th")?.textContent).toBe(name);
      expect(row.textContent).toMatch(/Paper only: not qualified for live trading/);
      expect(row.textContent).not.toMatch(/Qualified for live/);
      expect(row.querySelector(`[title="Pack pair: ${pair}"]`)).not.toBeNull();
    }
    expect(table.querySelectorAll("tbody tr")).toHaveLength(2 + paperOnly.length);
  });

  it("lists every venue a pack may name, so the table is never a partial list", () => {
    render(<LivePreflight />);
    const table = screen.getByTestId("live-preflight-paper-only-venues");
    const rows = Array.from(table.querySelectorAll("tbody tr")).map((row) =>
      (row.getAttribute("data-testid") ?? "").replace("live-preflight-venue-", ""),
    );
    expect([...rows].sort()).toEqual([...VENUES].sort());
  });

  it("names a pair a pack can use on each venue, labelled as the pack pair", () => {
    render(<LivePreflight />);
    const table = screen.getByTestId("live-preflight-paper-only-venues");
    for (const row of Array.from(table.querySelectorAll("tbody tr"))) {
      const venue = (row.getAttribute("data-testid") ?? "").replace("live-preflight-venue-", "");
      const titled = row.querySelector("[title]");
      const title = titled?.getAttribute("title") ?? "";
      expect(title).toMatch(/^Pack pair: /);
      expect(title).not.toMatch(/symbol/i);
      expect(paperPairOptions(venue)).toContain(title.replace("Pack pair: ", ""));
    }
  });
});

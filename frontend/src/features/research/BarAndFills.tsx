import { useMemo, type JSX } from "react";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { formatPrice } from "../../components/format/decimalFormat";
import { humanPair } from "../../components/format/marketName";
import { KRAKEN_BTC_USD_VENUE_SYMBOL } from "../../markets/krakenBtcUsd";
import type { FillLeg } from "./client";

type Row = { bar_ts?: unknown; input?: { ts_ms?: unknown; open?: unknown; close?: unknown } };

type Props = {
  receipt: Record<string, unknown>;
  trace: readonly Row[];
  /** The selected row's position in `trace`. */
  index: number;
  /** The fills filed under the row's time, or null while unknown. */
  legs: FillLeg[] | null;
  loading: boolean;
  /** The decision's stop line with every digit (`describeBarDecision`, exact). */
  stop?: string;
};

// The quotes `read_market` in application/research_portfolio.py reads a
// bare symbol by (`_USD_QUOTES`; the rarer ones need a three-letter base, so
// XBTUSD is never XB/TUSD), and Kraken's legacy codes (`_KRAKEN_LEGACY_CODES`).
const USD_QUOTES = ["PYUSD", "RLUSD", "FDUSD", "TUSD", "BUSD", "USDT", "USDC", "USD"];
const COMMON_QUOTES = ["USD", "USDT", "USDC"];
const KRAKEN_LEGACY_CODES = [
  "XETC", "XETH", "XLTC", "XMLN", "XREP", "XXBT", "XXDG", "XXLM", "XXMR", "XXRP", "XZEC",
  "ZAUD", "ZCAD", "ZEUR", "ZGBP", "ZJPY", "ZUSD",
];

/**
 * The pair's base and quote, or none. A pair with a separator, and the app's
 * pinned Kraken BTC/USD symbol, name theirs. A bare symbol names them only
 * when exactly one USD-family quote fits and no Kraken legacy code does:
 * ETHTUSD (ETHT/USD or ETH/TUSD), SHIBUSD and XETHZUSD read unknown.
 */
export function units({ pair, venue }: Record<string, unknown>): string[] {
  if (typeof pair !== "string") return [];
  const named = humanPair({ pair, venue: typeof venue === "string" ? venue : "" });
  if (named === null) return [];
  if (/[-/_]/.test(pair) || (venue === "kraken" && pair === KRAKEN_BTC_USD_VENUE_SYMBOL)) return named.split("/");
  const symbol = pair.toUpperCase();
  const fits = (code: string, base: number) => symbol.endsWith(code) && symbol.length - code.length >= base;
  const quotes = USD_QUOTES.filter(quote => fits(quote, COMMON_QUOTES.includes(quote) ? 2 : 3));
  return quotes.length === 1 && !KRAKEN_LEGACY_CODES.some(code => fits(code, 2)) ? named.split("/") : [];
}

// The shared decimal parser only validates. The text is every digit the
// result sent, even where the summary above rounds.
function amount(value: unknown, unit?: string): string {
  if (typeof value !== "number" && typeof value !== "string") return "unknown";
  const text = String(value);
  return formatPrice(text) === null ? "unknown" : text + " " + (unit ?? "(unit unknown)");
}

/**
 * The selected bar's exact values, behind a closed disclosure. Nothing below
 * is formatted until the panel is first opened (ADR 1129).
 */
export function BarAndFills(props: Props): JSX.Element {
  return (
    <DisclosureSection bare mountOnFirstOpen title="Inspect bar and fills" className="kbot-research__inspect">
      <Inspection {...props} />
    </DisclosureSection>
  );
}

function Inspection({ receipt, trace, index, legs, loading, stop }: Props): JSX.Element {
  const { bar_ts: stamp, input } = trace[index];
  const [base, quote] = units(receipt);
  // The stop's value leads its line; a bar with none says "none".
  const stopValue = stop?.match(/^Stop price: (\S+) \(/)?.[1];
  const timed = typeof stamp === "number" && Number.isFinite(stamp);
  const date = typeof stamp === "number" && Number.isSafeInteger(stamp) ? new Date(stamp) : null;
  const iso = date && Number.isFinite(date.getTime()) ? date.toISOString() : null;
  // A candle stamped with another time is not this bar's.
  const candle = input?.ts_ms === undefined || input.ts_ms === stamp ? input : undefined;
  // Fills are filed by time. When rows share one, as the chart's
  // `placeFills` rules, no leg can be tied to this row.
  const shared = useMemo(
    () => timed && trace.some((row, at) => at !== index && row.bar_ts === stamp),
    [trace, index, stamp, timed],
  );

  return (
    <>
      <dl>
        <dt>Bar start (UTC)</dt>
        <dd>{iso ? <time dateTime={iso}>{iso}</time> : "unknown"}</dd>
        <dt>Open</dt><dd>{amount(candle?.open, quote)}</dd>
        <dt>Close</dt><dd>{amount(candle?.close, quote)}</dd>
        {stopValue === undefined || stopValue === "none" ? null : (
          <><dt>Stop</dt><dd>{amount(stopValue, quote)}</dd></>
        )}
      </dl>
      {!timed ? (
        <p>This row has no time, so the run's fills cannot be matched to it.</p>
      ) : legs === null ? (
        <p>{loading ? "Reading this run's fills…" : "This run's fills are unavailable, so no exact fill is shown."}</p>
      ) : shared ? (
        <p>Another row in this trace has the same time, so the run's fills cannot say which row they belong to.</p>
      ) : legs.length === 0 ? (
        <p>No fill is recorded on this bar.</p>
      ) : legs.map((leg, order) => (
        <dl key={order}>
          <dt>Simulated fill {order + 1}</dt>
          <dd>{leg.side}{leg.is_stop ? " · stop" : ""}</dd>
          <dt>Quantity</dt><dd>{amount(leg.qty, base)}</dd>
          <dt>Fill price</dt><dd>{amount(leg.price, quote)}</dd>
          <dt>Fee</dt><dd>{amount(leg.fee, quote)}</dd>
        </dl>
      ))}
      <p>
        Each fill is listed on the bar the run recorded it on, which can be later than the bar whose rule fired.
        The record does not link a fill to a rule.
      </p>
    </>
  );
}

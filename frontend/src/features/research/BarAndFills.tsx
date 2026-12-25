import { useMemo, type JSX } from "react";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { formatPrice } from "../../components/format/decimalFormat";
import { humanPair } from "../../components/format/marketName";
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
};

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

function Inspection({ receipt, trace, index, legs, loading }: Props): JSX.Element {
  const { bar_ts: stamp, input } = trace[index];
  const { pair, venue } = receipt;
  // A compact symbol with an unrecognized suffix does not prove a unit.
  const market = typeof pair === "string" && /[-/_]|(?:USDT|USDC|USD)$/.test(pair)
    ? humanPair({ pair, venue: typeof venue === "string" ? venue : "" })
    : null;
  const [base, quote] = market?.split("/") ?? [];
  const date = typeof stamp === "number" && Number.isSafeInteger(stamp) ? new Date(stamp) : null;
  const iso = date && Number.isFinite(date.getTime()) ? date.toISOString() : null;
  // A candle stamped with another time is not this bar's.
  const candle = input?.ts_ms === undefined || input.ts_ms === stamp ? input : undefined;
  // Fills are filed by time. When rows share one, as the chart's
  // `placeFills` rules, no leg can be tied to this row.
  const shared = useMemo(
    () => typeof stamp === "number" && trace.some((row, at) => at !== index && row.bar_ts === stamp),
    [trace, index, stamp],
  );

  return (
    <>
      <dl>
        <dt>Bar start (UTC)</dt>
        <dd>{iso ? <time dateTime={iso}>{iso}</time> : "unknown"}</dd>
        <dt>Open</dt><dd>{amount(candle?.open, quote)}</dd>
        <dt>Close</dt><dd>{amount(candle?.close, quote)}</dd>
      </dl>
      {legs === null ? (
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

import type { JSX } from "react";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { formatPrice } from "../../components/format/decimalFormat";
import { humanPair } from "../../components/format/marketName";
import type { FillLeg } from "./client";

type Props = {
  receipt: Record<string, unknown>;
  stamp: unknown;
  input?: { ts_ms?: unknown; open?: unknown; close?: unknown };
  legs: FillLeg[] | null;
  loading: boolean;
  preciseStop?: string;
};

// Use the shared decimal parser for validation only. The text includes
// every digit sent by the simulator, even when the summary rounds to cents.
function amount(value: unknown, unit?: string): string {
  if (typeof value !== "number" && typeof value !== "string") return "unknown";
  const text = String(value);
  return formatPrice(text) === null ? "unknown" : text + " " + (unit ?? "(unit unknown)");
}

export function BarAndFills(props: Props): JSX.Element {
  return (
    <DisclosureSection bare mountOnFirstOpen title="Inspect bar and fills" className="kbot-research__inspect">
      <Inspection {...props} />
    </DisclosureSection>
  );
}

function Inspection({ receipt, stamp, input, legs, loading, preciseStop }: Props): JSX.Element {
  const { pair, venue } = receipt;
  // A compact symbol with an unrecognized suffix does not prove a unit.
  const market = typeof pair === "string" && /[-/_]|(?:USDT|USDC|USD)$/.test(pair)
    ? humanPair({ pair, venue: typeof venue === "string" ? venue : "" })
    : null;
  const [base, quote] = market?.split("/") ?? [];
  const date = typeof stamp === "number" && Number.isSafeInteger(stamp) ? new Date(stamp) : null;
  const iso = date && Number.isFinite(date.getTime()) ? date.toISOString() : null;
  const candle = input?.ts_ms === undefined || input.ts_ms === stamp ? input : undefined;

  return (
    <>
      <dl>
        <dt>Bar start (UTC)</dt>
        <dd>{iso ? <time dateTime={iso}>{iso}</time> : "unknown"}</dd>
        <dt>Open</dt><dd>{amount(candle?.open, quote)}</dd>
        <dt>Close</dt><dd>{amount(candle?.close, quote)}</dd>
      </dl>
      {preciseStop && <p>{preciseStop}</p>}
      {legs === null ? (
        <p>{loading ? "Reading fills…" : "Fills unavailable."}</p>
      ) : legs.length === 0 ? (
        <p>No simulated fills on this bar.</p>
      ) : legs.map((leg, index) => (
        <dl key={index}>
          <dt>Simulated fill {index + 1}</dt>
          <dd>{leg.side}{leg.is_stop ? " · stop" : ""}</dd>
          <dt>Quantity</dt><dd>{amount(leg.qty, base)}</dd>
          <dt>Fill price</dt><dd>{amount(leg.price, quote)}</dd>
          <dt>Fee</dt><dd>{amount(leg.fee, quote)}</dd>
        </dl>
      ))}
    </>
  );
}

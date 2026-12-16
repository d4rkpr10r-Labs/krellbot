import { useEffect, useRef, useState } from "react";
import { DepthFill } from "../paper/DepthFill";
import type { FillLeg } from "./client";

type Evidence = {
  job_id?: string;
  run_id: string;
  receipt_sha256: string;
  original: FillLeg;
  venue: string;
  pair: string;
  base: string;
  quote: string;
  bar_ts: number;
  other_legs: number;
};
type Study = Evidence & (
  | { status: "unknown"; reason: "missing" | "gap" | "stale" | "stop_timing" }
  | {
      status: "filled" | "partial" | "unfilled";
      sequence: number;
      age_ms: number;
      fee_bps: number;
      fee: string;
      filled: string;
      remaining: string;
      unused: string;
      study_sha256: string;
      book_sha256: string;
      truncated: boolean;
    }
);

const reasons = {
  missing: "No book was recorded for this market by the bar open.",
  gap: "The latest observation reports a gap. Earlier depth cannot fill this order.",
  stale: "The most recent book was over 15 seconds old.",
  stop_timing: "A candle does not establish when the stop fired.",
};

export function RecordedDepth({jobId, stamp, leg}: {jobId:string; stamp:number; leg:FillLeg}) {
  const [result, setResult] = useState<Study | "loading" | "unknown" | null>(null);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  async function check() {
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    setResult("loading");
    try {
      const url = "/api/v1/jobs/" + encodeURIComponent(jobId) + "/recorded-depth/" + stamp;
      const response = await fetch(url, {signal:controller.signal, cache:"no-store"});
      if (!response.ok) throw new Error();
      const s: Study = await response.json();
      const sha = (v: string) => /^[a-f0-9]{64}$/.test(v);
      const amount = (value: string) => typeof value === "string" && /^\d+(?:\.\d+)?$/.test(value);
      if ((s.job_id !== undefined && s.job_id !== jobId) || !["kraken","coinbase"].includes(s.venue) || !s.pair || !s.base || !s.quote ||
          !Number.isSafeInteger(s.other_legs) || s.other_legs < 0 || !sha(s.run_id) || !sha(s.receipt_sha256) || s.bar_ts !== stamp ||
          s.original.side !== leg.side || s.original.qty !== leg.qty || s.original.price !== leg.price ||
          s.original.fee !== leg.fee || s.original.is_stop !== leg.is_stop ||
          (s.status === "unknown" ? !Object.hasOwn(reasons, s.reason) :
            !sha(s.book_sha256) || !sha(s.study_sha256) || !Number.isSafeInteger(s.age_ms) ||
            !Number.isSafeInteger(s.sequence) || s.sequence < 1 || !Number.isInteger(s.fee_bps) ||
            ![s.fee, s.filled, s.remaining, s.unused].every(amount) || s.age_ms < 0 || s.age_ms > 15000 ||
            !["filled", "partial", "unfilled"].includes(s.status))) throw new Error();
      if (!controller.signal.aborted) setResult(s);
    } catch {
      if (!controller.signal.aborted) setResult("unknown");
    }
  }

  if (leg.is_stop) return <p>Recorded depth unknown. {reasons.stop_timing}</p>;
  return <section aria-label="Recorded depth comparison" style={{overflowWrap:"anywhere"}}>
    <p>Could the recorded book cover this {leg.side}? Check only the first fill at the bar open.
      The comparison leaves cash and later decisions unchanged.</p>
    <button type="button" className="kbot-research__action" disabled={result === "loading"} onClick={check}>
      Check recorded depth
    </button>
    <div role="status">
      {result === "loading" && "Reading local depth…"}
      {result === "unknown" && "Depth unknown. This run needs matching fill and model records."}
      {result && typeof result === "object" && <>
        <p>{result.venue} · {result.pair} · Requested {leg.qty} {result.base}</p>
        {result.status === "unknown" ? <p>Depth unknown. {reasons[result.reason]}</p> : <>
          <p>{result.filled} {result.base} filled · {result.remaining} {result.base} unfilled · {result.unused} {result.base} unused on the opposing side.</p>
          <p>Book {result.sequence} · {result.age_ms} ms old at the open. {result.truncated ? "Captured levels only." : ""}
            {" "}Fees {result.fee} {result.quote} at {result.fee_bps} bps. Book prices replace assumed slippage.</p>
          <details><summary>Depth evidence</summary>
            <p>Original receipt <code>{result.receipt_sha256}</code></p>
            <p>Book <code>{result.book_sha256}</code></p>
            <p>Comparison <code>{result.study_sha256}</code></p>
          </details>
        </>}
        {result.other_legs > 0 && <p>The same-bar stop is excluded. {reasons.stop_timing}</p>}
      </>}
    </div>
    {result && typeof result === "object" && result.status !== "unknown" && result.job_id === jobId &&
      <DepthFill key={result.study_sha256} item={{
        venue:result.venue, pair:result.pair,
        recent:[{sequence:result.sequence, observed_ms:stamp-result.age_ms, gap:null}],
        research:{
          job_id:jobId, bar_ts:stamp, original:leg, fee_bps:result.fee_bps,
          base:result.base, quote:result.quote, book_sha256:result.book_sha256,
          study_sha256:result.study_sha256, receipt_sha256:result.receipt_sha256, run_id:result.run_id,
        },
      }} />}
  </section>;
}

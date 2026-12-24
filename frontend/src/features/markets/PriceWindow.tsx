import { useLayoutEffect, useRef, useState } from "react";
import { getCsrf } from "../../session";
import { readJson, TooLarge } from "./client";

type Coverage = {
  first_ms: number | null; last_ms: number | null; sources: string[]; complete: boolean;
  gaps: { start_ts: number; end_ts: number; reason: string }[];
};
type Request = { market_id: string; start_ts: number; end_ts: number; period_minutes: number };
export type Preview = Request & {
  sha256: string; bytes: number; trade_count: number; candle_count: number;
  aligned_trades: number; unmatched_trades: number; outside_trades: number; gap_count: number;
  origin: string; realism: "prices_only"; coverage: { candles: Coverage; trades: Coverage };
  uncovered_ms?: [number, number][];
};

const path = (market: string) => "/api/v1/markets/prediction/" + encodeURIComponent(market) + "/history-window";
const timestamp = (ms: number) => Number.isSafeInteger(ms) && Math.abs(ms) <= 8.64e15;
const when = (ms: number | null) => ms === null || !timestamp(ms) ? "unknown" : new Date(ms).toISOString();
const plural = (count: number, word: string) => count + " " + word + (count === 1 ? "" : "s");
const UNVERIFIED = "Could not verify this window.";

/** Never throws: a reply of any other shape is simply not a verified window. */
function checked(reply: unknown, input: Request): reply is Preview {
  try {
    const result = reply as Preview;
    return result.market_id === input.market_id && result.start_ts === input.start_ts &&
      result.end_ts === input.end_ts && result.period_minutes === input.period_minutes &&
      /^[a-f0-9]{64}$/.test(result.sha256) && result.realism === "prices_only" &&
      ["Public", "Fixture"].includes(result.origin) && result.bytes > 0 &&
      [result.bytes, result.trade_count, result.candle_count, result.aligned_trades, result.unmatched_trades,
        result.outside_trades, result.gap_count].every(v => Number.isSafeInteger(v) && v >= 0) &&
      result.aligned_trades + result.unmatched_trades === result.trade_count &&
      [result.coverage.trades, result.coverage.candles].every(c =>
        typeof c.complete === "boolean" && Array.isArray(c.sources) && c.sources.every(v => typeof v === "string") &&
        Array.isArray(c.gaps) && c.gaps.every(g => typeof g.reason === "string" && timestamp(g.start_ts * 1000) && timestamp(g.end_ts * 1000))) &&
      (result.uncovered_ms ?? []).length === result.gap_count &&
      (result.uncovered_ms ?? []).every(pair => Array.isArray(pair) && pair.length === 2 && pair.every(timestamp));
  } catch {
    return false;
  }
}

export async function previewWindow(input: Request, signal: AbortSignal) {
  const query = new URLSearchParams({
    start_ts: String(input.start_ts), end_ts: String(input.end_ts), period_minutes: String(input.period_minutes),
  });
  let summary: unknown;
  try {
    summary = await readJson<unknown>(path(input.market_id) + "?" + query, signal);
  } catch (cause) {
    if (cause instanceof TooLarge) throw new Error("This window is larger than 4 MiB. Choose a shorter range or a longer candle interval.");
    if (cause instanceof SyntaxError) throw new Error(UNVERIFIED);
    throw cause;
  }
  if (!checked(summary, input)) throw new Error(UNVERIFIED);
  return summary;
}

export function PriceWindow({ preview: p, saving }: { preview: Preview; saving: (active: boolean) => void }) {
  const [status, setStatus] = useState<"ready" | "busy" | "saved" | "failed">("ready");
  const link = useRef<HTMLAnchorElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  // Keep keyboard users in place: the link replaces the button after an import, and a failed import
  // gives the button back. Confirming again is safe, because the server never rewrites a saved window.
  useLayoutEffect(() => {
    if (status === "saved") link.current?.focus();
    if (status === "failed") button.current?.focus();
  }, [status]);
  const endpoint = path(p.market_id);
  async function save() {
    saving(true);
    setStatus("busy");
    try {
      const response = await fetch(endpoint, {
        method: "POST", credentials: "same-origin", cache: "no-store", redirect: "error",
        headers: { "X-Krellbot-CSRF": getCsrf(), "Content-Type": "application/json" },
        body: JSON.stringify({ sha256: p.sha256 }),
      });
      if (!response.ok) throw new Error();
      const result: unknown = await response.json();
      if (!checked(result, p) || result.sha256 !== p.sha256 || result.bytes !== p.bytes) throw new Error();
      setStatus("saved");
    } catch { setStatus("failed"); }
    finally { saving(false); }
  }
  return <section className="market-result" aria-label="Data window preview">
    <h3>{p.market_id} · {p.origin} · {plural(p.bytes, "byte")}</h3>
    <p>Prices only. Trades and candles cannot establish available depth, order fills or queue position.</p>
    <p>{when(p.start_ts * 1000)} to {when(p.end_ts * 1000)} · {p.period_minutes}-minute candles</p>
    <p>{plural(p.candle_count, "candle")} · {plural(p.trade_count, "trade")} · {p.aligned_trades} matched to a candle · {p.unmatched_trades} unmatched</p>
    {p.outside_trades > 0 && <p>{plural(p.outside_trades, "trade")} at the start time or after the end time {p.outside_trades === 1 ? "is" : "are"} kept in the file but not counted.</p>}
    <p>A trade at a candle's closing time belongs to that candle. Missing candles are never filled in.</p>
    <p>{plural(p.gap_count, "interval")} without a candle</p>
    {(p.uncovered_ms ?? []).length > 0 && <details><summary>Intervals without a candle</summary>
      {p.uncovered_ms?.map(([a, b]) => <p key={a}>{when(a)} to {when(b)}</p>)}
    </details>}
    {(["candles", "trades"] as const).map(resource => {
      const c = p.coverage[resource];
      return <div key={resource}>
        <p>{resource} · {c.sources.join(", ")} · {c.complete ? "All pages read" : "Some pages missing"}</p>
        <p>{when(c.first_ms)} to {when(c.last_ms)}</p>
        {!!c.gaps.length && <details><summary>Provider coverage notes ({c.gaps.length})</summary>
          {c.gaps.map((gap, i) => <p key={i}>{when(gap.start_ts * 1000)} to {when(gap.end_ts * 1000)} · {gap.reason}</p>)}
        </details>}
      </div>;
    })}
    <p>SHA-256 <code>{p.sha256}</code></p>
    {status === "failed" && <p role="alert">Could not confirm the import. Try again, or preview the window again if this keeps happening.</p>}
    {status === "saved" ? <>
      <p role="status">Saved locally in prediction-windows. Keep the SHA-256 to identify this window.</p>
      <a ref={link} href={endpoint + "/" + p.sha256} download>Download imported window</a>
    </> : <button ref={button} type="button" disabled={status === "busy"} onClick={() => void save()}>
      {status === "busy" ? "Importing…" : "Import this window"}
    </button>}
  </section>;
}

type Observation = { captured_at_ms: number; book?: unknown };
export function RecordingCoverage({ raw, frames }: { raw: string; frames: Observation[] }) {
  let gaps = 0;
  let ordered = true;
  for (let i = 1; i < frames.length; i++) {
    const delta = frames[i].captured_at_ms - frames[i - 1].captured_at_ms;
    if (delta <= 0) ordered = false;
    if (delta > 60000) gaps++;
  }
  const books = frames.filter(f => f.book && typeof f.book === "object" && !Array.isArray(f.book)).length;
  return <section className="market-note" aria-label="Recording preview">
    <p>Recording preview · {new TextEncoder().encode(raw).byteLength} bytes · {ordered ?
      gaps + (gaps === 1 ? " gap" : " gaps") + " over 60 seconds" : "time order unverified"}</p>
    <p>{books} of {plural(frames.length, "observation")} {books === 1 || frames.length === 1 ? "has" : "have"} an
      order book. Book identity, fees and available size are checked during replay. Missing quotes cannot
      establish a fill.</p>
  </section>;
}

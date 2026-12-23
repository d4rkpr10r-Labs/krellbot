import { useEffect, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";
import { PROVIDERS } from "./client";
import type { ReplayEvidence } from "./ReplayEvidence";

const labels = {
  data: "Data", timing: "Timing", gate: "Gate or decision", fill: "Fill", cost: "Cost",
  settlement: "Settlement", unmatched: "Unmatched",
};
type Category = keyof typeof labels;
type Dimension = Exclude<Category, "unmatched">;
// The API lists a difference's categories in this order.
const categories = Object.keys(labels) as Category[];
const DECIMAL = /^-?[0-9]+([.][0-9]+)?$/;
type Decision = {
  provider: "kalshi" | "polymarket"; market_id: string; event: string; pack_revision: string; at_ms: number;
  native_sha256?: string | null; status: string; reason: string; intent?: string | null; quantity?: string | null;
  price?: string | null; filled?: string | null; fee?: string | null; cash_change?: string | null; payout?: string | null;
};
type Difference = {index: number; categories: Category[]; paper: Decision | null; replay: Decision | null};
type Report = {
  version: 1; run_id: string; paper_count: number; replay_count: number; total: number;
  same: number; counts: Record<Category, number>; first_difference: Difference | null;
  first_divergence: Record<Dimension, number | null>; first_unknown: number | null;
};
type Rerun = {
  index: number; scenario_sha256: string;
  event: {status: string; reason: string; pack_revision: string; order?: {filled: string}};
  balance: {cash: string; fees: string; realized_pnl: string};
};

const words = (value: string) => value.replaceAll("_", " ");

function firstIndex(data: Report, key: Category) {
  return key === "unmatched" ? data.first_unknown : data.first_divergence?.[key];
}

function validSide(decision: Decision | null) {
  return decision === null || (decision && ["kalshi", "polymarket"].includes(decision.provider) &&
    [decision.market_id, decision.event, decision.status, decision.reason]
      .every(value => typeof value === "string" && value.length > 0) &&
    typeof decision.pack_revision === "string" && /^[0-9a-f]{64}$/.test(decision.pack_revision) &&
    Number.isSafeInteger(decision.at_ms) && decision.at_ms >= 0 && decision.at_ms <= 253402300799999 &&
    [decision.native_sha256, decision.intent, decision.quantity, decision.price, decision.filled, decision.fee,
      decision.cash_change, decision.payout].every(value => value == null || typeof value === "string"));
}

function validReport(data: Report, effectivePack: string) {
  if (data?.version !== 1 || typeof data.run_id !== "string" || !data.run_id.trim() ||
    ![data.total, data.paper_count, data.replay_count, data.same].every(n => Number.isSafeInteger(n) && n >= 0) ||
    data.replay_count < 1 || data.replay_count > 100 || data.total !== Math.max(data.paper_count, data.replay_count) ||
    data.same > Math.min(data.paper_count, data.replay_count)) return false;
  const differences = data.total - data.same;
  const counts = categories.map(key => data.counts?.[key]);
  if (counts.some(n => !Number.isSafeInteger(n) || n < 0 || n > differences) ||
    counts.reduce((sum, n) => sum + n, 0) < differences ||
    data.counts.unmatched < Math.abs(data.paper_count - data.replay_count)) return false;
  // A category has a first index exactly when it has a difference.
  for (const key of categories) {
    const at = firstIndex(data, key);
    if (data.counts[key] === 0 ? at !== null
      : !(typeof at === "number" && Number.isSafeInteger(at) && at >= 0 && at < data.total)) return false;
  }
  const first = data.first_difference;
  if (differences === 0) return first === null;
  const start = Math.min(...categories.flatMap(key => firstIndex(data, key) ?? []));
  return !!first && first.index === start && first.index <= data.same &&
    Array.isArray(first.categories) && first.categories.every(key => typeof key === "string") &&
    first.categories.join() === categories.filter(key => firstIndex(data, key) === start).join() &&
    validSide(first.paper) && validSide(first.replay) &&
    (first.paper == null || first.index < data.paper_count) &&
    (first.replay == null || first.index < data.replay_count && first.replay.pack_revision === effectivePack) &&
    (!!first.paper && !!first.replay || first.categories.includes("unmatched"));
}

function validRerun(data: Rerun, index: number, evidence: ReplayEvidence) {
  return data?.index === index && data.scenario_sha256 === evidence.scenario_sha256 &&
    data.event?.pack_revision === evidence.effective_pack_sha256 &&
    [data.event.status, data.event.reason].every(value => typeof value === "string" && value.length > 0) &&
    (!data.event.order || typeof data.event.order.filled === "string" && DECIMAL.test(data.event.order.filled)) &&
    [data.balance?.cash, data.balance?.fees, data.balance?.realized_pnl].every(value =>
      typeof value === "string" && DECIMAL.test(value));
}

/** A category count can miss differences in checks without evidence on both sides. */
function share(report: Report, key: Category) {
  if (key !== "unmatched" && report.paper_count === 0) return "Unknown";
  const at = firstIndex(report, key);
  return (key !== "unmatched" && report.counts.unmatched > 0 ? "At least " : "") +
    report.counts[key] + " of " + report.total + (at == null ? "" : " · first at " + at);
}

function Side({title, decision}: {title: string; decision: Decision | null}) {
  if (!decision) return <p>{title} evidence unavailable at this index.</p>;
  const at = new Date(decision.at_ms).toISOString();
  return <div>
    <h5>{title} · {words(decision.status)}</h5>
    <p>{words(decision.reason)} · {PROVIDERS[decision.provider]} · {decision.market_id} · {decision.event}</p>
    <p><time dateTime={at}>{at}</time> · pack <code>{decision.pack_revision}</code></p>
    {decision.native_sha256 && <p>Outcome token SHA-256 <code>{decision.native_sha256}</code></p>}
    {decision.intent && <p>{words(decision.intent)} · {decision.quantity} at {decision.price}</p>}
    {decision.filled && <p>Filled {decision.filled} · fee {decision.fee} · cash change {decision.cash_change}</p>}
    {decision.status === "settled" && decision.payout && <p>Settlement payout {decision.payout}</p>}
  </div>;
}

export function EventDifference({evidence, recording, strategy}: {
  evidence: ReplayEvidence; recording: string; strategy: object;
}) {
  const [report, setReport] = useState<Report | null>(null);
  const [readAt, setReadAt] = useState(0);
  const [rerun, setRerun] = useState<Rerun | null>(null);
  const [index, setIndex] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const rerunText = useRef<HTMLParagraphElement>(null);
  useEffect(() => () => request.current?.abort(), []);
  // The pressed button is disabled while busy. Move focus to what it produced.
  useEffect(() => { heading.current?.focus(); }, [report]);
  useEffect(() => { rerunText.current?.focus(); }, [rerun]);

  async function inspect(selected?: number) {
    if (request.current) return;
    const ctl = new AbortController();
    request.current = ctl;
    setBusy(true);
    setError("");
    setRerun(null);
    if (selected === undefined) setReport(null);
    try {
      const options = JSON.stringify({strategy, recording_sha256: evidence.recording_sha256,
        comparison: {scenario_sha256: evidence.scenario_sha256, rerun_index: selected}});
      const response = await fetch("/api/v1/prediction-replay", {
        method: "POST", signal: ctl.signal, credentials: "same-origin", redirect: "error",
        headers: {"Content-Type":"application/json", "X-Krellbot-CSRF":getCsrf()},
        body: '{"recording":' + recording + "," + options.slice(1),
      });
      const data = await response.json().catch(() => null);
      if (ctl.signal.aborted) return;
      if (!response.ok) throw new Error(data?.error?.message || ([401, 403].includes(response.status)
        ? "Reconnect to the workstation and try again." : "Comparison unavailable."));
      if (selected !== undefined) {
        if (!validRerun(data, selected, evidence))
          throw new Error("Rerun evidence unavailable.");
        setRerun(data);
      } else {
        if (!validReport(data, evidence.effective_pack_sha256))
          throw new Error("Comparison evidence unavailable.");
        setReport(data);
        setReadAt(Date.now());
        setIndex(data.first_difference?.replay ? data.first_difference.index : 0);
      }
    } catch (e) {
      if (!ctl.signal.aborted) setError(e instanceof Error ? e.message : "Comparison unavailable.");
    } finally {
      request.current = null;
      if (!ctl.signal.aborted) setBusy(false);
    }
  }
  const first = report?.first_difference;
  const read = plainTime(readAt);
  return <section className="market-compare" aria-label="Paper and replay comparison">
    <button type="button" disabled={busy} onClick={() => void inspect()}>Why different?</button>
    {busy && <p role="status">Checking recorded decisions locally…</p>}
    {error && <p role="alert">{error}</p>}
    {report && <>
      <h4 ref={heading} tabIndex={-1}>{first ? "First difference at index " + first.index : "All recorded decisions agree"}</h4>
      <p>Run {report.run_id} · {report.paper_count} paper checks read <time dateTime={read.iso ?? undefined}>{read.text}</time> ·
        {" "}{report.replay_count} replay checks · {report.same} equal.</p>
      {first && <>
        <p>Observed differences · {first.categories.map(key => labels[key]).join(" · ")}</p>
        <div className="market-compare-sides">
          <Side title="Paper" decision={first.paper} />
          <Side title="Replay" decision={first.replay} />
        </div>
      </>}
      <dl className="market-facts">{categories.map(key => <div key={key}>
        <dt>{labels[key]}</dt><dd>{share(report, key)}</dd>
      </div>)}</dl>
      <p className="market-note">Checks are paired in their original order from index zero. Differences can overlap.
        Missing evidence or a different pack or market counts as unmatched. Other categories cannot be compared
        without evidence on both sides. Timing includes the check and book timestamps. Compare again to include
        newer paper checks.</p>
      <div className="market-controls">
        <label>Replay index <select value={index} disabled={busy} onChange={event => {
          setIndex(Number(event.target.value)); setRerun(null); setError("");
        }}>{Array.from({length:report.replay_count}, (_, i) => <option key={i} value={i}>{i}</option>)}</select></label>
        <button type="button" disabled={busy} onClick={() => void inspect(index)}>Rerun decision {index}</button>
      </div>
      <p className="market-note">Rebuilds earlier checks in a separate simulated account and stops at the selected decision.</p>
      {rerun && <p role="status" ref={rerunText} tabIndex={-1}>Local rerun at index {rerun.index} · {words(rerun.event.status)} · {words(rerun.event.reason)}
        {rerun.event.order && " · filled " + rerun.event.order.filled} · cash {rerun.balance.cash} · fees {rerun.balance.fees} · realized P&amp;L {rerun.balance.realized_pnl}</p>}
    </>}
  </section>;
}

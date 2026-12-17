import { useEffect, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { useSnapshot } from "../markets/useSnapshot";
import { conditionSentence, explainPack } from "../strategies/explainPack";
import { DecisionMarkers, type DecisionMarker } from "./DecisionMarkers";
import { RerunDecision, type ReplayReference } from "./RerunDecision";
import { JournalRefusals, RefusalInspector, type Refusals } from "./RefusalInspector";
import { ScheduledDecisions, type Schedule } from "./ScheduledDecisions";
import { SynchronizedModes, type HistoricalBar } from "./SynchronizedModes";
import "./ReplayComparePanel.signal.css";

type Market = { venue: string; pair: string; pack: string };
type Link = { index: number; stamp: number; fingerprint: string };
type Request = { start: "first" | number; link?: Link; identity?: string };
type Tag = { index: number; bar_ts: number };
type Fill = { kind: string; qty: string | null; price: string | null; bar_ts?: number };
type Side = { signal: string; action: string | null; position: string | null; fill: Fill | null };
type Bar = {
  markers?: DecisionMarker[];
  backtest?: HistoricalBar | null;
  bar_ts: number;
  class: string;
  reason: string;
  side: "paper" | "replay" | null;
  gate: { text: string; code: string } | null;
  paper: null | Side & {
    stops: Array<Fill & { trigger: string | null; trigger_bar_ts: number | null }>;
    modeled_px: string | null;
    journal_ms: number | null;
    reconcile_blocked: boolean | null;
  };
  replay: null | Side & { stop: Fill | null };
  attribution: Record<string, string>;
  input: Record<string, string> | null;
};
type Answer = {
  schema_version: string; status: string; mode: string;
  venue: string; pair: string; pack_id: string;
  unavailable?: { message: string; code?: string };
  scheduled?: Schedule;
  journal_refusals?: Refusals & { version: string; unknown: number };
  window: { from_bar_ms: number; to_bar_ms: number };
  replay: ReplayReference;
  research_run: { run_id: string; same_dataset: boolean } | null;
  comparison: {
    version: string;
    run_sha256?: string;
    refusals?: Refusals;
    first_divergence: Tag | null; first_unknown: Tag | null;
    rules: Record<string, unknown>;
    attribution: { coverage: { status: string; unobserved_rows: number; missing_both: number } };
    page: { start: number; next: number | null; previous: number | null };
  };
  model_differences: Array<{ id: string; paper: string; backtest: string }>;
  counts: Record<string, number>;
  bar_count: number;
  bars: Bar[];
};
const labels: Record<string, string> = {
  match: "Same decision", signal_gated: "A gate held the signal", signal_without_fill: "Signal without a fill",
  bar_missing: "Missing bar", decision_differs: "Decisions differ", unknown: "Unknown",
};
const sections = ["Journal", "Rule", "Trigger", "Fill"];

function clearLink(prefix: string) {
  if (window.location.hash.startsWith("#" + prefix)) {
    window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
  }
}

function when(stamp?: number | null) {
  return stamp ? plainTime(stamp).text : "unknown";
}

function fillText(fill: Fill | null | undefined) {
  if (!fill) return "No recorded market order fill";
  return [fill.kind ?? "stop", fill.qty ?? "unknown quantity", "at", fill.price ?? "unknown price",
    fill.bar_ts ? "on " + when(fill.bar_ts) : ""].join(" ");
}

function displayEvidence(bar: Bar) {
  // Duplicate or unreadable ticks can retain the first signal even though no action is verified.
  const paper = bar.paper?.action == null ? null : bar.paper;
  return {
    ...bar,
    journal: bar.paper && { stamp: bar.paper.journal_ms },
    paper,
    markers: paper ? bar.markers : bar.markers?.filter(marker => marker.source !== "paper"),
    gate: paper || bar.side === "replay" ? bar.gate : null,
  };
}

function Evidence({ bar, anchor, rules }: {
  bar: ReturnType<typeof displayEvidence>; anchor: string; rules: Answer["comparison"]["rules"];
}) {
  const { paper, replay, gate } = bar;
  const explain = explainPack(JSON.stringify(rules), null);
  return <>
    <nav aria-label="Inspect evidence">{sections.map(part => <a key={part} href={"#" + anchor + part}>{part}</a>)}</nav>
    <section id={anchor + "Journal"} tabIndex={-1}>
      <h5>Journal</h5>
      {bar.journal ? <>
        <p>Paper tick · {when(bar.journal.stamp)} · Signal {paper?.signal ?? "unknown"} · Position {paper?.position ?? "unknown"}
          {" "}· Action {paper?.action ?? "unknown"}</p>
        <p>Reconciliation hold · {paper?.reconcile_blocked == null ? "unknown" : paper.reconcile_blocked ? "yes" : "no"}</p>
      </> : <p>Journal tick unavailable.</p>}
      {gate && <p>{gate.code.replaceAll("_", " ")} · {gate.text}</p>}
    </section>
    <section id={anchor + "Rule"} tabIndex={-1}>
      <h5>Rule</h5>
      <p>Enter · {conditionSentence(explain.entry)}</p>
      <p>Exit · {conditionSentence(explain.exit)}</p>
      <p>Stop · {explain.stop.text}</p>
      {explain.indicators.map(item => <p key={item.name}>{item.name} · {item.text}</p>)}
    </section>
    <section id={anchor + "Trigger"} tabIndex={-1}>
      <h5>Trigger</h5>
      {bar.input && replay ? <>
        <p>Replay candle · {Object.entries(bar.input).map(([key, value]) => key + " " + value).join(" · ")}</p>
        <p>Replay signal {replay.signal} · Position {replay.position ?? "unknown"} · Action {replay.action ?? "unknown"}</p>
      </> : <p>Replay candle unavailable.</p>}
      {paper?.stops.map((stop, i) => <p key={i}>
        Paper stop trigger {stop.trigger ?? "unknown"} · Trigger bar {when(stop.trigger_bar_ts)}
      </p>)}
    </section>
    <section id={anchor + "Fill"} tabIndex={-1}>
      <h5>Fill</h5>
      <p>Paper reference · {paper?.modeled_px ?? "unknown"}</p>
      <p>Paper · {paper ? fillText(paper.fill) : "unknown"}</p>
      {paper?.stops.map((stop, i) => <p key={i}>Paper · {fillText(stop)}</p>)}
      <p>Replay · {replay ? fillText(replay.fill) : "unknown"}</p>
      {replay?.stop && <p>Replay · {fillText(replay.stop)}</p>}
    </section>
  </>;
}

const cannotVerify = "Cannot verify this comparison. Refresh the run and try again.";

function Window({ market, request, open, prefix }: {
  market: Market; request: Request; open: (request: Request) => void; prefix: string;
}) {
  const query = new URLSearchParams({
    venue: market.venue, pair: market.pair, start: String(request.start), limit: "25",
  });
  const response = useSnapshot<Answer>("/api/v1/paper/replay-compare?" + query, 0);
  const [selected, select] = useState<number | null>(null);
  const link = request.link;
  useEffect(() => {
    if (!response.loading && link) document.getElementById(window.location.hash.slice(1))?.focus();
  }, [response.loading, link]);
  if (response.loading) return <p role="status">Comparing the full interval…</p>;
  if ("error" in response) return <p role="alert">Comparison unavailable. {response.error}</p>;
  const data = response.value;
  if (data?.schema_version !== "1" || data.mode !== "paper" || data.pack_id !== market.pack ||
      data.venue !== market.venue || data.pair !== market.pair) return <p role="alert">{cannotVerify}</p>;
  if (data.status === "unavailable" && data.unavailable?.code === "scheduled_paper_only") {
    if (link) return <p role="alert">{cannotVerify}</p>;
    return <ScheduledDecisions report={data.scheduled} expected={request.identity} start={request.start}
      open={(start, identity) => open({start,identity})} />;
  }
  if (data.status === "unavailable") return <>
    <p role="status">Unavailable · {data.unavailable?.message ?? "Unknown reason"}</p>
    {!link && !request.identity && data.unavailable?.code === "no_covering_dataset" && data.journal_refusals &&
      <JournalRefusals data={data.journal_refusals} />}
  </>;
  const info = data.comparison;
  if (data.status !== "compared" || info?.version !== "1" || !info.attribution?.coverage ||
      !info.page || !info.rules || !Array.isArray(data.bars) || !data.bars.length ||
      !data.replay?.pack_sha256 || !data.replay.data_manifest_sha256) return <p role="alert">{cannotVerify}</p>;
  if (info.run_sha256 !== undefined &&
      (typeof info.run_sha256 !== "string" || !/^[0-9a-f]{64}$/.test(info.run_sha256))) {
    return <p role="alert">{cannotVerify}</p>;
  }
  const identity = JSON.stringify([info.run_sha256, data.replay.pack_sha256, data.replay.data_manifest_sha256, data.window, data.bar_count]);
  const { page, first_divergence: first, first_unknown: unknown } = info;
  const focus = request.start === "first" ? first?.index ?? unknown?.index : undefined;
  const index = selected ?? link?.index ?? focus ?? page.start;
  const current = data.bars[index - page.start];
  const fingerprint = data.replay.pack_sha256 + "-" + data.replay.data_manifest_sha256 +
    (info.run_sha256 ? "-" + info.run_sha256 : "");
  if ((request.identity && identity !== request.identity) || !current || data.bars.some(row => !row) ||
      (link && selected === null && (link.stamp !== current.bar_ts || link.fingerprint !== fingerprint))) {
    return <p role="alert">The evidence changed. Close and reopen the comparison.</p>;
  }
  const bars = data.bars.map(displayEvidence);
  const bar = bars[index - page.start];
  const coverage = info.attribution.coverage;
  const blockers = bar.markers?.filter(m =>
    m.kind === "refusal" && m.at_ms === bar.bar_ts && m.input_index === index);
  const move = (start: number | "first") => {
    clearLink(prefix);
    if (start === request.start) select(null);
    else open({ start, identity });
  };
  const anchor = prefix + index + "-" + bar.bar_ts + "-" + fingerprint + "-";
  return <section className="kbot-replay-compare" aria-label="Paper and replay">
    <h3>Paper and replay</h3>
    <p>Both are simulations. {data.counts.match} matching decisions across {data.bar_count} bars.
      {" "}Prices and sizes can differ even when decisions agree.</p>
    {coverage.status !== "observed" && <p>Coverage unknown · {coverage.unobserved_rows} bars with incomplete
      evidence · {coverage.missing_both} intervals missing on both sides.</p>}
    <p>{first ? "First difference at index " + first.index : "No observed decision difference."}
      {unknown ? " First unknown at index " + unknown.index + "." : ""}</p>
    <div className="kbot-paper-status__actions">
      {first && <button type="button" onClick={() => move("first")}>First difference</button>}
      {unknown && <button type="button" onClick={() => move(unknown.index)}>First unknown</button>}
      {page.previous !== null && <button type="button" onClick={() => move(page.previous!)}>Earlier bars</button>}
      {page.next !== null && <button type="button" onClick={() => move(page.next!)}>Later bars</button>}
    </div>
    {info.refusals && <RefusalInspector data={info.refusals} open={input => {
      if (input < page.start || input >= page.start + data.bars.length) move(input);
      else { clearLink(prefix); select(input); }
    }} />}
    <SynchronizedModes bars={bars} start={page.start} active={index}
      open={input => { clearLink(prefix); select(input); }} />
    <DecisionMarkers bars={bars} start={page.start} active={index} open={input => {
      if (input < page.start || input >= page.start + data.bars.length) move(input);
      else { clearLink(prefix); select(input); }
    }} />
    <label>Inspect bar
      <select value={index} onChange={event => { clearLink(prefix); select(Number(event.target.value)); }}>
        {data.bars.map((row, offset) => <option key={row.bar_ts} value={page.start + offset}>
          {page.start + offset} · {when(row.bar_ts)} · {labels[row.class] ?? "Unknown"}
        </option>)}
      </select>
    </label>
    <h4 aria-live="polite">Bar {index} · {labels[bar.class] ?? "Unknown"}</h4>
    <p>{bar.reason ?? "Reason unknown."}</p>
    {!!blockers?.length && <section aria-label="Selected blockers">
      {blockers.map(m => <div key={m.source + m.action}>
        <strong>{m.source === "paper" ? "Paper" : "Replay"} · <code>{m.action}</code></strong>
        <p>{info.refusals?.rules[m.action] ?? "Rule unknown."}</p>
      </div>)}
    </section>}
    <dl>{Object.entries(bar.attribution).map(([key, value]) =>
      <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{value.replaceAll("_", " ")}</dd></div>)}</dl>
    {bar.replay && <RerunDecision market={market} stamp={bar.bar_ts} replay={data.replay} />}
    <Evidence bar={bar} anchor={anchor} rules={info.rules} />
    <details>
      <summary>All counts and model differences</summary>
      {Object.entries(data.counts).map(([name, count]) => <p key={name}>{labels[name] ?? name} · {count}</p>)}
      <p>Research run · {data.research_run?.run_id ?? "unavailable"}
        {data.research_run && !data.research_run.same_dataset ? " · different data" : ""}</p>
      <p>Pack · <code>{data.replay.pack_sha256}</code></p>
      <p>Data · <code>{data.replay.data_manifest_sha256}</code></p>
      {data.model_differences.map(model => <section key={model.id}>
        <h5>{model.id.replaceAll("_", " ")}</h5>
        <p>Paper · {model.paper}</p><p>Replay · {model.backtest}</p>
      </section>)}
    </details>
  </section>;
}

export function ReplayComparePanel(market: Market) {
  const prefix = "paper-" + market.venue + "-" + market.pair + "-";
  function fromHash(): Request | null {
    if (!window.location.hash.startsWith("#" + prefix)) return null;
    const parts = /^(\d{1,10})-(\d{1,15})-([a-f0-9]{64}-[a-f0-9]{64}(?:-[a-f0-9]{64})?)-(Journal|Rule|Trigger|Fill)$/.exec(window.location.hash.slice(prefix.length + 1));
    if (!parts) return null;
    const index = Number(parts[1]);
    return { start: index, link: { index, stamp: Number(parts[2]), fingerprint: parts[3] } };
  }
  const [navigation, increment] = useState(0);
  const [request, setRequest] = useState<Request | null>(fromHash);
  useEffect(() => {
    const back = () => {
      const link = fromHash();
      if (link && !document.getElementById(window.location.hash.slice(1))) {
        // A history traversal can stay on this page but target a different bar.
        // Clear local selection so the target digest is checked again.
        increment(value => value + 1);
        setRequest(link);
      }
    };
    window.addEventListener("hashchange", back);
    return () => window.removeEventListener("hashchange", back);
  }, [prefix]);
  return <div>
    <button type="button" className="kbot-paper-status__action" aria-expanded={request !== null}
      onClick={() => { clearLink(prefix); setRequest(request ? null : { start: "first" }); }}>Why different?</button>
    {request && <Window key={navigation + "-" + request.start} market={market} request={request} open={setRequest} prefix={prefix} />}
  </div>;
}

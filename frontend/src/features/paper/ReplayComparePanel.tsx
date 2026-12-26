import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { useSnapshot } from "../markets/useSnapshot";
import { conditionSentence, explainPack } from "../strategies/explainPack";
import { DecisionMarkers, type DecisionMarker } from "./DecisionMarkers";
import {
  ALL_HELD, evidenceOf, heldParams, JournalRefusals, journalEvidenceOf, journalWithheld, reason, RefusalInspector,
  type Held,
} from "./RefusalInspector";
import { RerunDecision, type ReplayReference } from "./RerunDecision";
import { ScheduledDecisions } from "./ScheduledDecisions";
import { SynchronizedModes, type BacktestBar, type BacktestLane } from "./SynchronizedModes";
import "./ReplayComparePanel.signal.css";

type Market = { venue: string; pair: string; pack: string };
type Link = { index: number; stamp: number; fingerprint: string };
// `focus`: the person moved to this page, so focus follows to what it shows.
type Request = { start: "first" | number; link?: Link; identity?: string; focus?: boolean };
type Tag = { index: number; bar_ts: number };
type Fill = { kind: string; qty: string | null; price: string | null; bar_ts?: number };
// Two ticks on one bar, or one whose quantities cannot be read, send no signal, position or action.
type Side = { signal: string | null; action: string | null; position: string | null; fill: Fill | null };
type Bar = {
  markers?: DecisionMarker[];
  backtest?: BacktestBar | null;
  bar_ts: number;
  class: string;
  reason: string;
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
  venue: string; pair: string; pack_id: string; label: string;
  unavailable?: { message: string; code?: string };
  scheduled?: unknown;
  journal_refusals?: unknown;
  journal_withheld?: unknown;
  window: { from_bar_ms: number; to_bar_ms: number };
  replay: ReplayReference;
  research_run: { run_id: string; same_dataset: boolean } | null;
  comparison: {
    version: string;
    run_sha256?: unknown;
    first_divergence: Tag | null; first_unknown: Tag | null;
    rules: Record<string, unknown>;
    attribution: {
      coverage: { status: string; unobserved_rows: number; missing_both: number; first_missing_both_ms: number | null };
    };
    page: { start: number; next: number | null; previous: number | null };
    backtest?: BacktestLane;
    refusals?: unknown;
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

// The link this document has already opened or followed. A later mount (after Stop
// and a new arm, or a re-read) leaves it closed. A reload or history traversal opens it.
let followed: string | null = null;
if (typeof window !== "undefined") window.addEventListener("popstate", () => { followed = null; });

function clearLink(prefix: string) {
  if (window.location.hash.startsWith("#" + prefix)) {
    window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
  }
}

const plural = (count: number, noun: string) => count + " " + noun + (count === 1 ? "" : "s");

function when(stamp?: number | null) {
  return stamp ? plainTime(stamp).text : "unknown";
}

function fillText(fill: Fill | null | undefined) {
  if (!fill) return "No recorded market order fill";
  return [fill.kind ?? "stop", fill.qty ?? "unknown quantity", "at", fill.price ?? "unknown price",
    fill.bar_ts ? "on " + when(fill.bar_ts) : ""].join(" ");
}

function Evidence({ bar, anchor, rules }: { bar: Bar; anchor: string; rules: Answer["comparison"]["rules"] }) {
  const { paper, replay, gate } = bar;
  // The hold each side recorded on this bar, as its refusal markers read: also on a bar that a different signal
  // or position decides, which names no gate. They say what the gate says, so it shows only without them.
  const holds = bar.markers?.filter(marker => marker.kind === "refusal") ?? [];
  const explain = explainPack(JSON.stringify(rules), null);
  return <>
    <nav aria-label="Inspect evidence">{sections.map(part => <a key={part} href={"#" + anchor + part}>{part}</a>)}</nav>
    <section id={anchor + "Journal"} tabIndex={-1}>
      <h5>Journal</h5>
      {paper ? <>
        <p>Paper tick · {when(paper.journal_ms)} · Signal {paper.signal ?? "unknown"}
          {" "}· Position {paper.position ?? "unknown"} · Action {paper.action ?? "unknown"}</p>
        <p>Reconciliation hold · {paper.reconcile_blocked == null ? "unknown" : paper.reconcile_blocked ? "yes" : "no"}</p>
      </> : <p>Journal tick unavailable.</p>}
      {holds.length ? holds.map((held, i) => <p key={i}>
        {held.source === "paper" ? "Paper" : "Replay"} hold · {reason(held.action)} · {held.text ?? "Rule unknown."}
      </p>) : gate && <p>{gate.code.replaceAll("_", " ")} · {gate.text}</p>}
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
      {/* Only a tick whose action is known can show that it recorded no market order fill. */}
      <p>Paper · {paper?.action != null ? fillText(paper.fill) : "unknown"}</p>
      {paper?.stops.map((stop, i) => <p key={i}>Paper · {fillText(stop)}</p>)}
      <p>Replay · {replay ? fillText(replay.fill) : "unknown"}</p>
      {replay?.stop && <p>Replay · {fillText(replay.stop)}</p>}
    </section>
  </>;
}

const cannotVerify = "Cannot verify this comparison. Refresh the run and try again.";

function Window({ market, request, open, prefix, announce, held, change }: {
  market: Market; request: Request; open: (request: Request) => void; prefix: string;
  announce: (text: string) => void; held: Held; change: (held: Held) => void;
}) {
  // The blocked decisions this page's read lists: those the panel keeps, as they were when it opened.
  const [asked] = useState(held.query);
  const query = new URLSearchParams({
    venue: market.venue, pair: market.pair, start: String(request.start), limit: "25", ...heldParams(asked),
  });
  const response = useSnapshot<Answer>("/api/v1/paper/replay-compare?" + query, 0);
  const [selected, select] = useState<number | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const notice = useRef<HTMLParagraphElement>(null);
  // A block opened on this page: focus follows to its bar's evidence, above the list.
  const reveal = useRef(false);
  useLayoutEffect(() => {
    if (reveal.current) { reveal.current = false; heading.current?.focus(); }
  }, [selected]);
  const link = request.link;
  useLayoutEffect(() => {
    if (response.loading) return;
    if (link || request.focus) {
      // The pressed control is gone once a new page mounts: move focus in the same step, to the
      // linked evidence, the bar, or the reason it cannot be shown. Focus reads it out.
      const target = link ? document.getElementById(window.location.hash.slice(1)) : null;
      (target ?? heading.current ?? notice.current)?.focus();
    } else if (notice.current?.getAttribute("role") !== "alert") {
      // Focus stays on Why different?. A new live region is silent, so the panel's speaks. An alert speaks itself.
      announce((heading.current ?? notice.current)?.textContent ?? "");
    }
  }, [response.loading, link, request.focus]);
  const say = (role: "alert" | undefined, text: string) => <p role={role} ref={notice} tabIndex={-1}>{text}</p>;
  if (response.loading) return <p role="status">Comparing the full interval…</p>;
  if ("error" in response) return say("alert", "Comparison unavailable. " + response.error);
  const data = response.value;
  if (data?.schema_version !== "1" || data.mode !== "paper" || data.pack_id !== market.pack ||
      data.venue !== market.venue || data.pair !== market.pair) return say("alert", cannotVerify);
  if (data.status === "unavailable" && data.unavailable?.code === "scheduled_plan" && !link) {
    // A recurring-buy plan is not replayed: its own receipts say what it did on each bar.
    return <ScheduledDecisions served={data.scheduled} message={data.unavailable.message} notice={notice}
      market={market} announce={announce} read={view => "/api/v1/paper/replay-compare?" + new URLSearchParams({
        venue: market.venue, pair: market.pair, start: String(view.start), limit: "25",
        ...(view.code ? { refusal_code: view.code } : {}),
      })} />;
  }
  if (data.status === "unavailable") {
    const unavailable = say(undefined, "Unavailable · " + (data.unavailable?.message ?? "Unknown reason"));
    // Without candles no replay runs, so Why different? lists the blocks paper's own journal recorded instead. Only
    // its own read shows them: a comparison's link or page never opens as that list.
    if (link || request.identity || data.unavailable?.code !== "no_covering_dataset") return unavailable;
    // A locked holdout hides the list, and the answer says only why.
    const withheld = journalWithheld(data.journal_withheld);
    if (withheld) return <>{unavailable}<p>{withheld}</p></>;
    if (data.journal_refusals === undefined) return unavailable;
    return <>
      {unavailable}
      <JournalRefusals served={data.journal_refusals} asked={asked} held={held} change={change} market={market}
        identity={journalEvidenceOf(data)} announce={announce}
        read={blocks => "/api/v1/paper/replay-compare?" + new URLSearchParams({
          venue: market.venue, pair: market.pair, start: "0", limit: "1", ...heldParams(blocks),
        })} />
    </>;
  }
  const info = data.comparison;
  if (data.status !== "compared" || typeof data.label !== "string" || info?.version !== "1" ||
      !info.attribution?.coverage || !info.page || !info.rules || !Array.isArray(data.bars) || (!data.bars.length && !link) ||
      !data.replay?.pack_sha256 || !data.replay.data_manifest_sha256) return say("alert", cannotVerify);
  // Which run the answer reads. An answer from a build before run digests has none.
  const run = info.run_sha256;
  if (run !== undefined && (typeof run !== "string" || !/^[0-9a-f]{64}$/.test(run))) return say("alert", cannotVerify);
  const identity = evidenceOf(data);
  const { page, first_divergence: first, first_unknown: unknown } = info;
  const focus = request.start === "first" ? first?.index ?? unknown?.index : undefined;
  const index = selected ?? link?.index ?? focus ?? page.start;
  const bar = data.bars[index - page.start];
  const fingerprint = data.replay.pack_sha256 + "-" + data.replay.data_manifest_sha256 + (run ? "-" + run : "");
  if ((request.identity && identity !== request.identity) || !bar ||
      (link && selected === null && (link.stamp !== bar.bar_ts || link.fingerprint !== fingerprint))) {
    return say("alert", "The evidence changed. Close and reopen the comparison.");
  }
  const coverage = info.attribution.coverage;
  // An unknown bar, or a due bar neither side has, before the first difference
  // could hide an earlier one: those bars are not agreement.
  const unseen = !!first && ((!!unknown && unknown.index < first.index) ||
    (typeof coverage.first_missing_both_ms === "number" && coverage.first_missing_both_ms < first.bar_ts));
  const move = (start: number | "first") => {
    clearLink(prefix);
    announce("");
    if (start === request.start) select(null);
    else open({ start, identity, focus: true });
  };
  const anchor = prefix + index + "-" + bar.bar_ts + "-" + fingerprint + "-";
  return <section className="kbot-replay-compare" aria-label="Paper and replay">
    <h3>Paper and replay</h3>
    <p>{data.label} {data.counts.match} matching decisions across {data.bar_count} bars.
      {" "}Prices and sizes can differ even when decisions agree.</p>
    {coverage.status !== "observed" && <p>Coverage unknown · {plural(coverage.unobserved_rows, "bar")} with incomplete
      evidence · {plural(coverage.missing_both, "due bar")} missing on both sides.</p>}
    <p>{!first ? "No observed decision difference." : unseen
      ? "First observed difference at index " + first.index + ". Evidence before it is incomplete, so an earlier "
        + "difference cannot be ruled out."
      : "First difference at index " + first.index + "."}
      {unknown ? " First unknown at index " + unknown.index + "." : ""}
      {first || unknown ? " Indexes count from zero." : ""}</p>
    <div className="kbot-paper-status__actions">
      {first && <button type="button" onClick={() => move("first")}>
        {unseen ? "First observed difference" : "First difference"}</button>}
      {unknown && <button type="button" onClick={() => move(unknown.index)}>First unknown</button>}
      {page.previous !== null && <button type="button" onClick={() => move(page.previous!)}>Earlier bars</button>}
      {page.next !== null && <button type="button" onClick={() => move(page.next!)}>Later bars</button>}
    </div>
    <DecisionMarkers bars={data.bars} start={page.start} active={index} open={input => {
      // A bar on this page is selected like the bar list does; one off it opens a page that starts there.
      if (input < page.start || input >= page.start + data.bars.length) move(input);
      else { clearLink(prefix); announce(""); select(input); }
    }} />
    <SynchronizedModes bars={data.bars} start={page.start} active={index} lane={info.backtest} open={input => {
      // The shared cursor selects a bar on this page as the bar list does.
      clearLink(prefix); announce(""); select(input);
    }} />
    <label>Inspect bar
      <select value={index} onChange={event => { clearLink(prefix); announce(""); select(Number(event.target.value)); }}>
        {data.bars.map((row, offset) => <option key={row.bar_ts} value={page.start + offset}>
          {page.start + offset} · {when(row.bar_ts)} · {labels[row.class] ?? "Unknown"}
        </option>)}
      </select>
    </label>
    <h4 ref={heading} tabIndex={-1} aria-live="polite">Bar {index} · {labels[bar.class] ?? "Unknown"}</h4>
    <p>{bar.reason ?? "Reason unknown."}</p>
    <dl>{Object.entries(bar.attribution).map(([key, value]) =>
      <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{value.replaceAll("_", " ")}</dd></div>)}</dl>
    <Evidence bar={bar} anchor={anchor} rules={info.rules} />
    {bar.replay && <RerunDecision key={JSON.stringify([market, identity, bar.bar_ts])} market={market}
      replay={data.replay} bars={data.bars} start={page.start} index={index} stamp={bar.bar_ts} announce={announce} />}
    {info.refusals !== undefined && <RefusalInspector served={info.refusals} asked={asked} held={held} change={change}
      read={blocks => "/api/v1/paper/replay-compare?" + new URLSearchParams({
        venue: market.venue, pair: market.pair, start: String(page.start), limit: "1", ...heldParams(blocks),
      })}
      market={market} identity={identity} barCount={data.bar_count} labels={labels} announce={announce} open={input => {
        // A block's bar opens like a marker's, and focus follows to its evidence above the list.
        if (input < page.start || input >= page.start + data.bars.length) move(input);
        else if (input === index) { clearLink(prefix); announce(""); heading.current?.focus(); }
        else { clearLink(prefix); announce(""); reveal.current = true; select(input); }
      }} />}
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
    // A link made before run digests names no run, so it never matches an answer that names one.
    const parts = /^(\d{1,10})-(\d{1,15})-([a-f0-9]{64}-[a-f0-9]{64}(?:-[a-f0-9]{64})?)-(Journal|Rule|Trigger|Fill)$/
      .exec(window.location.hash.slice(prefix.length + 1));
    if (!parts) return null;
    const index = Number(parts[1]);
    return { start: index, link: { index, stamp: Number(parts[2]), fingerprint: parts[3] } };
  }
  const [navigation, increment] = useState(0);
  const [request, setRequest] = useState<Request | null>(() => (window.location.hash === followed ? null : fromHash()));
  const [said, setSaid] = useState("");
  // The blocked-decision list's filters, page and disclosure, kept across the comparison's pages until it closes.
  const [held, setHeld] = useState<Held>(ALL_HELD);
  useEffect(() => {
    if (request?.link) followed = window.location.hash;
    else if (request === null && window.location.hash === followed) clearLink(prefix);
  }, [request, prefix]);
  useEffect(() => {
    const back = () => {
      followed = window.location.hash;
      const link = fromHash();
      if (link && !document.getElementById(window.location.hash.slice(1))) {
        setSaid("");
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
      onClick={() => { clearLink(prefix); setSaid(""); setHeld(ALL_HELD); setRequest(request ? null : { start: "first" }); }}>Why different?</button>
    {request && <p role="status" className="kbot-replay-compare__said">{said}</p>}
    {request && <Window key={navigation + "-" + request.start} market={market} request={request} open={setRequest}
      prefix={prefix} announce={setSaid} held={held} change={setHeld} />}
  </div>;
}

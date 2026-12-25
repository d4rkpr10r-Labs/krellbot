import { useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { useSnapshot } from "../markets/useSnapshot";
import { reason, Utc } from "./RefusalInspector";

/** Which bars the list shows: "" keeps every reason. `start` counts those bars; "first" centres on the first block. */
export type ScheduleView = { code: string; start: "first" | number };
export const ALL_BARS: ScheduleView = { code: "", start: "first" };

type ScheduledBar = {
  index: number; bar_ts: number; outcome: string; code: string; text: string;
  bought: string | null; sold: string | null; stop_sold: string | null; spent: string | null;
  allocated: string | null; cap: string | null; missed_slots: number | null; limit_expires_ms: number | null;
};
/** What a recurring-buy plan did on each bar the run evaluated, from its own receipts (`scheduled`). */
type Schedule = {
  version: string; label: string; evidence: string; bar_count: number; counts: Record<string, number>;
  codes: Record<string, number>; filter: { code: string | null }; matching: number;
  first_blocked: { index: number; bar_ts: number; code: string } | null;
  page: { start: number; limit: number; previous: number | null; next: number | null };
  bars: ScheduledBar[];
  journal: { lines: number; files: number };
};
type Market = { venue: string; pair: string; pack: string };
type Answer = {
  schema_version?: string; mode?: string; status?: string; venue?: string; pair?: string; pack_id?: string;
  unavailable?: { code?: string }; scheduled?: unknown;
};
// After a change the person made, what the next list does: take focus (a page it replaced) or say its range.
type After = RefObject<"focus" | "say" | null>;

const OUTCOMES: Record<string, string> = {
  bought: "Bought", sold: "Sold", waited: "Waited", blocked: "Blocked", unknown: "Unknown",
};
const whole = (value: unknown) => Number.isInteger(value) && (value as number) >= 0;
const plural = (count: number, noun: string) => count + " " + noun + (count === 1 ? "" : "s");
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
// A bar's code in words. Here "unknown" also stands for a record that could not be read, so it is not "unknown code".
const words = (code: string) => (code === "unknown" ? "unknown" : reason(code));
const zero = (amount: string | null) => amount === null || /^0(\.0*)?$/.test(amount);
const cannotVerify = "Cannot verify this comparison. Refresh the run and try again.";

function barOk(bar: ScheduledBar) {
  return whole(bar?.index) && whole(bar.bar_ts) && bar.outcome in OUTCOMES && typeof bar.code === "string" &&
    typeof bar.text === "string";
}

/** The schedule as served for `view`, or null when this screen cannot read it as that list. */
function scheduleFor(value: unknown, view: ScheduleView): Schedule | null {
  const list = value as Schedule | null | undefined;
  if (list?.version !== "1" || typeof list.label !== "string" || !/^[a-f0-9]{64}$/.test(list.evidence ?? "") ||
      !whole(list.bar_count) || !whole(list.matching) || !list.codes || !list.journal || !list.filter ||
      !Object.keys(OUTCOMES).every(outcome => whole(list.counts?.[outcome])) || !whole(list.page?.start) ||
      !Array.isArray(list.bars) || !list.bars.every(barOk)) {
    return null;
  }
  return (list.filter.code ?? "") === view.code ? list : null;
}

function range(list: Schedule) {
  if (!list.bars.length) return list.matching ? "No bars on this page." : "No bars have this reason.";
  const shown = "Showing bars " + (list.page.start + 1) + "–" + (list.page.start + list.bars.length) + " of " + list.matching;
  return list.matching === list.bar_count ? shown + "." : shown + " with this reason, of " + list.bar_count + ".";
}

function Amounts({ bar }: { bar: ScheduledBar }) {
  const parts: ReactNode[] = [];
  if (!zero(bar.bought)) parts.push("Bought " + bar.bought);
  if (!zero(bar.spent)) parts.push("Spent " + bar.spent);
  if (!zero(bar.sold)) parts.push("Sold " + bar.sold);
  if (!zero(bar.stop_sold)) parts.push("Sold by the stop " + bar.stop_sold);
  if (bar.allocated !== null && bar.cap !== null) parts.push("Plan budget used " + bar.allocated + " of " + bar.cap);
  if (bar.missed_slots) parts.push("Scheduled buys missed before this bar " + bar.missed_slots);
  if (bar.limit_expires_ms) parts.push(<>Limit buy's last bar <Utc ms={bar.limit_expires_ms} /></>);
  if (!parts.length) return null;
  return <p className="kbot-refusals__meta">{parts.map((part, i) => <span key={i}>{i ? " · " : ""}{part}</span>)}</p>;
}

/** An alert speaks itself, so the next list says nothing for the change that led here. */
function Alert({ text, after }: { text: string; after: After }) {
  useLayoutEffect(() => { after.current = null; }, []);
  return <p role="alert">{text}</p>;
}

function Bars({ list, view, move, after, announce }: {
  list: Schedule; view: ScheduleView; move: (view: ScheduleView) => void; after: After;
  announce: (text: string) => void;
}) {
  const line = useRef<HTMLParagraphElement>(null);
  const said = range(list);
  // The page centred on the first block of these bars, offered once the person has moved off it.
  const first = list.first_blocked !== null && view.start !== "first";
  useLayoutEffect(() => {
    // Each list mounts once per page or reason. A page the person moved to takes focus, since the
    // pressed button can be gone; a reason keeps focus on its control, and the panel says the range.
    const want = after.current;
    after.current = null;
    if (want === "focus") line.current?.focus();
    else if (want === "say") announce(said);
  }, []);
  return <>
    <p ref={line} tabIndex={-1}>{said}</p>
    {list.bars.length > 0 && <ol className="kbot-schedule__list" aria-label="Bars on this page">
      {list.bars.map(bar => <li key={bar.index} data-outcome={bar.outcome}>
        <p><strong>Bar {bar.index} · {OUTCOMES[bar.outcome]} · {capital(words(bar.code))}</strong></p>
        <p>{bar.text}</p>
        <p className="kbot-refusals__meta">Candle opened <Utc ms={bar.bar_ts} /></p>
        <Amounts bar={bar} />
      </li>)}
    </ol>}
    {(list.page.previous !== null || list.page.next !== null || first) && <div className="kbot-paper-status__actions">
      {first && <button type="button" onClick={() => move({ ...view, start: "first" })}>First block</button>}
      {list.page.previous !== null &&
        <button type="button" onClick={() => move({ ...view, start: list.page.previous! })}>Earlier bars</button>}
      {list.page.next !== null &&
        <button type="button" onClick={() => move({ ...view, start: list.page.next! })}>Later bars</button>}
    </div>}
  </>;
}

/** Another reason or page of the list: one small read of the same answer, shown only on the same evidence. */
function Read({ path, view, market, evidence, after, children }: {
  path: string; view: ScheduleView; market: Market; evidence: string; after: After;
  children: (list: Schedule) => ReactNode;
}) {
  // A new path aborts the read before it, and an answer for an earlier path is never shown.
  const response = useSnapshot<Answer>(path, 0);
  if (response.loading) return <p>Reading the bars…</p>;
  if ("error" in response) return <Alert after={after} text={"Bars unavailable. " + response.error} />;
  const data = response.value;
  const list = scheduleFor(data?.scheduled, view);
  if (data?.schema_version !== "1" || data.mode !== "paper" || data.status !== "unavailable" ||
      data.unavailable?.code !== "scheduled_plan" || data.pack_id !== market.pack || data.venue !== market.venue ||
      data.pair !== market.pair || (list && list.evidence !== evidence)) {
    return <Alert after={after} text="The evidence changed. Close and reopen the comparison." />;
  }
  return list ? <>{children(list)}</> : <Alert after={after} text={cannotVerify} />;
}

type Props = {
  /** The answer's own `scheduled`, served for every reason, centred on the first block. */
  served: unknown;
  /** Why no replay is compared: the answer's `unavailable.message`. */
  message: string;
  /** The panel's notice: focus moves to it, or it is spoken, when this answer loads. */
  notice: RefObject<HTMLParagraphElement | null>;
  /** The path of a read of this answer for another reason or page. */
  read: (view: ScheduleView) => string;
  market: Market;
  announce: (text: string) => void;
};

/**
 * What a recurring-buy paper plan did on each bar (V-10): bought, sold, waited, blocked by a rule or unknown, each
 * with the rule or reason its record names, filtered by reason and paged. The comparison's own read carries the
 * first page; another reason or page reads the answer again.
 */
export function ScheduledDecisions({ served, message, notice, read, market, announce }: Props) {
  const after: After = useRef<"focus" | "say" | null>(null);
  const [view, setView] = useState<ScheduleView>(ALL_BARS);
  const list = scheduleFor(served, ALL_BARS);
  const move = (next: ScheduleView) => { after.current = "focus"; setView(next); };
  const choose = (code: string) => { after.current = "say"; setView({ code, start: "first" }); };
  const show = (bars: Schedule) => <Bars list={bars} view={view} move={move} after={after} announce={announce} />;
  const codes = list ? Object.entries(list.codes) : [];
  const lost = list ? [list.journal.lines ? plural(list.journal.lines, "line") : "",
    list.journal.files ? plural(list.journal.files, "file") : ""].filter(Boolean).join(" and ") : "";
  const same = view.code === ALL_BARS.code && view.start === ALL_BARS.start;
  return <section className="kbot-replay-compare" aria-label="Scheduled buys">
    <h3>Scheduled buys, bar by bar</h3>
    <p ref={notice} tabIndex={-1}>{message}</p>
    {!list ? <p role="alert">{cannotVerify}</p> : <>
      <p>{list.label}</p>
      {lost && <p className="kbot-refusals__damage">Part of the journal could not be read ({lost}), so this list
        may be missing bars.</p>}
      {list.bar_count === 0 ? <p>No bars were recorded since this run was armed.</p> : <>
        <p>{plural(list.bar_count, "bar")} evaluated since this run was armed: {list.counts.bought} bought,
          {" "}{list.counts.sold} sold, {list.counts.waited} waited, {list.counts.blocked} blocked,
          {" "}{list.counts.unknown} unknown. Bars count from zero. Times are UTC.</p>
        <label>Reason
          <select value={view.code} onChange={event => choose(event.target.value)}>
            <option value="">All reasons</option>
            {codes.map(([code, count]) => <option key={code} value={code}>{capital(words(code))} ({count})</option>)}
          </select>
        </label>
        {same ? show(list)
          : <Read key={view.code + "-" + view.start} path={read(view)} view={view} market={market}
            evidence={list.evidence} after={after}>{show}</Read>}
      </>}
    </>}
  </section>;
}

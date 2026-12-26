import { useLayoutEffect, useRef, type ReactNode, type RefObject } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { useSnapshot } from "../markets/useSnapshot";

/** Which blocks the list shows: "" keeps every source, decision or reason. `start` counts the filtered list. */
export type HeldQuery = { source: string; signal: string; code: string; start: number };
/** The list's query, and whether it is open, kept by the panel across the comparison's pages. */
export type Held = { query: HeldQuery; open: boolean };
export const ALL_HELD: Held = { query: { source: "", signal: "", code: "", start: 0 }, open: false };

/** A block. Only a comparison's names its bar's index and class: the paper journal's list compares nothing. */
type Block = {
  index?: number; bar_ts: number; class?: string; source: string; signal: string; code: string; rule: string; text: string;
};
/** One page of the entries and exits either run was due to make and a rule held (`comparison.refusals`). */
type Refusals = {
  version: string; total: number; bars: number; matching: number;
  facets: { source: Record<string, number>; signal: Record<string, number>; code: Record<string, number> };
  filter: { source: string | null; signal: string | null; code: string | null };
  page: { start: number; limit: number; previous: number | null; next: number | null };
  items: Block[];
  journal: { lines: number; files: number };
};
/** One page of the blocks paper's own ticks recorded, when no dataset covers the run (`journal_refusals`): the bars
 * it read, those it could not read as this run's own decision, and the run it read them for. */
type JournalList = Refusals & { label: string; bar_count: number; unknown: number; run_sha256: string };
type Market = { venue: string; pair: string; pack: string };
type Compared = {
  schema_version?: string; mode?: string; status?: string; venue?: string; pair?: string; pack_id?: string;
  replay?: { pack_sha256?: string; data_manifest_sha256?: string }; window?: unknown; bar_count?: unknown;
  comparison?: { refusals?: unknown; run_sha256?: unknown };
  unavailable?: { code?: string }; journal_refusals?: unknown;
};
// After a change the person made, what the next list does: take focus (a page it replaced) or say its range.
type After = RefObject<"focus" | "say" | null>;

/** What a comparison answer compares: its run, pack, data, window and bar count. Two answers on one evidence share
 * it. A strategy started again in the same second can match on all but the run. */
export const evidenceOf = (data: Compared) => JSON.stringify([
  data.comparison?.run_sha256, data.replay?.pack_sha256, data.replay?.data_manifest_sha256, data.window, data.bar_count,
]);

/** What a journal list was read from: its run, its bars since the arm, and the counts it makes whatever the filter.
 * A new tick, the strategy started again, or evidence that changes a block changes it. Never a comparison's. */
export function journalEvidenceOf(data: Compared) {
  const list = data.journal_refusals as Partial<JournalList> | null | undefined;
  return JSON.stringify(
    ["journal", list?.run_sha256, data.window, list?.bar_count, list?.unknown, list?.total, list?.bars, list?.facets]);
}

/** The fields a held query adds to a comparison read: none for every block from the first. */
export function heldParams(query: HeldQuery): Record<string, string> {
  const fields: Record<string, string> = {};
  if (query.source) fields.refusal_source = query.source;
  if (query.signal) fields.refusal_signal = query.signal;
  if (query.code) fields.refusal_code = query.code;
  if (query.start) fields.refusal_start = String(query.start);
  return fields;
}

const sameQuery = (a: HeldQuery, b: HeldQuery) =>
  a.source === b.source && a.signal === b.signal && a.code === b.code && a.start === b.start;
const whole = (value: unknown) => Number.isInteger(value) && (value as number) >= 0;

/** The list as served for `query`, or null when this screen cannot read it as that list. */
function listFor(value: unknown, query: HeldQuery): Refusals | null {
  const list = value as Refusals | null | undefined;
  if (list?.version !== "1" || !whole(list.total) || !whole(list.bars) || !whole(list.matching) ||
      !Array.isArray(list.items) || !whole(list.page?.start) || !list.facets?.code || !list.journal || !list.filter) {
    return null;
  }
  const { source, signal, code } = list.filter;
  return (source ?? "") === query.source && (signal ?? "") === query.signal && (code ?? "") === query.code
    ? list : null;
}

/** The journal's list as served for `query`, or null. A block from the replay, or one that names a comparison's
 * index or class, is not the journal's. */
function journalFor(value: unknown, query: HeldQuery): JournalList | null {
  const list = listFor(value, query) as JournalList | null;
  if (!list || typeof list.label !== "string" || !/^[0-9a-f]{64}$/.test(String(list.run_sha256)) ||
      !whole(list.bar_count) || !whole(list.unknown)) {
    return null;
  }
  return list.items.every(item => typeof item === "object" && item !== null && item.source === "paper" &&
    !("index" in item) && !("class" in item)) ? list : null;
}

const cannotVerify = "Cannot verify this comparison. Refresh the run and try again.";
const cannotVerifyJournal = "Cannot verify this list. Refresh the run and try again.";

/** Which answer a list belongs to: its evidence (null for an answer of another kind), its list as served, and what
 * its alerts say. */
type Kind = {
  evidence: (data: Compared) => string | null; list: (data: Compared, query: HeldQuery) => Refusals | null;
  changed: string; unverified: string;
};
const COMPARED: Kind = {
  evidence: data => (data.status === "compared" ? evidenceOf(data) : null),
  list: (data, query) => listFor(data.comparison?.refusals, query),
  changed: "The evidence changed. Close and reopen the comparison.",
  unverified: cannotVerify,
};
const JOURNAL: Kind = {
  evidence: data => (data.status === "unavailable" && data.unavailable?.code === "no_covering_dataset"
    ? journalEvidenceOf(data) : null),
  list: (data, query) => journalFor(data.journal_refusals, query),
  changed: "The paper journal changed. Close and reopen Why different? to read it again.",
  unverified: cannotVerifyJournal,
};

/** Why the journal's blocks are not listed, in one sentence (`journal_withheld`); null for any other value. */
export function journalWithheld(code: unknown): string | null {
  if (code === "holdout_locked") {
    return "The paper journal's blocks are not listed: this strategy's locked holdout covers part of this run.";
  }
  if (code === "holdout_unreadable") {
    return "The paper journal's blocks are not listed: this strategy's holdout record cannot be read.";
  }
  return null;
}

const plural = (count: number, noun: string) => count + " " + noun + (count === 1 ? "" : "s");
const words = (code: string) => code.replaceAll("_", " ");
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
// Codes named after the journal key that records them, in plain words.
const PLAIN: Record<string, string> = {
  entries_blocked: "license gate", reconcile_blocked: "unresolved orders", exits_held_by: "unlinked sale",
};
/** A block's reason: its code in words. A code this build does not know is unknown. */
export const reason = (code: string) => (code === "unknown" ? "unknown code" : PLAIN[code] ?? words(code));
const SOURCES: Array<[string, string]> = [["paper", "Paper"], ["replay", "Replay"]];
const SIGNALS: Array<[string, string, string]> = [["entry", "Entry", "Entries"], ["exit", "Exit", "Exits"]];

/** A time in UTC, as the block list shows it. */
export function Utc({ ms }: { ms: number }) {
  const shown = plainTime(ms, { timeZone: "UTC" });
  return <time dateTime={shown.iso ?? undefined}>{shown.iso ? shown.text + " UTC" : shown.text}</time>;
}

function range(list: Refusals) {
  if (!list.items.length) return list.matching ? "No blocks on this page." : "No blocks match these filters.";
  const shown = "Showing blocks " + (list.page.start + 1) + "–" + (list.page.start + list.items.length) + " of " + list.matching;
  return list.matching === list.total ? shown + "." : shown + " matching, of " + list.total + ".";
}

/** An alert speaks itself, so the next list says nothing for the change that led here. */
function Alert({ text, after }: { text: string; after: After }) {
  useLayoutEffect(() => { after.current = null; }, []);
  return <p role="alert">{text}</p>;
}

function Blocks({ list, labels, open, page, after, announce }: {
  list: Refusals; page: (start: number) => void; after: After; announce: (text: string) => void;
  /** A comparison's: how each block's bar counted, and how to open it. The journal's list has neither. */
  labels?: Record<string, string>; open?: (index: number) => void;
}) {
  const line = useRef<HTMLParagraphElement>(null);
  const said = range(list);
  useLayoutEffect(() => {
    // Each list mounts once per page or filter. A page the person moved to takes focus, since the
    // pressed button can be gone; a filter keeps focus on its control, and the panel says the range.
    const want = after.current;
    after.current = null;
    if (want === "focus") line.current?.focus();
    else if (want === "say") announce(said);
  }, []);
  return <>
    <p ref={line} tabIndex={-1}>{said}</p>
    {list.items.length > 0 && <ol className="kbot-refusals__list" aria-label="Blocks on this page">
      {list.items.map((item, offset) => {
        const source = SOURCES.find(([value]) => value === item.source)?.[1] ?? words(item.source);
        const signal = SIGNALS.find(([value]) => value === item.signal)?.[1] ?? words(item.signal);
        return <li key={list.page.start + offset}>
          <p><strong>{source} · {signal} · {reason(item.code)}</strong></p>
          <p>{item.text}</p>
          {open ? <>
            <p className="kbot-refusals__meta">Bar {item.index} · Candle opened <Utc ms={item.bar_ts} /> · Counted as:{" "}
              {labels?.[item.class ?? ""] ?? "Unknown"}</p>
            {/* Two holds on one bar keep two names: the source and decision follow the words on the button. */}
            <button type="button" aria-label={"Open bar " + item.index + " · " + source + " " + signal.toLowerCase()}
              onClick={() => open(item.index!)}>Open bar {item.index}</button>
          </> : <p className="kbot-refusals__meta">Candle opened <Utc ms={item.bar_ts} /></p>}
        </li>;
      })}
    </ol>}
    {(list.page.previous !== null || list.page.next !== null) && <div className="kbot-paper-status__actions">
      {list.page.previous !== null && <button type="button" onClick={() => page(list.page.previous!)}>Earlier blocks</button>}
      {list.page.next !== null && <button type="button" onClick={() => page(list.page.next!)}>Later blocks</button>}
    </div>}
  </>;
}

/** Another filter or page of the list: one small read of the same answer, shown only on the same evidence. */
function Read({ path, query, market, kind, identity, after, children }: {
  path: string; query: HeldQuery; market: Market; kind: Kind; identity: string; after: After;
  children: (list: Refusals) => ReactNode;
}) {
  // A new path aborts the read before it, and an answer for an earlier path is never shown.
  const response = useSnapshot<Compared>(path, 0);
  if (response.loading) return <p>Reading the blocks…</p>;
  if ("error" in response) return <Alert after={after} text={"Blocks unavailable. " + response.error} />;
  const data = response.value;
  if (data?.schema_version !== "1" || data.mode !== "paper" || data.pack_id !== market.pack ||
      data.venue !== market.venue || data.pair !== market.pair || kind.evidence(data) !== identity) {
    return <Alert after={after} text={kind.changed} />;
  }
  const list = kind.list(data, query);
  return list ? <>{children(list)}</> : <Alert after={after} text={kind.unverified} />;
}

/** A filter starts the list again from its first block and the panel says the range; a page takes focus. */
function moves(held: Held, change: (held: Held) => void, after: After) {
  return {
    choose: (field: "source" | "signal" | "code", value: string) => {
      after.current = "say";
      change({ ...held, query: { ...held.query, [field]: value, start: 0 } });
    },
    page: (start: number) => {
      after.current = "focus";
      change({ ...held, query: { ...held.query, start } });
    },
  };
}

function Damage({ list }: { list: Refusals }) {
  const lost = [list.journal.lines ? plural(list.journal.lines, "line") : "",
    list.journal.files ? plural(list.journal.files, "file") : ""].filter(Boolean).join(" and ");
  return lost ? <p className="kbot-refusals__damage">Part of the journal could not be read ({lost}), so this list
    may be missing blocks.</p> : null;
}

function Filters({ list, query, choose, sources }: {
  list: Refusals; query: HeldQuery; choose: (field: "source" | "signal" | "code", value: string) => void;
  /** Whether blocks can come from either source: only a comparison's can. */
  sources: boolean;
}) {
  const codes = Object.entries(list.facets.code);
  if (query.code && !codes.some(([code]) => code === query.code)) codes.push([query.code, 0]);
  return <fieldset>
    <legend>Show</legend>
    <div className="kbot-refusals__filters">
      {sources && <label>Source
        <select value={query.source} onChange={event => choose("source", event.target.value)}>
          <option value="">Paper and replay</option>
          {SOURCES.map(([value, name]) =>
            <option key={value} value={value}>{name} ({list.facets.source[value] ?? 0})</option>)}
        </select>
      </label>}
      <label>Decision
        <select value={query.signal} onChange={event => choose("signal", event.target.value)}>
          <option value="">Entries and exits</option>
          {SIGNALS.map(([value, , name]) =>
            <option key={value} value={value}>{name} ({list.facets.signal[value] ?? 0})</option>)}
        </select>
      </label>
      <label>Reason
        <select value={query.code} onChange={event => choose("code", event.target.value)}>
          <option value="">All reasons</option>
          {codes.map(([code, count]) =>
            <option key={code} value={code}>{capital(reason(code))} ({count})</option>)}
        </select>
      </label>
    </div>
  </fieldset>;
}

type Props = {
  /** The comparison's own `comparison.refusals`, served for `asked`. */
  served: unknown;
  asked: HeldQuery;
  held: Held;
  change: (held: Held) => void;
  /** The path of a one-bar read of this comparison for another query. */
  read: (query: HeldQuery) => string;
  market: Market;
  identity: string;
  barCount: number;
  labels: Record<string, string>;
  /** Opens a block's input bar as a decision marker does. */
  open: (index: number) => void;
  announce: (text: string) => void;
};

/**
 * Blocked entries and exits (V-10): every decision paper or the replay was due to make and a rule held, across
 * the whole comparison, filtered by source, decision and reason, each with its input bar and the rule its code
 * stands for. The comparison's own read carries the first page; another filter or page reads the list again
 * without reloading the bars.
 */
export function RefusalInspector({ served, asked, held, change, read, market, identity, barCount, labels, open, announce }: Props) {
  const after: After = useRef<"focus" | "say" | null>(null);
  const list = listFor(served, asked);
  const query = held.query;
  const { choose, page } = moves(held, change, after);
  const show = (blocks: Refusals) =>
    <Blocks list={blocks} labels={labels} open={open} page={page} after={after} announce={announce} />;
  return <details className="kbot-refusals" open={held.open} onToggle={event => {
    const now = event.currentTarget.open;
    if (now !== held.open) change({ ...held, open: now });
  }}>
    <summary>Blocked entries and exits{list ? " · " + list.total : ""}</summary>
    {!list ? <p role="alert">{cannotVerify}</p> : <div className="kbot-refusals__body">
      <p>Entries and exits that paper or the replay was due to make, but a rule held. A missing fill alone is not
        a block.</p>
      <Damage list={list} />
      {list.total === 0 ? <p>No blocks were recorded on the compared bars.</p> : <>
        <p>{plural(list.total, "block")} on {plural(list.bars, "bar")}, across all {barCount} compared bars.
          {" "}List times are UTC; the markers and bars above use this browser's time zone.</p>
        <Filters list={list} query={query} choose={choose} sources />
        {sameQuery(query, asked) ? show(list)
          : <Read path={read(query)} query={query} market={market} kind={COMPARED} identity={identity}
            after={after}>{show}</Read>}
      </>}
    </div>}
  </details>;
}

type JournalProps = Omit<Props, "barCount" | "labels" | "open">;

/**
 * The paper journal's blocks (V-10), when no dataset covers the run so no replay ran: every entry and exit this
 * paper run was due to make and a rule held, as its own ticks recorded them, filtered by decision and reason, each
 * with its candle's time in UTC and the rule its code stands for. Nothing is compared: no bar is counted or opened,
 * and no match or difference is claimed. The answer's own read carries the first page.
 */
export function JournalRefusals({ served, asked, held, change, read, market, identity, announce }: JournalProps) {
  const after: After = useRef<"focus" | "say" | null>(null);
  const list = journalFor(served, asked);
  const query = held.query;
  const { choose, page } = moves(held, change, after);
  const show = (blocks: Refusals) => <Blocks list={blocks} page={page} after={after} announce={announce} />;
  const one = list?.unknown === 1;
  return <section className="kbot-replay-compare kbot-refusals" aria-label="Paper journal blocks">
    <h3>Blocked entries and exits in the paper journal</h3>
    {!list ? <p role="alert">{cannotVerifyJournal}</p> : <>
      <p>{list.label}</p>
      <p>No replay ran, so nothing here is compared. These are the entries and exits this paper run was due to make,
        but a rule held, as its journal recorded them. A missing fill alone is not a block.</p>
      <Damage list={list} />
      {list.unknown > 0 && <p className="kbot-refusals__damage">{plural(list.unknown, "bar")} {one ? "is" : "are"}
        {" "}unknown: another run may have recorded {one ? "it" : "them"}, or {one ? "its record" : "their records"}
        {" "}cannot be read. Blocks on {one ? "it" : "them"} are not listed.</p>}
      {list.total === 0 ? <p>No blocks were recorded on {list.unknown ? "the bars that could be read"
        : "this run's " + plural(list.bar_count, "bar")}.</p> : <>
        <p>{plural(list.total, "block")} on {plural(list.bars, "bar")}, of the {plural(list.bar_count, "bar")} this
          run recorded since it was armed. Times are UTC.</p>
        <Filters list={list} query={query} choose={choose} sources={false} />
        {sameQuery(query, asked) ? show(list)
          : <Read path={read(query)} query={query} market={market} kind={JOURNAL} identity={identity}
            after={after}>{show}</Read>}
      </>}
    </>}
  </section>;
}

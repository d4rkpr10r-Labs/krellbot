import { useLayoutEffect, useRef, type ReactNode, type RefObject } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { useSnapshot } from "../markets/useSnapshot";

/** Which blocks the list shows: "" keeps every source, decision or reason. `start` counts the filtered list. */
export type HeldQuery = { source: string; signal: string; code: string; start: number };
/** The list's query, and whether it is open, kept by the panel across the comparison's pages. */
export type Held = { query: HeldQuery; open: boolean };
export const ALL_HELD: Held = { query: { source: "", signal: "", code: "", start: 0 }, open: false };

type Block = {
  index: number; bar_ts: number; class: string; source: string; signal: string; code: string; rule: string; text: string;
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
type Market = { venue: string; pair: string; pack: string };
type Compared = {
  schema_version?: string; mode?: string; status?: string; venue?: string; pair?: string; pack_id?: string;
  replay?: { pack_sha256?: string; data_manifest_sha256?: string }; window?: unknown; bar_count?: unknown;
  comparison?: { refusals?: unknown; run_sha256?: unknown };
};
// After a change the person made, what the next list does: take focus (a page it replaced) or say its range.
type After = RefObject<"focus" | "say" | null>;

/** What a comparison answer compares: its run, pack, data, window and bar count. Two answers on one evidence share
 * it. A strategy started again in the same second can match on all but the run. */
export const evidenceOf = (data: Compared) => JSON.stringify([
  data.comparison?.run_sha256, data.replay?.pack_sha256, data.replay?.data_manifest_sha256, data.window, data.bar_count,
]);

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
const cannotVerify = "Cannot verify this comparison. Refresh the run and try again.";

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
  list: Refusals; labels: Record<string, string>; open: (index: number) => void; page: (start: number) => void;
  after: After; announce: (text: string) => void;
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
          <p className="kbot-refusals__meta">Bar {item.index} · Candle opened <Utc ms={item.bar_ts} /> · Counted as:{" "}
            {labels[item.class] ?? "Unknown"}</p>
          {/* Two holds on one bar keep two names: the source and decision follow the words on the button. */}
          <button type="button" aria-label={"Open bar " + item.index + " · " + source + " " + signal.toLowerCase()}
            onClick={() => open(item.index)}>Open bar {item.index}</button>
        </li>;
      })}
    </ol>}
    {(list.page.previous !== null || list.page.next !== null) && <div className="kbot-paper-status__actions">
      {list.page.previous !== null && <button type="button" onClick={() => page(list.page.previous!)}>Earlier blocks</button>}
      {list.page.next !== null && <button type="button" onClick={() => page(list.page.next!)}>Later blocks</button>}
    </div>}
  </>;
}

/** Another filter or page of the list: one small read of the same comparison, shown only on the same evidence. */
function Read({ path, query, market, identity, after, children }: {
  path: string; query: HeldQuery; market: Market; identity: string; after: After;
  children: (list: Refusals) => ReactNode;
}) {
  // A new path aborts the read before it, and an answer for an earlier path is never shown.
  const response = useSnapshot<Compared>(path, 0);
  if (response.loading) return <p>Reading the blocks…</p>;
  if ("error" in response) return <Alert after={after} text={"Blocks unavailable. " + response.error} />;
  const data = response.value;
  if (data?.schema_version !== "1" || data.mode !== "paper" || data.status !== "compared" || data.pack_id !== market.pack ||
      data.venue !== market.venue || data.pair !== market.pair || evidenceOf(data) !== identity) {
    return <Alert after={after} text="The evidence changed. Close and reopen the comparison." />;
  }
  const list = listFor(data.comparison?.refusals, query);
  return list ? <>{children(list)}</> : <Alert after={after} text={cannotVerify} />;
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
  const choose = (field: "source" | "signal" | "code", value: string) => {
    after.current = "say";
    change({ ...held, query: { ...query, [field]: value, start: 0 } });
  };
  const page = (start: number) => {
    after.current = "focus";
    change({ ...held, query: { ...query, start } });
  };
  const show = (blocks: Refusals) =>
    <Blocks list={blocks} labels={labels} open={open} page={page} after={after} announce={announce} />;
  const codes = list ? Object.entries(list.facets.code) : [];
  if (query.code && !codes.some(([code]) => code === query.code)) codes.push([query.code, 0]);
  const lost = list ? [list.journal.lines ? plural(list.journal.lines, "line") : "",
    list.journal.files ? plural(list.journal.files, "file") : ""].filter(Boolean).join(" and ") : "";
  return <details className="kbot-refusals" open={held.open} onToggle={event => {
    const now = event.currentTarget.open;
    if (now !== held.open) change({ ...held, open: now });
  }}>
    <summary>Blocked entries and exits{list ? " · " + list.total : ""}</summary>
    {!list ? <p role="alert">{cannotVerify}</p> : <div className="kbot-refusals__body">
      <p>Entries and exits that paper or the replay was due to make, but a rule held. A missing fill alone is not
        a block.</p>
      {lost && <p className="kbot-refusals__damage">Part of the journal could not be read ({lost}), so this list
        may be missing blocks.</p>}
      {list.total === 0 ? <p>No blocks were recorded on the compared bars.</p> : <>
        <p>{plural(list.total, "block")} on {plural(list.bars, "bar")}, across all {barCount} compared bars.
          {" "}List times are UTC; the markers and bars above use this browser's time zone.</p>
        <fieldset>
          <legend>Show</legend>
          <div className="kbot-refusals__filters">
            <label>Source
              <select value={query.source} onChange={event => choose("source", event.target.value)}>
                <option value="">Paper and replay</option>
                {SOURCES.map(([value, name]) =>
                  <option key={value} value={value}>{name} ({list.facets.source[value] ?? 0})</option>)}
              </select>
            </label>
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
        </fieldset>
        {sameQuery(query, asked) ? show(list)
          : <Read path={read(query)} query={query} market={market} identity={identity} after={after}>{show}</Read>}
      </>}
    </div>}
  </details>;
}

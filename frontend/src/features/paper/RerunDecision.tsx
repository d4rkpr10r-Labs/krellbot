import { useId, useLayoutEffect, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { useSnapshot } from "../markets/useSnapshot";

/** The comparison's verified replay (`replay` in a paged comparison): both stop rules must start from it. */
export type ReplayReference = {
  pack_sha256: string;
  data_manifest_sha256: string;
  engine_version: string;
  history_bars: number;
  trade_from_ms: number;
  to_ms: number;
  starting_cash: string;
  fee_bps: number;
  slippage_bps: number;
};

const SAME: (keyof ReplayReference)[] = [
  "pack_sha256", "data_manifest_sha256", "engine_version", "history_bars", "trade_from_ms", "to_ms",
  "starting_cash", "fee_bps", "slippage_bps",
];

// The two versioned rules, named as Replay a stop rule names them.
const RULES = [
  { id: "static_v1", name: "Static v1 · keep the entry stop" },
  { id: "ratcheted_v1", name: "Ratcheted v1 · raise on continuing entries" },
];

type Fill = { kind: string; qty: string; price: string; trigger: string | null };
type Variant = ReplayReference & {
  schema_version: string;
  status: string;
  unavailable?: { message?: string };
  venue: string;
  pair: string;
  pack_id: string;
  stop_model: { id: string; assumptions: string };
  fill_model: { id: string; version: number; size: string };
  // The compared bar as this rule's replay stepped it: at its open, its fills, then at its close.
  selected: {
    bar_ts: number;
    signal: string;
    queued: string | null;
    position_before: string;
    position_after: string;
    stop_before: string | null;
    stop_after: string | null;
    fills: Fill[];
    unfunded: boolean;
  };
  first_stop: { bar_ts: number; trigger: string; price: string } | null;
  scenario_sha256: string;
  ordered_decision_sha256: string;
  cash_sha256: string;
};

type Props = {
  market: { venue: string; pair: string; pack: string };
  replay: ReplayReference;
  /** The comparison's page, and the number of its first bar. */
  bars: { bar_ts: number }[];
  start: number;
  /** The selected bar: its number in the comparison and the time its candle opened. */
  index: number;
  stamp: number;
  /** The panel's live region. */
  announce: (text: string) => void;
};

const HASH = /^[a-f0-9]{64}$/;
const isText = (value: unknown): value is string => typeof value === "string";
const isLevel = (value: unknown) => value === null || isText(value);
const isPosition = (value: unknown) => value === "long" || value === "flat";

/**
 * Plain or exponent decimal text as its significant digits and a power of ten, so equal values
 * read alike ("1000", "1000.00", "1E+3"), and never through a float. Any other text is null.
 */
function decimal(value: unknown): string | null {
  const match = isText(value) ? /^(-?)([0-9]+)(?:\.([0-9]+))?(?:[eE]([+-]?[0-9]+))?$/.exec(value) : null;
  if (!match) return null;
  const [, sign, whole, fraction = "", power = "0"] = match;
  const digits = (whole + fraction).replace(/^0+/, "");
  const significant = digits.replace(/0+$/, "");
  if (!significant) return "0";
  const scale = BigInt(power) - BigInt(fraction.length) + BigInt(digits.length - significant.length);
  return sign + significant + "e" + scale;
}

// The comparison writes cash in fixed point, a stop replay as Python's Decimal does ("1E+3"): compare values.
const same = (key: keyof ReplayReference, a: unknown, b: unknown) =>
  key === "starting_cash" ? decimal(a) === decimal(b) : a === b;

function wellFormed(row: Variant | undefined, rule: string, market: Props["market"]) {
  const bar = row?.selected;
  const first = row?.first_stop;
  return row?.schema_version === "1" && row.status === "simulated" &&
    row.venue === market.venue && row.pair === market.pair && row.pack_id === market.pack &&
    row.stop_model?.id === rule && isText(row.stop_model.assumptions) &&
    row.fill_model?.id === "next_open" && row.fill_model.version === 1 && row.fill_model.size === "unknown" &&
    [row.scenario_sha256, row.ordered_decision_sha256, row.cash_sha256].every(hash => isText(hash) && HASH.test(hash)) &&
    SAME.every(key => row[key] != null) && decimal(row.starting_cash) !== null &&
    !!bar && Number.isSafeInteger(bar.bar_ts) && isText(bar.signal) && isLevel(bar.queued) &&
    isPosition(bar.position_before) && isPosition(bar.position_after) &&
    isLevel(bar.stop_before) && isLevel(bar.stop_after) && typeof bar.unfunded === "boolean" &&
    Array.isArray(bar.fills) &&
    bar.fills.every(fill => isText(fill?.kind) && isText(fill.qty) && isText(fill.price) && isLevel(fill.trigger)) &&
    (first === null || (!!first && Number.isSafeInteger(first.bar_ts) && isText(first.trigger) && isText(first.price)));
}

function Rule({ row, name, barAt }: { row: Variant; name: string; barAt: (stamp: number) => number | null }) {
  const bar = row.selected;
  const first = row.first_stop;
  const stopBar = first ? barAt(first.bar_ts) : null;
  return <section>
    <h6>{name}</h6>
    <p>{row.stop_model.assumptions}</p>
    <p>Signal {bar.signal} · Position {bar.position_before} at the open, {bar.position_after} at the close</p>
    <p>Resting stop {bar.stop_before ?? "none"} at the open, {bar.stop_after ?? "none"} at the close</p>
    {bar.fills.length === 0 && <p>No fill on this bar.</p>}
    {bar.fills.map((fill, i) => <p key={i}>
      Fill · {fill.kind} {fill.qty} at {fill.price}{fill.kind === "stop" ? " · trigger " + (fill.trigger ?? "unknown") : ""}
    </p>)}
    {bar.unfunded && <p>The entry could not be funded.</p>}
    <p>{bar.queued ? "Queued " + bar.queued + " for the next open" : "Nothing queued for the next open"}</p>
    <p>{first
      ? ["First stop" + (stopBar === null ? "" : " on bar " + stopBar), plainTime(first.bar_ts).text,
        "Trigger " + first.trigger, "Fill " + first.price].join(" · ")
      : "No stop filled in this simulation."}</p>
    <details>
      <summary>Reproduction hashes</summary>
      <p>Scenario <code>{row.scenario_sha256}</code></p>
      <p>Ordered decisions <code>{row.ordered_decision_sha256}</code></p>
      <p>Final ledger <code>{row.cash_sha256}</code></p>
    </details>
  </section>;
}

type Outcome =
  | { kind: "busy" }
  | { kind: "alert"; text: string }
  | { kind: "unavailable"; text: string }
  | { kind: "shown"; rows: Variant[] };

function judge(reads: ReturnType<typeof useSnapshot<Variant>>[], { market, replay, stamp }: Props): Outcome {
  if (reads.some(read => read.loading)) return { kind: "busy" };
  const failed = reads.find(read => "error" in read);
  if (failed && "error" in failed) return { kind: "alert", text: "Stop rules unavailable. " + failed.error };
  const rows = reads.map(read => ("value" in read ? read.value : undefined));
  const refused = rows.find(row => row?.status === "unavailable");
  if (refused) {
    return refused.schema_version === "1"
      ? { kind: "unavailable", text: "Unavailable · " + (refused.unavailable?.message ?? "Unknown reason") }
      : { kind: "alert", text: "Cannot verify the stop rules. Refresh the run and try again." };
  }
  if (!rows.every((row, i) => wellFormed(row, RULES[i].id, market) && row!.selected.bar_ts === stamp) ||
      SAME.some(key => replay[key] == null) || decimal(replay.starting_cash) === null) {
    return { kind: "alert", text: "Cannot verify the stop rules. Refresh the run and try again." };
  }
  // A rule that no longer starts from the comparison's replay (pack, data, engine, window, cash or costs).
  if (rows.some(row => SAME.some(key => !same(key, row![key], replay[key])))) {
    return { kind: "alert", text: "The evidence changed. Close and reopen the comparison." };
  }
  return { kind: "shown", rows: rows as Variant[] };
}

function Pair(props: Props) {
  const { market, bars, start, index, stamp, announce } = props;
  const heading = useId();
  const path = (rule: string) => "/api/v1/paper/stop-variant?" + new URLSearchParams({
    venue: market.venue, pair: market.pair, stop_model: rule, selected_ms: String(stamp),
  });
  // One read per rule, each one replay, as Replay a stop rule costs. Nothing reads again on its own.
  const reads = [useSnapshot<Variant>(path(RULES[0].id), 0), useSnapshot<Variant>(path(RULES[1].id), 0)];
  const outcome = judge(reads, props);
  const said = outcome.kind === "shown" ? "Both stop rules simulated on bar " + index + "."
    : outcome.kind === "unavailable" ? outcome.text : "";
  // In the commit that shows the outcome, so the live region never trails what is on screen.
  useLayoutEffect(() => {
    // The pair appears in a new, silent region, so the panel's live region says it. An alert speaks itself.
    if (said) announce(said);
  }, [said]);
  if (outcome.kind === "busy") return <p role="status">Simulating both stop rules…</p>;
  if (outcome.kind === "alert") return <p role="alert">{outcome.text}</p>;
  if (outcome.kind === "unavailable") return <p>{outcome.text}</p>;
  const barAt = (time: number) => {
    const offset = bars.findIndex(row => row.bar_ts === time);
    return offset < 0 ? null : start + offset;
  };
  const time = plainTime(stamp);
  return <section className="kbot-stop-rules" aria-labelledby={heading}>
    <h5 id={heading}>Both stop rules on bar {index}, simulated</h5>
    <p>Candle opened <time dateTime={time.iso ?? undefined}>{time.text}</time>. Simulated on this machine from the
      same verified history, pack, costs and next-open fills. Only the stop rule differs, and Static v1 is the
      replay&apos;s own. Executable size is unknown. The paper run and its evidence are unchanged.</p>
    <div className="kbot-stop-pair">
      {outcome.rows.map((row, i) => <Rule key={RULES[i].id} row={row} name={RULES[i].name} barAt={barAt} />)}
    </div>
  </section>;
}

/** Rerun the other rule. Mount it with a key per bar: a new selection closes the pair and drops its answers. */
export function RerunDecision(props: Props) {
  const [open, setOpen] = useState(false);
  return <div className="kbot-stop-rerun">
    <button type="button" aria-expanded={open} onClick={() => { props.announce(""); setOpen(!open); }}>
      {open ? "Close stop comparison" : "Rerun the other rule"}
    </button>
    {open && <Pair {...props} />}
  </div>;
}

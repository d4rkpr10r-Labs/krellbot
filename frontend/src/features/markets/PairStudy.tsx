import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode, type Ref } from "react";
import { getCsrf } from "../../session";
import example from "./pairExample.json";
import "./PairStudy.css";

const VENUES = ["kalshi", "polymarket"] as const;
type Venue = (typeof VENUES)[number];
const NAME: Record<Venue, string> = { kalshi: "Kalshi", polymarket: "Polymarket" };
// Each venue settles in its own cash. Each amount shows beside its own currency and is never added to the other.
const CASH: Record<Venue, string> = { kalshi: "USD", polymarket: "pUSD" };
const FIELDS = ["rules", "source", "timezone", "cutoff_ms", "orientation", "void", "settlement"] as const;
type Field = (typeof FIELDS)[number];
const LABEL: Record<Field, string> = {
  rules: "Rule text", source: "Settlement source", timezone: "Time zone", cutoff_ms: "Cutoff",
  orientation: "Proposition side", void: "Void treatment", settlement: "Settlement",
};
// What a current capture is checked against. Every other term is the snapshot's declaration.
const CHECKED: Record<Venue, readonly Field[]> = { kalshi: ["rules", "cutoff_ms"], polymarket: ["rules", "source", "cutoff_ms"] };
const LIMIT = 2 * 1024 * 1024;
const LATEST_MS = 253402300799999;
const HEX = /^[a-f0-9]{64}$/;
const AMOUNT = /^\d{1,30}(\.\d{1,30})?$/;

type Row = { title: string; terms: { market_id: string } & Record<Field, unknown>; frame: unknown };
type Batch = { at_ms: number; exclude: unknown[] } & Record<Venue, Row[]>;
type Source = { raw: string; batch: Batch; synthetic: boolean };
type Schedule = Record<string, string>;
type Priced = {
  status: "estimated" | "fees_unknown" | "fees_unverified" | "fees_expired"; ask: string; minimum: string;
  fee: string | null; cost: string | null; fee_schedule: Schedule | null; currency: string;
};
type Outcome = Priced | { status: "no_depth" | "invalid_depth" | "crossed" | "quantity_rule" };
type Quotes = { status: "current"; yes: Outcome; no: Outcome } | { status: string };
type Candidate = {
  kalshi: string; polymarket: string; shared_words: string[]; orientation: "same" | "unknown";
  declared_orientation: Record<Venue, "yes" | "no" | null>; review: string; review_sha256: string;
  blocked: string[]; equivalent: boolean; quotes: Record<Venue, Quotes>; basis: "quote_only";
};
type Leg = {
  side: "yes" | "no"; status: string; filled: string; fee: string | null; debit: string | null;
  notional?: string; currency?: string; fee_schedule?: Schedule; quoted_price?: string;
};
type Study = {
  basis: string; at_ms: number; requested: string; review_sha256: string; matched: string;
  unmatched: Record<Venue, string>; legs: Record<Venue, Leg>; result_sha256: string;
};
type Pending = "scan" | "review" | "study";

const VENUE_REASON: Record<string, string> = {
  missing: "there is no capture",
  invalid: "the capture cannot be read or does not match this market",
  source_change: "the capture's resolution source differs from these terms",
  terms_change: "the capture's rule text or close time differs from these terms",
  ineligible: "the market cannot trade at the reference time, the capture is dated after it, or its market record or book was read before the market opened",
  currency_mismatch: "the market does not settle in this venue's own cash",
  settlement: "the market already has a result",
  no_depth: "the capture has no book",
  stale: "the capture is more than 60 seconds older than the reference time",
};
const DEPTH_REASON: Record<string, string> = {
  no_depth: "no asks", invalid_depth: "a level in the book is malformed",
  crossed: "the best bid is at or above the best ask", quantity_rule: "the minimum order breaks the venue's own step",
};
const FEE_REASON: Record<string, string> = {
  fees_unknown: "no fee terms were captured", fees_unverified: "the capture does not record fee waivers",
  fees_expired: "the fee terms end at or before the reference time",
};
const LEG_REASON: Record<string, string> = {
  ...VENUE_REASON, ...DEPTH_REASON, ...FEE_REASON,
  filled: "filled", partial: "partly filled",
  missing: "there is no capture", invalid: "the capture cannot be read or does not match this market",
  quote_only: "a quote without size, so nothing fills", invalid_quote: "the quote is unusable",
  no_depth: "nothing to fill", quantity_rule: "the quantity does not suit the venue's step or minimum",
};
const REVIEW: Record<string, string> = {
  unreviewed: "Not reviewed", approve: "Approved", unverifiable: "The review record cannot be read. Review the pair again.",
};

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const keys = (v: Record<string, unknown>, names: readonly string[]) =>
  Object.keys(v).length === names.length && names.every(name => Object.hasOwn(v, name));
const stamp = (v: unknown) => typeof v === "number" && Number.isSafeInteger(v) && v >= 0 && v <= LATEST_MS;
const utc = (ms: number) => new Date(ms).toISOString().slice(0, 19).replace("T", " ") + " UTC";
const pairKey = (c: { kalshi: string; polymarket: string }) => c.kalshi + " " + c.polymarket;
const other = (side: "yes" | "no") => side === "yes" ? "no" : "yes";
const declared = (v: unknown) => v === "yes" || v === "no" ? v : null;

/** Exact decimal strings as whole numbers at one shared scale, or null when any is not a plain decimal. */
function exact(values: unknown[]): bigint[] | null {
  if (!values.every(v => typeof v === "string" && AMOUNT.test(v))) return null;
  const text = values as string[];
  const places = Math.max(...text.map(v => (v.split(".")[1] ?? "").length));
  return text.map(v => {
    const [whole, fraction = ""] = v.split(".");
    return BigInt(whole + fraction.padEnd(places, "0"));
  });
}

/**
 * A fee term as the server writes it with Python's str(Decimal), as an exact plain decimal, or null for any other form.
 * Below 0.000001 it has an exponent, as in 1E-7 or 0E-8, and a zero can keep a minus sign, as in -0.
 */
function feeTerm(text: unknown): string | null {
  const [, minus, digits, fraction = "", exponent] =
    typeof text === "string" ? /^(-?)(\d+)(?:\.(\d+))?(?:E-(\d{1,2}))?$/.exec(text) ?? [] : [];
  if (digits === undefined) return null;
  let plain = fraction ? digits + "." + fraction : digits;
  if (exponent !== undefined) {
    // One digit leads, a zero has no fraction, and only a value below 0.000001 is written this way.
    if (digits.length !== 1 || (digits === "0" && fraction) || Number(exponent) < 7) return null;
    plain = "0." + (digits + fraction).padStart(fraction.length + Number(exponent), "0");
  }
  return AMOUNT.test(plain) && !(minus && /[1-9]/.test(plain)) ? plain : null;
}

/**
 * Both captures are current and one direction has a quoted ask on each venue: Kalshi YES with Polymarket NO, or the
 * reverse. An outcome refused as no_depth, invalid_depth, crossed or quantity_rule has no ask, whatever its book
 * records. A quoted ask is a price only: missing fee terms or a size below one step can still leave a study unfilled.
 */
function opposing(quotes: Record<Venue, Quotes>) {
  const { kalshi: k, polymarket: p } = quotes;
  return "yes" in k && "yes" in p && (("ask" in k.yes && "ask" in p.no) || ("ask" in k.no && "ask" in p.yes));
}

/** The same bet only once the exact pair is approved, both captures are current and one direction has quoted asks. */
function sameBet(c: Candidate) {
  return c.equivalent && c.review === "approve" && !c.blocked.length && c.orientation === "same" &&
    VENUES.every(v => c.quotes[v].status === "current") && opposing(c.quotes);
}

/**
 * An approved pair with both captures current. Without quoted opposing asks a study still runs, and a leg may fill
 * nothing.
 */
function canStudy(c: Candidate) {
  return c.review === "approve" && !c.blocked.length && VENUES.every(v => c.quotes[v].status === "current");
}

/** What keeps an approved pair from being the same bet: each blocked term by name, then any capture, then the asks. */
function hold(c: Candidate) {
  const { blocked } = c;
  const terms = blocked.filter(code => code !== "unverified_frame").map(code => "the " + LABEL[code as Field].toLowerCase());
  const named = terms.length > 1 ? terms.slice(0, -1).join(", ") + " and " + terms.at(-1) : terms[0];
  const capture = blocked.includes("unverified_frame") ? "a capture is missing or not current" : "";
  // A capture that is not current has no quotes, so its asks are unknown rather than missing.
  const asks = !capture && !opposing(c.quotes) ? "neither direction has a quoted ask on both venues" : "";
  const term = named && `${named} ${terms.length > 1 ? "are unknown or differ" : "is unknown or differs"} between the venues`;
  return [term, capture, asks].filter(Boolean).join(", and ");
}

function readBatch(raw: string): Batch | null {
  try {
    const batch: unknown = JSON.parse(raw, (_, v) => {
      if (typeof v === "number" && !Number.isSafeInteger(v)) throw new Error("unsafe number");
      return v;
    });
    if (!isRecord(batch) || !keys(batch, ["at_ms", "exclude", "kalshi", "polymarket"]) || !stamp(batch.at_ms) ||
      !Array.isArray(batch.exclude)) return null;
    const rows = VENUES.every(v => {
      const list = batch[v];
      return Array.isArray(list) && list.length <= 16 && list.every(row =>
        isRecord(row) && keys(row, ["title", "terms", "frame"]) && typeof row.title === "string" &&
        isRecord(row.terms) && typeof row.terms.market_id === "string");
    });
    return rows ? batch as Batch : null;
  } catch {
    return null;
  }
}

function readSchedule(v: unknown, venue: Venue): Schedule | null {
  if (!isRecord(v) || !Object.values(v).every(x => typeof x === "string")) return null;
  const s = v as Schedule;
  if (venue === "polymarket") return keys(s, ["rate"]) && feeTerm(s.rate) !== null ? s : null;
  const extra = Object.keys(s).filter(k => k !== "fee_type" && k !== "multiplier");
  return typeof s.fee_type === "string" && feeTerm(s.multiplier) !== null &&
    extra.every(k => (k === "waiver_until_ms" || k === "valid_until_ms") && /^\d{1,15}$/.test(s[k]) && stamp(Number(s[k])))
    ? s : null;
}

function readOutcome(v: unknown, venue: Venue): Outcome | null {
  if (!isRecord(v) || typeof v.status !== "string") return null;
  if (Object.hasOwn(DEPTH_REASON, v.status)) return keys(v, ["status"]) ? v as Outcome : null;
  if (!["estimated", ...Object.keys(FEE_REASON)].includes(v.status) ||
    !keys(v, ["status", "ask", "minimum", "fee", "cost", "fee_schedule", "currency"]) || v.currency !== CASH[venue]) return null;
  if (v.status !== "estimated") return exact([v.ask, v.minimum]) && v.fee === null && v.cost === null && v.fee_schedule === null ? v as Outcome : null;
  const numbers = exact([v.ask, v.minimum, v.fee, v.cost]);
  // One order of the minimum: its cost is the ask times the minimum, plus the fee.
  if (!numbers || !readSchedule(v.fee_schedule, venue)) return null;
  const [ask, minimum, fee, cost] = numbers;
  const scale = 10n ** BigInt(Math.max(...[v.ask, v.minimum, v.fee, v.cost].map(x => (String(x).split(".")[1] ?? "").length)));
  return ask * minimum === (cost - fee) * scale ? v as Outcome : null;
}

function readQuotes(v: unknown, venue: Venue): Quotes | null {
  if (!isRecord(v) || typeof v.status !== "string") return null;
  if (v.status === "current") {
    return keys(v, ["status", "yes", "no"]) && readOutcome(v.yes, venue) && readOutcome(v.no, venue) ? v as Quotes : null;
  }
  return Object.hasOwn(VENUE_REASON, v.status) && keys(v, ["status"]) ? v as Quotes : null;
}

/** The shortlist's answer, checked field by field against the batch it was asked about. Never throws. */
function readCandidates(body: unknown, batch: Batch): Candidate[] | null {
  try {
    if (!isRecord(body) || !keys(body, ["candidates", "pairs_considered"]) || !Array.isArray(body.candidates) ||
      body.pairs_considered !== batch.kalshi.length * batch.polymarket.length) return null;
    const seen = new Set<string>();
    for (const c of body.candidates as unknown[]) {
      if (!isRecord(c) || !keys(c, ["kalshi", "polymarket", "shared_words", "orientation", "declared_orientation",
        "review", "review_sha256", "blocked", "equivalent", "quotes", "basis"])) return null;
      const rows = VENUES.map(v => batch[v].find(r => r.terms.market_id === c[v]));
      if (rows.some(r => !r) || seen.has(pairKey(c as Candidate)) || seen.has(String(c.review_sha256))) return null;
      seen.add(pairKey(c as Candidate)).add(String(c.review_sha256));
      if (!Array.isArray(c.shared_words) || !c.shared_words.length || !c.shared_words.every(w => typeof w === "string") ||
        !Object.hasOwn(REVIEW, String(c.review)) || typeof c.review_sha256 !== "string" || !HEX.test(c.review_sha256) ||
        !Array.isArray(c.blocked) || new Set(c.blocked).size !== c.blocked.length ||
        !c.blocked.every(code => code === "unverified_frame" || (FIELDS as readonly unknown[]).includes(code)) ||
        !isRecord(c.quotes) || !keys(c.quotes, VENUES) || !VENUES.every(v => readQuotes((c.quotes as Record<string, unknown>)[v], v)) ||
        !isRecord(c.declared_orientation) || !keys(c.declared_orientation, VENUES) || c.basis !== "quote_only" ||
        typeof c.equivalent !== "boolean") return null;
      const quotes = c.quotes as Record<Venue, Quotes>;
      const current = VENUES.every(v => quotes[v].status === "current");
      // The rules the shortlist keeps. An answer that breaks one shows nothing.
      if (c.blocked.includes("unverified_frame") === current ||
        c.equivalent !== (c.review === "approve" && c.blocked.length === 0 && opposing(quotes)) ||
        c.orientation !== (c.equivalent ? "same" : "unknown") ||
        !VENUES.every((v, i) => (c.declared_orientation as Record<string, unknown>)[v] === declared(rows[i]!.terms.orientation))) return null;
    }
    return body.candidates as Candidate[];
  } catch {
    return null;
  }
}

function readDecision(body: unknown, pair: Candidate, decision: "approve" | "reject") {
  if (!isRecord(body) || !keys(body, ["format", "terms", "sha256", "blocked", "decision", "reviewed_ms", "equivalent"])) return false;
  const terms = body.terms;
  return body.format === "pair-review/v1" && body.sha256 === pair.review_sha256 && body.decision === decision &&
    Array.isArray(body.blocked) && stamp(body.reviewed_ms) && (body.reviewed_ms as number) > 0 &&
    body.equivalent === (decision === "approve") && (decision === "reject" || body.blocked.length === 0) &&
    isRecord(terms) && VENUES.every(v => isRecord(terms[v]) && (terms[v] as Record<string, unknown>).market_id === pair[v]);
}

function readLeg(v: unknown, venue: Venue, side: "yes" | "no", requested: string): Leg | null {
  if (!isRecord(v) || v.side !== side || !Object.hasOwn(LEG_REASON, String(v.status))) return null;
  if (v.status !== "filled" && v.status !== "partial") {
    const names = ["side", "filled", "status", "debit", "fee", ...(v.status === "quote_only" ? ["quoted_price"] : [])];
    return keys(v, names) && v.filled === "0" && v.fee === null && v.debit === null &&
      (v.status !== "quote_only" || exact([v.quoted_price])) ? v as Leg : null;
  }
  if (!keys(v, ["side", "status", "filled", "notional", "fee", "debit", "levels", "currency", "fee_model", "fee_schedule", "depth_ms"]) ||
    v.currency !== CASH[venue] || typeof v.fee_model !== "string" || !stamp(v.depth_ms) ||
    !readSchedule(v.fee_schedule, venue) || !Array.isArray(v.levels) || !v.levels.length) return null;
  const levels = v.levels as unknown[];
  if (!levels.every(l => isRecord(l) && keys(l, ["price", "quantity", "fee", "debit"]))) return null;
  const rows = levels as Record<string, unknown>[];
  const numbers = exact([requested, v.filled, v.notional, v.fee, v.debit, ...rows.flatMap(l => [l.quantity, l.fee, l.debit])]);
  if (!numbers) return null;
  const [want, filled, notional, fee, debit, ...each] = numbers;
  const sum = (offset: number) => each.filter((_, i) => i % 3 === offset).reduce((a, b) => a + b, 0n);
  // The levels add up to the leg, and the leg's debit is its notional plus its fee.
  return filled > 0n && filled <= want && (v.status === "filled") === (filled === want) && debit === notional + fee &&
    sum(0) === filled && sum(1) === fee && sum(2) === debit ? v as Leg : null;
}

/** The study's answer, checked against the request that asked for it. Never throws. */
function readStudy(body: unknown, ask: { digest: string; at_ms: number; quantity: string; side: "yes" | "no" }): Study | null {
  try {
    if (!isRecord(body) || !keys(body, ["format", "basis", "at_ms", "requested", "review_sha256", "input_sha256", "legs",
      "matched", "unmatched", "result_sha256"]) || body.format !== "paired-research/v1" || body.at_ms !== ask.at_ms ||
      body.review_sha256 !== ask.digest || !HEX.test(String(body.input_sha256)) || !HEX.test(String(body.result_sha256)) ||
      !isRecord(body.legs) || !keys(body.legs, VENUES) || !isRecord(body.unmatched) || !keys(body.unmatched, VENUES)) return null;
    const requested = exact([body.requested, ask.quantity]);
    if (!requested || requested[0] !== requested[1]) return null;
    const legs = body.legs as Record<Venue, unknown>;
    const k = readLeg(legs.kalshi, "kalshi", ask.side, String(body.requested));
    const p = readLeg(legs.polymarket, "polymarket", other(ask.side), String(body.requested));
    const unmatched = body.unmatched as Record<Venue, unknown>;
    const numbers = k && p && exact([k.filled, p.filled, body.matched, unmatched.kalshi, unmatched.polymarket]);
    if (!numbers) return null;
    const [fk, fp, matched, uk, up] = numbers;
    const least = fk < fp ? fk : fp;
    const quoted = k.status === "quote_only" || p.status === "quote_only";
    const basis = quoted ? "quote_only" : matched > 0n ? "recorded_depth" : "unmatched";
    // The matched quantity is the smaller leg. The rest of each leg has no partner.
    return matched === least && uk === fk - matched && up === fp - matched && body.basis === basis ? body as Study : null;
  } catch {
    return null;
  }
}

type Route = "candidates" | "rule-review" | "paired-simulation";
class Refused extends Error {
  constructor(message: string, readonly status = 0) { super(message); }
}
const UNREACHABLE = "Krellbot did not answer. Check that the workstation is running, then try again.";
const UNREADABLE = "Krellbot sent an answer this page could not check, so nothing from it is shown.";
const UNCONFIRMED = "Krellbot could not confirm the decision. Scan the snapshots again to see the current review.";

/** Plain words for a refusal. The server's own text is never shown. */
function refusal(route: Route, status: number, code: string) {
  // Only Tailscale answers 401: it no longer knows this login, as after a restart.
  if (status === 401) return "This page's session has ended. Reload the page and log in again.";
  // A read-only Tailscale session refuses every POST before the route runs, even a read-only scan.
  if (status === 403 && code === "remote_read_only") return "This Tailscale session is read-only, so it cannot run this research. Use a local session on this computer.";
  if (status === 403) return "This page's session has ended. Reload the page, then try again.";
  if (status === 409) return "Something changed while Krellbot was working. Scan the snapshots again.";
  if (status === 413) return route === "candidates" ? "This batch is too large. Use a file of at most 2 MiB." : "These terms or captures are too large to send.";
  if (status === 503) return "Krellbot is busy or unavailable. Try again shortly.";
  if (status === 400) {
    if (route === "candidates") return "Krellbot could not read these snapshots. Compare the file with the example format.";
    // The review route also answers 400 when saving fails, possibly after the review file was replaced.
    if (route === "rule-review") return "Krellbot refused this decision or could not finish saving it. Scan the snapshots again to see whether it was saved, and check both sets of terms.";
    return "Krellbot could not run this study. Check the number of contracts, then try again.";
  }
  return "Krellbot could not finish this request. Try again.";
}

async function post(route: Route, body: string, signal: AbortSignal): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch("/api/v1/research/" + route, {
      method: "POST", credentials: "same-origin", cache: "no-store", redirect: "error", signal,
      headers: { "X-Krellbot-CSRF": getCsrf(), "Content-Type": "application/json" }, body,
    });
  } catch (cause) {
    if (signal.aborted) throw cause;
    throw new Refused(UNREACHABLE);
  }
  if (!response.ok) {
    let code = "";
    if (response.status === 403) {
      const refused: unknown = await response.json().catch(() => null);
      if (isRecord(refused) && typeof refused.code === "string") code = refused.code;
    }
    throw new Refused(refusal(route, response.status, code), response.status);
  }
  try {
    return await response.json();
  } catch (cause) {
    if (signal.aborted) throw cause;
    throw new Refused(UNREADABLE, response.status);
  }
}

function FeeTerms({ schedule, venue }: { schedule: Schedule | null | undefined; venue: Venue }) {
  if (!schedule) return null;
  if (venue === "polymarket") return <> · fee rate {feeTerm(schedule.rate)}</>;
  return <>
    {schedule.waiver_until_ms && <> · <strong>fee waived until {utc(Number(schedule.waiver_until_ms))}</strong></>}
    {schedule.valid_until_ms && <> · fee terms change at {utc(Number(schedule.valid_until_ms))}</>}
  </>;
}

function Offer({ outcome, side, venue }: { outcome: Outcome; side: string; venue: Venue }) {
  if (!("ask" in outcome)) return <p>{side} · no quote: {DEPTH_REASON[outcome.status]}</p>;
  const cash = CASH[venue];
  return <p>{side} · ask {outcome.ask} {cash} · {outcome.status === "estimated"
    ? <>one order of {outcome.minimum} costs {outcome.cost} {cash}, fee {outcome.fee} {cash}<FeeTerms schedule={outcome.fee_schedule} venue={venue} /></>
    : <>cost unknown: {FEE_REASON[outcome.status]}</>}</p>;
}

function Terms({ venue, row, pair }: { venue: Venue; row: Row; pair: Candidate }) {
  const quotes = pair.quotes[venue];
  const current = quotes.status === "current";
  const side = pair.declared_orientation[venue];
  return <section aria-label={NAME[venue] + " terms"}>
    <h3>{NAME[venue]} · {row.terms.market_id}</h3>
    <p>{row.title}</p>
    <p className="market-note">{current
      ? `Capture current. Its ${venue === "kalshi" ? "rule text and close time match" : "rule text, source and close time match"} these terms. The other terms are declarations.`
      : `Capture not current: ${VENUE_REASON[quotes.status]}. None of these terms are checked.`}</p>
    <h4>Declared terms</h4>
    <dl>{FIELDS.map(field => {
      const value = row.terms[field];
      const shown = field === "orientation" ? (side ? side.toUpperCase() : "Unknown")
        : field === "cutoff_ms" ? (stamp(value) && (value as number) > 0 ? utc(value as number) : "Unknown")
        : typeof value === "string" && value.trim() ? value : "Unknown";
      return <div key={field}><dt>{LABEL[field]}{current && CHECKED[venue].includes(field) ? " · matches the capture" : " · declared"}</dt>
        <dd>{shown}</dd></div>;
    })}</dl>
    <h4>Quotes · price without size</h4>
    {"yes" in quotes
      ? <><Offer outcome={quotes.yes} side="YES" venue={venue} /><Offer outcome={quotes.no} side="NO" venue={venue} /></>
      : <p>No quotes: {VENUE_REASON[quotes.status]}.</p>}
  </section>;
}

function StudyResult({ study }: { study: Study }) {
  const open = VENUES.filter(v => study.unmatched[v] !== "0");
  return <section className="pair-study-result" aria-label="Paired simulation">
    <h3>{study.matched} matched · {open.length
      ? open.map(v => `${study.unmatched[v]} unmatched on ${NAME[v]}`).join(" · ")
      : "none unmatched"}</h3>
    <div className="pair-study-grid">{VENUES.map(v => {
      const leg = study.legs[v];
      return <div key={v}>
        <h4>{NAME[v]} · {leg.side.toUpperCase()} · {LEG_REASON[leg.status]}</h4>
        <p>{leg.filled} of {study.requested} filled in simulation · <strong>{study.unmatched[v]} unmatched</strong></p>
        <p>{leg.debit === null ? "No cost" : <>Cost {leg.debit} {CASH[v]}, fee {leg.fee} {CASH[v]}</>}
          <FeeTerms schedule={leg.fee_schedule} venue={v} /></p>
      </div>;
    })}</div>
    {open.map(v => <p key={v} className="market-caution">{study.unmatched[v]} {NAME[v]} {study.unmatched[v] === "1"
      ? "contract has" : "contracts have"} no partner on {NAME[v === "kalshi" ? "polymarket" : "kalshi"]}. They would
      stay exposed on their own.</p>)}
    {study.basis === "quote_only" && <p className="market-caution">A leg had only a quote, so nothing is known about size.</p>}
    <p className="market-note">Each leg bought from its own recorded book. USD and pUSD stay separate and are never added.
      No order was placed and no paper account changed.</p>
    <p className="market-note">Study digest <code>{study.result_sha256}</code></p>
  </section>;
}

export function PairStudy() {
  const bodyId = useId();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<Pending | null>(null);
  const [failure, setFailure] = useState("");
  const [notice, setNotice] = useState("");
  const [source, setSource] = useState<Source>();
  const [items, setItems] = useState<Candidate[]>();
  const [activeKey, setActiveKey] = useState<string>();
  const [confirming, setConfirming] = useState(false);
  const [checked, setChecked] = useState(false);
  const [quantity, setQuantity] = useState("5");
  const [side, setSide] = useState<"yes" | "no">("yes");
  const [study, setStudy] = useState<Study>();
  // A ref, not state: two presses in one frame both see the same state.
  const pending = useRef<Pending | null>(null);
  const running = useRef<AbortController | null>(null);
  const focusNext = useRef<"list" | "notice" | "confirm" | "approve" | "failure" | null>(null);
  const listRef = useRef<HTMLHeadingElement>(null);
  const noticeRef = useRef<HTMLParagraphElement>(null);
  const confirmRef = useRef<HTMLHeadingElement>(null);
  const approveRef = useRef<HTMLButtonElement>(null);
  const failureRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => () => running.current?.abort(), []);
  // Before paint, so keyboard users never sit on the page body while the next step is visible.
  useLayoutEffect(() => {
    const target = focusNext.current;
    if (!target) return;
    const element = { list: listRef, notice: noticeRef, confirm: confirmRef, approve: approveRef, failure: failureRef }[target].current;
    if (element) {
      focusNext.current = null;
      element.focus();
    }
  });

  function begin(kind: Pending) {
    running.current?.abort();
    const controller = new AbortController();
    running.current = controller;
    pending.current = kind;
    setBusy(kind);
    return controller;
  }
  function end(controller: AbortController) {
    if (running.current !== controller) return;
    running.current = null;
    pending.current = null;
    setBusy(null);
  }
  function stop() {
    running.current?.abort();
    running.current = null;
    pending.current = null;
    setBusy(null);
  }
  function clearPair() {
    setConfirming(false);
    setChecked(false);
    setStudy(undefined);
    setFailure("");
    setNotice("");
  }
  function reset() {
    stop();
    clearPair();
    setSource(undefined);
    setItems(undefined);
    setActiveKey(undefined);
  }

  const active = items?.find(c => pairKey(c) === activeKey);
  const rows = active && source ? VENUES.map(v => source.batch[v].find(r => r.terms.market_id === active[v])!) : undefined;

  async function scan(next: Source, keep?: string, done = "", focus: "list" | "notice" | null = null) {
    const controller = begin("scan");
    setSource(next);
    setFailure("");
    try {
      const body = await post("candidates", next.raw, controller.signal);
      if (controller.signal.aborted) return;
      const list = readCandidates(body, next.batch);
      if (!list) throw new Refused(UNREADABLE);
      setItems(list);
      setActiveKey(keep && list.some(c => pairKey(c) === keep) ? keep : undefined);
      setNotice(done);
      focusNext.current = focus;
    } catch (cause) {
      if (controller.signal.aborted) return;
      setItems(undefined);
      setActiveKey(undefined);
      setFailure(cause instanceof Refused ? cause.message : UNREADABLE);
      if (focus) focusNext.current = "failure";
    } finally {
      end(controller);
    }
  }

  async function load(file?: File) {
    // A decision in flight must finish first, so its outcome is read back by the next scan.
    if (pending.current === "review") return;
    reset();
    let raw = JSON.stringify(example);
    if (file) {
      if (!file.size || file.size > LIMIT) {
        setFailure("Choose a JSON batch between 1 byte and 2 MiB.");
        return;
      }
      const controller = begin("scan");
      try {
        raw = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
      } catch {
        if (!controller.signal.aborted) setFailure("This file is not UTF-8 text. Choose a JSON batch.");
        end(controller);
        return;
      }
      if (controller.signal.aborted) return;
      end(controller);
    }
    const batch = readBatch(raw);
    if (!batch) {
      setFailure("This file is not a batch this page can read. Compare it with the example format.");
      return;
    }
    // The server reads the original bytes, so a repeated key or another JSON trick is refused there.
    await scan({ raw, batch, synthetic: !file });
  }

  function choose(c: Candidate) {
    if (pending.current) return;
    clearPair();
    setActiveKey(pairKey(c));
  }

  function changed() {
    if (pending.current === "study") stop();
    setStudy(undefined);
  }

  async function decide(decision: "approve" | "reject") {
    if (pending.current || !active || !source) return;
    if (decision === "approve" && (!checked || active.blocked.length || active.review === "approve")) return;
    const pair = active;
    const from = source;
    const controller = begin("review");
    setFailure("");
    setNotice("");
    setStudy(undefined);
    try {
      const body = await post("rule-review", JSON.stringify({
        contracts: { kalshi: rows![0].terms, polymarket: rows![1].terms }, sha256: pair.review_sha256, decision,
      }), controller.signal);
      if (controller.signal.aborted) return;
      if (!readDecision(body, pair, decision)) throw new Refused(UNCONFIRMED);
    } catch (cause) {
      if (controller.signal.aborted) return;
      end(controller);
      if (cause instanceof Refused && [401, 403, 413].includes(cause.status)) {
        // Refused before any review was read or written.
        setFailure(cause.message);
        return;
      }
      // The decision may or may not be saved, even after a 400. Hide the list until the next scan reads the reviews again.
      setItems(undefined);
      setActiveKey(undefined);
      setConfirming(false);
      setFailure(cause instanceof Refused && cause.status === 400 ? cause.message : UNCONFIRMED);
      focusNext.current = "failure";
      return;
    }
    end(controller);
    // The confirmation stays until the scan answers, so focus has somewhere to stay meanwhile.
    if (decision === "approve") await scan(from, pairKey(pair), "Approved. The decision covers only this digest.", "notice");
    else await scan(from, undefined, "Rejected. Later scans hide this pair.", "list");
    setConfirming(false);
    setChecked(false);
  }

  async function simulate() {
    if (pending.current || !active || !canStudy(active) || !source || !rows) return;
    const amount = quantity.trim();
    const value = exact([amount]);
    if (!value || value[0] === 0n) {
      setStudy(undefined);
      setFailure("Enter a positive number of contracts, such as 5.");
      return;
    }
    const ask = { digest: active.review_sha256, at_ms: source.batch.at_ms, quantity: amount, side };
    const controller = begin("study");
    setFailure("");
    setNotice("");
    setStudy(undefined);
    try {
      const body = await post("paired-simulation", JSON.stringify({
        contracts: { kalshi: rows[0].terms, polymarket: rows[1].terms },
        observations: { kalshi: rows[0].frame, polymarket: rows[1].frame },
        at_ms: ask.at_ms, quantity: amount, kalshi_side: side,
      }), controller.signal);
      if (controller.signal.aborted) return;
      const report = readStudy(body, ask);
      if (!report) throw new Refused(UNREADABLE);
      setStudy(report);
    } catch (cause) {
      if (!controller.signal.aborted) setFailure(cause instanceof Refused ? cause.message : UNREADABLE);
    } finally {
      end(controller);
    }
  }

  function toggle() {
    // Closing forgets everything, so reopening always starts from a fresh scan.
    reset();
    setOpen(!open);
  }

  const action = (label: ReactNode, onClick: () => void, extra: { ref?: Ref<HTMLButtonElement>; disabled?: boolean } = {}) =>
    <button type="button" ref={extra.ref} disabled={extra.disabled} aria-disabled={busy !== null} onClick={onClick}>{label}</button>;

  return <section className="market-panel pair-study" aria-label="Cross-venue research" aria-busy={busy !== null}>
    <h2><button type="button" aria-expanded={open} aria-controls={open ? bodyId : undefined} onClick={toggle}>Compare two venues</button></h2>
    {open && <div id={bodyId} className="pair-study-body">
      <p>Compare a Kalshi question with a Polymarket question from your own snapshots. A title match only suggests
        a pair to review. Krellbot calls two contracts the same bet only after you approve their exact terms, both
        captures pass the study's checks and one direction has a quoted ask on each venue. Nothing here places an
        order.</p>
      <p className="market-caution">Real venues word their rules differently, so no unedited Kalshi and Polymarket pair
        can be approved yet. Approval needs the same rule text on both sides. The example is synthetic.</p>
      <div className="market-controls">
        {action("Try synthetic example", () => void load())}
        <label className="market-field">Contract snapshots
          <input type="file" accept=".json,application/json" disabled={busy === "review"} onChange={event => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (file) void load(file);
          }} />
        </label>
      </div>
      <p className="market-note">Use a JSON batch of at most 2 MiB with up to 16 contracts per venue. Files stay on this
        computer.{" "}<a href={"data:application/json;charset=utf-8," + encodeURIComponent(JSON.stringify(example, null, 2))}
          download="synthetic-pair.json">Download example format</a></p>
      {busy && <p role="status" className="market-note">{{ scan: "Scanning the snapshots…", review: "Saving the decision…", study: "Running the study…" }[busy]}</p>}
      {failure && <p role="alert" ref={failureRef} tabIndex={-1}>{failure}</p>}
      {failure && source && !items && !busy && action("Scan again", () => void scan(source, undefined, "", "list"))}
      {items && source && <>
        <h3 ref={listRef} tabIndex={-1}>{source.synthetic ? "Synthetic example" : "Unverified local snapshots"} · {items.length} {items.length === 1 ? "candidate" : "candidates"}</h3>
        <p className="market-note">Reference time {utc(source.batch.at_ms)}. Checks and quotes are as of this time, not now.</p>
        {!items.length && <p>No pairs to review. Rejected and excluded pairs are left out, and so are titles whose numbers differ.</p>}
        <div className="market-controls">{items.map(c =>
          <button key={c.review_sha256} type="button" aria-pressed={pairKey(c) === activeKey} aria-disabled={busy !== null}
            onClick={() => choose(c)}>Review {c.kalshi} and {c.polymarket}</button>)}
        </div>
      </>}
      {notice && <p role="status" ref={noticeRef} tabIndex={-1}>{notice}</p>}
      {active && rows && <div className="pair-study-pair">
        <p>Shared title words: {active.shared_words.join(", ")}. Titles only suggest a pair.</p>
        <div className="pair-study-grid">{VENUES.map((v, i) => <Terms key={v} venue={v} row={rows[i]} pair={active} />)}</div>
        <p className="market-note">Pair digest <code>{active.review_sha256}</code> · {REVIEW[active.review]}</p>
        {sameBet(active)
          ? <p><strong>Same bet.</strong> These exact terms are approved, both captures are current and one direction
            has a quoted ask on each venue.</p>
          : <p><strong>Not shown to be the same bet.</strong> {active.review === "approve"
            ? `These exact terms are approved, but ${hold(active)}.`
            : "Approve the exact terms first. Both captures must be current."}</p>}
        {!active.blocked.length && !opposing(active.quotes) && <p className="market-caution">No quoted opposing asks:
          neither direction has a quoted ask on both venues. Approval cannot supply a price. A study of an approved pair
          still shows what each leg would fill, if anything, and what would stay unmatched.</p>}
        {active.blocked.length > 0 && <div className="market-caution">
          <p>{active.review === "approve" ? "Not the same bet yet:" : "Approval is blocked:"}</p>
          <ul>{active.blocked.map(code => <li key={code}>{code === "unverified_frame"
            ? "A capture is missing or not current."
            : `${LABEL[code as Field]} is unknown or differs between the venues.`}</li>)}</ul>
        </div>}
        {!active.blocked.length && active.review !== "approve" && (confirming
          ? <div className="pair-study-confirm" role="group" aria-labelledby={bodyId + "-confirm"}>
            <h4 id={bodyId + "-confirm"} ref={confirmRef} tabIndex={-1}>Approve these exact terms?</h4>
            <p>This approves digest <code>{active.review_sha256}</code> for {active.kalshi} and {active.polymarket}
              only. Any change to either set of terms needs a new review. Nothing is ordered.</p>
            <label><input type="checkbox" checked={checked} onChange={event => setChecked(event.target.checked)} />
              {" "}I checked both sets of terms against the venues' own rules and approve this digest.</label>
            <div className="market-controls">
              {action("Confirm approval", () => void decide("approve"), { disabled: !checked })}
              {action("Cancel", () => {
                if (pending.current) return;
                setConfirming(false);
                setChecked(false);
                focusNext.current = "approve";
              })}
            </div>
          </div>
          : action("Approve exact terms…", () => {
            if (pending.current) return;
            setFailure("");
            setConfirming(true);
            focusNext.current = "confirm";
          }, { ref: approveRef }))}
        {canStudy(active) && <form className="market-controls pair-study-form" onSubmit={event => {
          event.preventDefault();
          void simulate();
        }}>
          <label className="market-field">Kalshi side
            <select value={side} onChange={event => { changed(); setSide(event.target.value === "no" ? "no" : "yes"); }}>
              <option value="yes">YES, with Polymarket NO</option>
              <option value="no">NO, with Polymarket YES</option>
            </select>
          </label>
          <label className="market-field">Contracts per leg
            <input inputMode="decimal" value={quantity} onChange={event => { changed(); setQuantity(event.target.value); }} />
          </label>
          <button type="submit" aria-disabled={busy !== null}>Simulate pair</button>
        </form>}
        {canStudy(active) && <p className="market-note">Each leg buys from its own recorded book, so one leg can fill
          less than the other.</p>}
        {action(active.review === "approve" ? "Reject and revoke this pair" : "Reject this pair", () => void decide("reject"))}
        {study && <StudyResult study={study} />}
      </div>}
    </div>}
  </section>;
}

import { useEffect, useId, useLayoutEffect, useRef, useState, type ChangeEvent, type ReactNode, type RefObject } from "react";
import { getCsrf } from "../../session";
import "./WalletResearch.css";

/** The local wallet routes (docs/wallet-research.md). An address only ever travels in a POST body to them. */
const ROUTE = "/api/v1/prediction-wallets";
/** What those routes keep and read. */
const MAX_WALLETS = 8;
const MAX_TRADES = 500;
const MAX_RECEIVED = 100;
const FIRST_S = 1_577_836_800; // 2020-01-01 UTC. The routes save no trade dated earlier.
const LAST_MS = 253_402_300_799_999; // The last millisecond of the year 9999.
const PAGE = 10;
const ADDRESS = /^0x[0-9a-fA-F]{40}$/;
const MARKET = /^[1-9][0-9]{0,19}$/;
/** The settings an experiment takes, as whole numbers in these ranges. */
const BOUNDS = { capital: [1, 1_000_000], fraction_percent: [1, 100], delay_seconds: [0, 3600], limit_cents: [0, 25] } as const;
/** How each timing decides when a trade became known. The second is an assumption no local read supports (ADR 0614). */
const VISIBILITY = { observed: "first_local_read", historical: "assumed_end_of_source_second" } as const;
/** Why the experiment skipped a saved trade. */
const SKIPS = {
  no_history: "None of the newest 500 captures of this contract that the experiment read was taken by the time the trade became eligible.",
  no_later_book: "No capture of this contract after the trade became eligible yet. Record the next book, then replay again.",
  gap: "The captures around this trade have a gap, or are 30 seconds or more apart.",
  rule_change: "The contract's rules or data source changed between the captures.",
  different_condition: "This trade was on a different contract.",
  unknown_token: "The traded token is neither recorded outcome of this contract.",
  ambiguous_sequence: "Another saved trade on the same contract as this one has the same second, so their order is unknown.",
  market_unavailable: "At that capture the market was closed, disputed or resolved, not open to trading, or did not pay 1 pUSD a contract.",
  fees_unknown: "The capture did not record the fee schedule.",
  missing_depth: "No recorded depth on the side this trade needs.",
  stale_book: "The book was not newer than the trade's eligible time, or the book or market data was over 60 seconds old when captured.",
  invalid_book: "The recorded book could not be verified.",
  below_minimum: "The copied size is below the contract's minimum.",
  limit_exceeded: "The best recorded price was past the price limit.",
  pending_fill: "An earlier copy's book had not arrived, so the cash or contracts it held could not fund this trade.",
  depth_exhausted: "Earlier copies had already used the recorded depth.",
  insufficient_available_cash: "Not enough paper cash that an earlier copy was not already holding.",
  insufficient_owned_contracts: "This paper account does not hold enough contracts to sell.",
  other_leg_held: "This paper account holds the other outcome.",
  off_grid_depth: "The recorded book has a price off the contract's price steps.",
};
const PARTIAL = "Only part of the copied size could fill at the recorded depth.";
const STATUS = { filled: "Simulated fill", partial: "Simulated partial fill", skipped: "Skipped" };

type Trade = {
  sha256: string; side: "BUY" | "SELL"; price: string; size: string; asset: string;
  timestamp: number; first_seen_ms: number; transactionHash: string; conditionId: string;
};
type Wallet = { address: string; history_sha256: string; last_read_ms: number | null; received: number; trades: Trade[] };
type Change = { action: "track" | "refresh" | "remove"; address: string };
type Timing = keyof typeof VISIBILITY;
type Settings = {
  market_id: string; timing: Timing; history_sha256: string;
  capital: number; fraction_percent: number; delay_seconds: number; limit_cents: number;
};
type Fill = { quantity: string; price: string; fee: string };
type Receipt = {
  trade_sha256: string; side: "BUY" | "SELL"; status: keyof typeof STATUS; reason: keyof typeof SKIPS | "insufficient_depth" | null;
  leg: "yes" | "no" | null; source_price: string; source_quantity: string; source_ms: number; eligible_ms: number;
  book_ms: number | null; filled: string; fee: string; requested?: string; source?: string; fills?: Fill[];
};
type Result = Settings & {
  cash: string; fees: string; position: { quantity: string; leg: "yes" | "no" } | null;
  receipts: Receipt[]; recording_sha256: string; result_sha256: string;
};
/** A problem to show. Each one gets its own id, so the same words a second time are a new alert. */
type Problem = { text: string; id: number };

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const hash = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{64}$/.test(v);
const identifier = (v: unknown) => typeof v === "string" && /^0x[0-9a-f]{64}$/.test(v);
/** A decimal string as the workstation writes it. It is shown as received and never turned into a number. */
const decimal = (v: unknown): v is string => typeof v === "string" && /^\d+(\.\d+)?$/.test(v);
const zero = (v: string) => /^0+(\.0+)?$/.test(v);
const moment = (v: unknown): v is number => Number.isSafeInteger(v) && (v as number) > 0 && (v as number) <= LAST_MS;
const count = (v: unknown, most: number): v is number => Number.isSafeInteger(v) && (v as number) >= 0 && (v as number) <= most;
const plural = (n: number, one: string, many = one + "s") => n.toLocaleString("en") + " " + (n === 1 ? one : many);
/** Polymarket's trade time. Its feed gives whole seconds, so no finer part is shown. */
const providerTime = (ms: number) => new Date(ms).toISOString().slice(0, 19).replace("T", " ") + " UTC";
/** A moment read by this computer's clock, to the millisecond. */
const localTime = (ms: number) => new Date(ms).toISOString().slice(0, 23).replace("T", " ") + " UTC";

function validTrade(t: unknown, lastRead: number): t is Trade {
  return isObject(t) && hash(t.sha256) && (t.side === "BUY" || t.side === "SELL") && decimal(t.price) && decimal(t.size)
    && typeof t.asset === "string" && /^[1-9][0-9]{0,77}$/.test(t.asset) && identifier(t.conditionId)
    && identifier(t.transactionHash) && Number.isSafeInteger(t.timestamp) && (t.timestamp as number) >= FIRST_S
    && moment((t.timestamp as number) * 1000) && moment(t.first_seen_ms) && t.first_seen_ms <= lastRead;
}

function validWallet(w: unknown): w is Wallet {
  if (!isObject(w) || typeof w.address !== "string" || !/^0x[0-9a-f]{40}$/.test(w.address) || !hash(w.history_sha256)
    || !count(w.received, MAX_RECEIVED) || !Array.isArray(w.trades) || w.trades.length > MAX_TRADES) return false;
  const lastRead = w.last_read_ms;
  // An address never refreshed has nothing saved.
  if (lastRead === null) return w.trades.length === 0 && w.received === 0;
  return moment(lastRead) && w.trades.every(t => validTrade(t, lastRead))
    && new Set(w.trades.map(t => (t as Trade).sha256)).size === w.trades.length;
}

/** The saved wallets, or null when any part of the answer is unreadable. */
function readWallets(v: unknown): Wallet[] | null {
  if (!isObject(v) || v.version !== 1 || !Array.isArray(v.wallets) || v.wallets.length > MAX_WALLETS
    || !v.wallets.every(validWallet)) return null;
  const wallets = v.wallets as Wallet[];
  return new Set(wallets.map(w => w.address)).size === wallets.length ? wallets : null;
}

/** A change answers with the saved wallets after it, which must show what was asked. */
function answers(wallets: Wallet[], change: Change) {
  const saved = wallets.find(w => w.address === change.address.toLowerCase());
  if (change.action === "remove") return saved === undefined;
  return saved !== undefined && (change.action === "track" || saved.last_read_ms !== null);
}

function validReceipt(row: Record<string, unknown>, trade: Trade, settings: Settings): boolean {
  // Never inside the trade's second, and with observed timing never before this computer first saw the trade.
  const eligible = Math.max(trade.timestamp * 1000 + 999, settings.timing === "observed" ? trade.first_seen_ms : 0)
    + settings.delay_seconds * 1000;
  const { book_ms: book, fills } = row;
  if (row.side !== trade.side || row.source_price !== trade.price || row.source_quantity !== trade.size
    || row.source_ms !== trade.timestamp * 1000 || row.first_seen_ms !== trade.first_seen_ms || row.eligible_ms !== eligible
    || !(row.leg === null || row.leg === "yes" || row.leg === "no") || !(book === null || moment(book))
    || !decimal(row.filled) || !decimal(row.fee) || (row.requested !== undefined && !decimal(row.requested))
    || (row.source !== undefined && typeof row.source !== "string")) return false;
  if (row.status === "skipped") {
    return typeof row.reason === "string" && Object.hasOwn(SKIPS, row.reason) && zero(row.filled) && zero(row.fee)
      && fills === undefined;
  }
  if (row.status !== "filled" && row.status !== "partial") return false;
  // A fill needs a book captured after the trade became eligible.
  return row.reason === (row.status === "partial" ? "insufficient_depth" : null) && row.leg !== null
    && moment(book) && book > eligible && decimal(row.requested) && Array.isArray(fills) && fills.length > 0
    && fills.every(f => isObject(f) && decimal(f.quantity) && decimal(f.price) && decimal(f.fee));
}

/** The experiment's result, or null when it is not one receipt per saved trade under the settings sent. */
function readResult(v: unknown, settings: Settings, wallet: Wallet): Result | null {
  if (!isObject(v) || v.basis !== "paper_copy_v1" || v.cash_currency !== "pUSD" || typeof v.label !== "string"
    || v.visibility !== VISIBILITY[settings.timing] || !decimal(v.cash) || !decimal(v.fees)
    || !hash(v.recording_sha256) || !hash(v.result_sha256)
    || !(Object.keys(settings) as (keyof Settings)[]).every(key => v[key] === settings[key])) return null;
  const { position, receipts } = v;
  if (position !== null && !(isObject(position) && decimal(position.quantity)
    && (position.leg === "yes" || position.leg === "no"))) return null;
  const trades = new Map(wallet.trades.map(t => [t.sha256, t]));
  if (!Array.isArray(receipts) || receipts.length !== trades.size) return null;
  for (const row of receipts) {
    const trade = isObject(row) && typeof row.trade_sha256 === "string" ? trades.get(row.trade_sha256) : undefined;
    if (!trade || !validReceipt(row, trade, settings)) return null;
    trades.delete(trade.sha256);
  }
  return v as unknown as Result;
}

/** The workstation refused. `text` is its own fixed message, or null when the refusal carried none. */
class Refusal extends Error {
  constructor(readonly text: string | null) { super(text ?? ""); }
}
/** The answer does not match what was asked. */
class Mismatch extends Error {}
/** No answer arrived. */
class NoAnswer extends Error {}

const words = (v: unknown): v is string => typeof v === "string" && v.trim() !== "" && v.length <= 300;

/** The workstation's fixed message for a refusal. Its routes name it under `error`, a read-only Tailscale session at the top. */
function refusal(status: number, data: unknown): string | null {
  if (isObject(data) && isObject(data.error) && typeof data.error.code === "string" && words(data.error.message))
    return data.error.message;
  if (status === 403 && isObject(data) && data.code === "remote_read_only" && words(data.message)) return data.message;
  // The session checks send no message of their own.
  if (status === 401 || status === 403) return "Reconnect to the workstation and try again.";
  return null;
}

async function send(path: string, signal: AbortSignal, body?: object): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(ROUTE + path, {
      cache: "no-store", credentials: "same-origin", redirect: "error", signal,
      ...(body && {
        method: "POST", body: JSON.stringify(body),
        headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
      }),
    });
  } catch (cause) {
    if (signal.aborted) throw cause;
    throw new NoAnswer();
  }
  if (!response.ok) throw new Refusal(refusal(response.status, await response.json().catch(() => null)));
  // A body cut off mid-read is no answer. A whole body that is not JSON is not this answer.
  let text: string;
  try {
    text = await response.text();
  } catch (cause) {
    if (signal.aborted) throw cause;
    throw new NoAnswer();
  }
  try {
    return JSON.parse(text);
  } catch {
    throw new Mismatch();
  }
}

type Step = "read" | "change" | "copy";
/** What the page says for an answer it cannot use. It names no cause, so it never blames the wallet. */
const UNUSABLE: Record<Step, string> = {
  read: "The workstation's answer could not be used, so nothing from it is shown. Try again.",
  change: "The workstation's answer could not be used, so nothing from it is shown. Reload saved wallets to see what was saved.",
  copy: "The workstation's answer could not be used, so no result is shown. Replay again.",
};
const UNANSWERED: Record<Step, string> = {
  read: "The workstation did not answer. Check that it is running, then try again.",
  change: "The workstation did not answer. Check that it is running, then reload saved wallets to see what was saved.",
  copy: "The workstation did not answer, so no result is shown. Check that it is running, then replay again.",
};

function failure(error: unknown, step: Step) {
  if (error instanceof Refusal && error.text !== null) return error.text;
  return error instanceof NoAnswer ? UNANSWERED[step] : UNUSABLE[step];
}

/**
 * Focus moves in the commit that shows its target, and only if the person has not moved it out of `box`.
 * Returns the setter: pass a function that finds the target once it is shown.
 */
function useFocusNext(box: RefObject<HTMLElement | null>) {
  const next = useRef<(() => HTMLElement | null | undefined) | null>(null);
  useLayoutEffect(() => {
    const target = next.current?.();
    next.current = null;
    const active = document.activeElement;
    if (target && (!active || active === document.body || box.current?.contains(active))) target.focus();
  });
  return (find: () => HTMLElement | null | undefined) => { next.current = find; };
}

function Pages<T>({ items, noun, render }: { items: T[]; noun: string; render: (item: T) => ReactNode }) {
  const [offset, setOffset] = useState(0);
  const range = useRef<HTMLSpanElement>(null);
  // A button can turn off under focus at either end, so focus moves to the range it changed.
  const turn = (to: number) => { setOffset(to); range.current?.focus(); };
  return <>
    {items.length > PAGE && <div className="market-controls market-pagination">
      <button type="button" disabled={offset === 0} onClick={() => turn(offset - PAGE)}>Previous {noun}</button>
      <span ref={range} tabIndex={-1}>{noun.charAt(0).toUpperCase() + noun.slice(1)} {offset + 1}–{Math.min(offset + PAGE, items.length)} of {items.length}</span>
      <button type="button" disabled={offset + PAGE >= items.length} onClick={() => turn(offset + PAGE)}>Next {noun}</button>
    </div>}
    <ol className="wallet-rows" start={offset + 1}>{items.slice(offset, offset + PAGE).map(render)}</ol>
  </>;
}

function Row({ receipt: r }: { receipt: Receipt }) {
  return <li>
    <strong>{r.side} {r.leg ? r.leg.toUpperCase() : "· outcome unknown"} · {STATUS[r.status]}</strong>
    {r.status === "partial" ? <span>{PARTIAL}</span> : r.status === "skipped" && r.reason && r.reason !== "insufficient_depth"
      && <span>{SKIPS[r.reason]}</span>}
    <span>Source trade {r.source_quantity} at {r.source_price} · {providerTime(r.source_ms)} by Polymarket's clock</span>
    <span>Eligible from {localTime(r.eligible_ms)}</span>
    {r.book_ms !== null && <span>Book captured {localTime(r.book_ms)} by this computer's clock</span>}
    {r.status !== "skipped" && <>
      <span>Simulated {r.filled} of {r.requested} filled · fee {r.fee} pUSD</span>
      <ul aria-label="Simulated fills">{r.fills?.map((fill, i) => <li key={i}>{fill.quantity} at {fill.price} · fee {fill.fee} pUSD</li>)}</ul>
    </>}
    <small>{r.source && "Capture source " + r.source + " · "}Trade fingerprint <code>{r.trade_sha256}</code></small>
  </li>;
}

function Outcome({ result: r, heading }: { result: Result; heading: RefObject<HTMLHeadingElement | null> }) {
  const id = useId();
  const tally = { filled: 0, partial: 0, skipped: 0 };
  r.receipts.forEach(row => { tally[row.status] += 1; });
  const open = r.position && !zero(r.position.quantity) ? r.position : null;
  return <section className="market-result" aria-labelledby={id}>
    <h5 id={id} tabIndex={-1} ref={heading}>Simulated copy · market {r.market_id}</h5>
    <p className="market-caution">Simulated at books recorded on this computer, in a separate paper account that is
      deleted afterwards. Not market performance or advice. No order was placed, suggested or signed, and no workstation
      balance, run or limit changed.</p>
    {r.timing === "observed"
      ? <p className="market-note">Each trade counted from the later of the end of its second and the moment this computer
        first saw it, plus {plural(r.delay_seconds, "second")} of added delay.</p>
      : <p className="market-caution">Assumed: each trade counted from the end of its second, plus
        {" " + plural(r.delay_seconds, "second")} of added delay, even before this computer saw it. No local read supports
        this, and the real publication delay is unknown.</p>}
    <p>{plural(r.receipts.length, "saved trade")}: {tally.filled} filled · {tally.partial} partly filled · {tally.skipped} skipped.
      Settings: {r.capital.toLocaleString("en")} paper pUSD · {r.fraction_percent}% of each trade ·
      {" " + plural(r.limit_cents, "cent")} of worse price allowed.</p>
    <dl className="market-facts">
      <div><dt>Simulated paper cash at the end</dt><dd>{r.cash} pUSD</dd></div>
      <div><dt>Simulated fees</dt><dd>{r.fees} pUSD</dd></div>
      <div><dt>Simulated open contracts</dt><dd>{open ? open.quantity + " " + open.leg.toUpperCase() : "None"}</dd></div>
    </dl>
    <p className="market-note">Open contracts have no assumed sale value or settlement, so cash alone does not measure
      profit. New captures or trades can change this result.</p>
    <Pages items={r.receipts} noun="receipts" render={row => <Row key={row.trade_sha256} receipt={row} />} />
    <details>
      <summary>Evidence fingerprints</summary>
      <p>Wallet history <code>{r.history_sha256}</code></p>
      <p>Captures used <code>{r.recording_sha256}</code></p>
      <p>Result <code>{r.result_sha256}</code></p>
    </details>
  </section>;
}

/** The settings as typed. */
type Fields = { market: string; capital: string; fraction: string; delay: string; limit: string };

/** Each setting as a whole number in its range, or null when the form's own checks would refuse it. */
function settingsFrom(fields: Fields, timing: Timing, history: string): Settings | null {
  // Number() reads an empty field as zero.
  const whole = (text: string) => text.trim() ? Number(text) : NaN;
  const settings: Settings = {
    market_id: fields.market.trim(), timing, history_sha256: history,
    capital: whole(fields.capital), fraction_percent: whole(fields.fraction),
    delay_seconds: whole(fields.delay), limit_cents: whole(fields.limit),
  };
  const inRange = (Object.keys(BOUNDS) as (keyof typeof BOUNDS)[]).every(key =>
    Number.isSafeInteger(settings[key]) && settings[key] >= BOUNDS[key][0] && settings[key] <= BOUNDS[key][1]);
  return inRange && MARKET.test(settings.market_id) ? settings : null;
}

function Experiment({ wallet, market }: { wallet: Wallet; market: string }) {
  const opened = MARKET.test(market) ? market : "";
  const [fields, setFields] = useState<Fields>({ market: opened, capital: "100", fraction: "100", delay: "1", limit: "1" });
  const [timing, setTiming] = useState<Timing>("observed");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result>();
  const [problem, setProblem] = useState<Problem>();
  const box = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const alert = useRef<HTMLParagraphElement>(null);
  const controller = useRef<AbortController | null>(null);
  const problems = useRef(0);
  const focusNext = useFocusNext(box);
  const note = useId();
  /** The history and open contract this last saw, and the ID it last filled in. */
  const seen = useRef({ history: wallet.history_sha256, opened, filled: opened });

  // Leaving Markets unmounts this, which drops the answer in flight.
  useEffect(() => () => { controller.current?.abort(); controller.current = null; }, []);

  // Before paint, so a stale result is never shown. A new saved history drops the result and the answer in flight but
  // keeps the settings typed. Opening another Polymarket contract fills in its ID only if the field is empty or still
  // holds the ID filled in last, so it never overwrites one the person typed. Leaving Polymarket fills in nothing.
  useLayoutEffect(() => {
    const last = seen.current;
    let stale = last.history !== wallet.history_sha256;
    seen.current = { ...last, history: wallet.history_sha256, opened };
    if (opened && opened !== last.opened && opened !== fields.market
      && (fields.market === last.filled || fields.market.trim() === "")) {
      seen.current.filled = opened;
      setFields({ ...fields, market: opened });
      stale = true;
    }
    if (stale) drop();
  });

  /** Changed settings make any answer in flight or shown stale. */
  function drop() {
    controller.current?.abort();
    controller.current = null;
    setBusy(false);
    setResult(undefined);
    setProblem(undefined);
  }

  async function run() {
    if (controller.current) return;
    const settings = settingsFrom(fields, timing, wallet.history_sha256);
    if (!settings) return;
    const ctl = new AbortController();
    controller.current = ctl;
    setBusy(true);
    setResult(undefined);
    setProblem(undefined);
    try {
      const answer = readResult(await send("/copy", ctl.signal, { ...settings, address: wallet.address }), settings, wallet);
      if (ctl.signal.aborted) return;
      if (!answer) throw new Mismatch();
      setResult(answer);
      focusNext(() => heading.current);
    } catch (error) {
      if (ctl.signal.aborted) return;
      problems.current += 1;
      setProblem({ text: failure(error, "copy"), id: problems.current });
      focusNext(() => alert.current);
    } finally {
      if (controller.current === ctl) {
        controller.current = null;
        setBusy(false);
      }
    }
  }

  /** A typed setting. The form's own change handler then drops the result. */
  const field = (name: keyof Fields) => ({
    name, value: fields[name],
    onChange: (event: ChangeEvent<HTMLInputElement>) => {
      const value = event.target.value;
      setFields(typed => ({ ...typed, [name]: value }));
    },
  });

  return <div className="wallet-experiment" ref={box}>
    <h4>Paper copy experiment</h4>
    <p className="market-note">Replays this address's saved trades against the captures of one Polymarket contract, in a new
      paper account of its own. It reads the newest 500 captures of that contract recorded on this computer, at or before
      the moment you start, and nothing from the network. Each trade needs a capture before it became eligible and the
      next capture after.</p>
    <form className="market-arm" onChange={drop}
      onSubmit={event => { event.preventDefault(); if (!busy) void run(); }}>
      <fieldset aria-describedby={note}>
        <legend>Experiment settings</legend>
        <p className="market-note" id={note}>Opening a Polymarket contract fills in its ID, unless you typed another. Use one
          that Krellbot captures, from the watchlist or the discovery feed. Changing a setting, or a refresh that saves new
          trades, clears the result. The settings stay.</p>
        <label>Polymarket market ID<input {...field("market")} required inputMode="numeric" pattern="[1-9][0-9]{0,19}"
          maxLength={20} autoComplete="off" /></label>
        <label>Trade visibility<select value={timing} onChange={event => setTiming(event.target.value as Timing)}>
          <option value="observed">When this computer first saw it</option>
          <option value="historical">Assume known at the end of its second</option>
        </select></label>
        <label>Paper capital (pUSD)<input {...field("capital")} type="number" required min={1} max={1_000_000} step={1} /></label>
        <label>Share of each trade (%)<input {...field("fraction")} type="number" required min={1} max={100} step={1} /></label>
        <label>Added delay (seconds)<input {...field("delay")} type="number" required min={0} max={3600} step={1} /></label>
        <label>Worse price allowed (cents)<input {...field("limit")} type="number" required min={0} max={25} step={1} /></label>
      </fieldset>
      {timing === "historical" && <p className="market-caution">Assumes each trade was known when its second ended, even
        before this computer saw it. No local read supports this, and the real publication delay is unknown.</p>}
      {/* A busy button stays focusable, so it is aria-disabled and guarded. */}
      <button type="submit" aria-disabled={busy || undefined}>{busy ? "Replaying…" : "Replay paper copy"}</button>
    </form>
    {/* One region, mounted throughout, so each change of its text is announced once. */}
    <div role="status" className="wallet-live">{busy && <p>Replaying the saved trades at recorded books. Hundreds of
      fills can take several seconds.</p>}</div>
    {problem && <p key={problem.id} role="alert" tabIndex={-1} ref={alert}>{problem.text}</p>}
    {result && <Outcome result={result} heading={heading} />}
  </div>;
}

function WalletItem({ wallet: w, market, busy, confirming, setConfirming, change }: {
  wallet: Wallet; market: string; busy: boolean; confirming: boolean;
  setConfirming: (open: boolean) => void; change: (change: Change) => void;
}) {
  const id = useId();
  const remove = useRef<HTMLButtonElement>(null);
  return <article className="wallet-item" aria-labelledby={id + "-address"}>
    <h3 id={id + "-address"} tabIndex={-1} data-wallet={w.address}><code>{w.address}</code></h3>
    <dl className="market-facts">
      <div><dt>Last refresh · this computer's clock</dt><dd>{w.last_read_ms === null ? "Never refreshed" : localTime(w.last_read_ms)}</dd></div>
      <div><dt>Trades in the last refresh</dt><dd>{w.last_read_ms === null ? "None read yet" : `${w.received} of at most ${MAX_RECEIVED}`}</dd></div>
      <div><dt>Trades kept</dt><dd>{w.trades.length} of at most {MAX_TRADES}</dd></div>
    </dl>
    {w.received === MAX_RECEIVED && <p className="market-caution">The last refresh returned {MAX_RECEIVED} trades, the most
      one refresh reads, so older trades it did not reach may be missing.</p>}
    {w.trades.length === MAX_TRADES && <p className="market-caution">Krellbot keeps the newest {MAX_TRADES} trades of an
      address, so older ones may have been dropped.</p>}
    <div className="market-controls">
      <button type="button" aria-describedby={id + "-refresh"} aria-disabled={busy || undefined}
        onClick={() => { if (!busy) change({ action: "refresh", address: w.address }); }}>Refresh public trades</button>
      <button type="button" className="wallet-remove--danger" aria-expanded={confirming} ref={remove}
        onClick={() => setConfirming(!confirming)}>Remove address</button>
    </div>
    <p className="market-note" id={id + "-refresh"}>Refresh sends this address to Polymarket's public trade history and reads
      up to {MAX_RECEIVED} trades. Wait 15 seconds between refreshes of one address.</p>
    {confirming && <div className="market-controls">
      <p className="market-caution">This removes the address and every trade saved for it from this computer.</p>
      {/* Cancel leaves with its area, so focus goes back to the button that opened it. */}
      <button type="button" onClick={() => { remove.current?.focus(); setConfirming(false); }}>Cancel</button>
      <button type="button" className="wallet-remove--danger" aria-disabled={busy || undefined}
        onClick={() => { if (!busy) change({ action: "remove", address: w.address }); }}>Confirm removal</button>
    </div>}
    {w.trades.length > 0 ? <>
      <details>
        <summary>Observed trades ({w.trades.length})</summary>
        <p className="market-note">Each time is as its own clock read it, so a trade time can be up to a minute later than
          its first-seen time. Identical legs of one transaction are kept once.</p>
        <Pages key={w.history_sha256} items={w.trades} noun="trades" render={t => <li key={t.sha256}>
          <strong>{t.side} {t.size} at {t.price}</strong>
          <span>Trade time {providerTime(t.timestamp * 1000)} by Polymarket's clock</span>
          <span>First seen {localTime(t.first_seen_ms)} by this computer's clock</span>
          <small>Token <code>{t.asset}</code></small>
          <small>Condition <code>{t.conditionId}</code></small>
          <small>Transaction <code>{t.transactionHash}</code></small>
          <small>Trade fingerprint <code>{t.sha256}</code></small>
        </li>} />
      </details>
      <Experiment wallet={w} market={market} />
    </> : <p className="market-note">{w.last_read_ms === null
      ? "Refresh public trades to read this address's history before an experiment."
      : "The last refresh returned no trades for this address."}</p>}
  </article>;
}

const BUSY = {
  read: "Reading the wallets saved on this computer…",
  track: "Saving the address on this computer…",
  refresh: "Reading public trades from Polymarket…",
  remove: "Removing the address and its saved trades…",
};

/** Opens on demand. Nothing is read until Open wallet research, and only Refresh public trades contacts Polymarket. */
export function WalletResearch({ market }: { market: string }) {
  const [wallets, setWallets] = useState<Wallet[]>();
  const [busy, setBusy] = useState<keyof typeof BUSY | null>(null);
  const [done, setDone] = useState("");
  const [problem, setProblem] = useState<Problem>();
  const [address, setAddress] = useState("");
  const [confirming, setConfirming] = useState("");
  const panel = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const alert = useRef<HTMLParagraphElement>(null);
  const controller = useRef<AbortController | null>(null);
  const problems = useRef(0);
  const focusNext = useFocusNext(panel);
  const noteId = useId();

  // Leaving Markets drops the answer in flight.
  useEffect(() => () => { controller.current?.abort(); controller.current = null; }, []);

  async function update(change?: Change) {
    if (controller.current) return;
    const ctl = new AbortController();
    controller.current = ctl;
    setBusy(change?.action ?? "read");
    setDone("");
    setProblem(undefined);
    try {
      const answer = readWallets(await send("", ctl.signal, change));
      if (ctl.signal.aborted) return;
      if (!answer || (change && !answers(answer, change))) throw new Mismatch();
      setWallets(answer);
      setConfirming("");
      if (change?.action === "track") {
        setAddress("");
        const saved = change.address.toLowerCase();
        focusNext(() => panel.current?.querySelector<HTMLElement>(`[data-wallet="${saved}"]`));
      } else if (change?.action === "remove") {
        setDone("Removed the address and its saved trades from this computer.");
        focusNext(() => heading.current);
      } else if (change?.action === "refresh") {
        const saved = answer.find(w => w.address === change.address.toLowerCase());
        setDone(`Refresh finished: ${plural(saved?.received ?? 0, "trade")} received, ${plural(saved?.trades.length ?? 0, "trade")} kept for this address in total.`);
      } else {
        setDone(answer.length ? `Read ${plural(answer.length, "saved address", "saved addresses")} from this computer.` : "");
      }
    } catch (error) {
      if (ctl.signal.aborted) return;
      // A refused change leaves the saved history as it was. A failed read shows no list rather than an old one.
      if (!change) setWallets(undefined);
      problems.current += 1;
      setProblem({ text: failure(error, change ? "change" : "read"), id: problems.current });
      focusNext(() => alert.current);
    } finally {
      if (controller.current === ctl) {
        controller.current = null;
        setBusy(null);
      }
    }
  }

  const full = (wallets?.length ?? 0) >= MAX_WALLETS;
  return <section className="market-panel wallet-research" aria-label="Wallet research" ref={panel}>
    <div className="market-heading">
      <h2 tabIndex={-1} ref={heading} data-market-tool="wallets">Polymarket wallet research</h2>
      <button type="button" aria-disabled={busy !== null || undefined} onClick={() => void update()}>
        {wallets ? "Reload saved wallets" : "Open wallet research"}</button>
    </div>
    <p>Study the public trades of a Polymarket address, and replay them on paper at books Krellbot recorded. This is
      research, not copy trading or advice: nothing here places, suggests or signs an order.</p>
    <p className="market-note">Opening reads only what this computer saved. Only Refresh public trades contacts Polymarket.</p>
    {/* One region, mounted throughout, so each change of its text is announced once. */}
    <div role="status" className="wallet-live">{busy ? <p>{BUSY[busy]}</p> : done ? <p>{done}</p> : null}</div>
    {problem && <p key={problem.id} role="alert" tabIndex={-1} ref={alert}>{problem.text}</p>}
    {wallets && <>
      <form className="market-controls" onSubmit={event => {
        event.preventDefault();
        if (busy === null && !full && ADDRESS.test(address)) void update({ action: "track", address });
      }}>
        <label className="market-field">Public proxy address
          <input value={address} required pattern="0x[0-9a-fA-F]{40}" autoComplete="off" spellCheck={false}
            aria-describedby={noteId} placeholder="0x and 40 hexadecimal characters"
            onChange={event => setAddress(event.target.value.trim())} /></label>
        <button type="submit" aria-disabled={busy !== null || full || undefined}>Track locally</button>
      </form>
      <p className="market-note" id={noteId}>{full ? "Eight addresses are tracked, the most Krellbot keeps. Remove one to track another. "
        : "Tracking saves the address on this computer only, up to eight addresses. "}Never paste a seed phrase, signature or
        private key. Krellbot does not check the mixed-case checksum, so check the address before you track it.</p>
      <p className="market-note">A history is partial. It holds public trades only, and they can reach the public feed late.
        Transfers, deposits and trades the feed leaves out are missing. It cannot show a wallet's holdings, profit or
        skill, and it is not market performance.</p>
      {wallets.length === 0 ? <p>No tracked addresses.</p> : wallets.map(w => <WalletItem key={w.address} wallet={w}
        market={market} busy={busy !== null} confirming={confirming === w.address}
        setConfirming={open => setConfirming(open ? w.address : "")} change={next => void update(next)} />)}
    </>}
  </section>;
}

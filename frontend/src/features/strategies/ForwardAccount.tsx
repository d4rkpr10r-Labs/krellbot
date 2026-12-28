import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { getCsrf } from "../../session";
import { BasketResults, HEX, checkedForwardBasket, shaped, type Basket } from "./BasketResults";
import { GridResults, checkedForwardGrid, told, type Grid, type Kind } from "./GridReplay";
import { MarginResults, checkedForwardMargin, type Margin } from "./MarginResults";
// The replay panel's rules for labels, fields, targets and lists apply here too (GridReplay.signal.css).
import { StartingFields } from "./StartingFields";
import { inputShape } from "./startingInput";
import { ObservationFields } from "./ObservationFields";
import { periods as PERIODS, validInput, type NextInput } from "./observationInput";

import "./GridReplay.signal.css";
import "./ForwardAccount.signal.css";

type Action = "read" | "start" | "advance" | "close";
type Status = "active" | "closing" | "closed";
type Shown = { kind: "grid"; result: Grid } | { kind: "basket"; result: Basket } | { kind: "margin"; result: Margin };
type Account = Shown & { receipt: string; status: Status; next_close_ms: number; blocked: boolean; bars: number; next_input?: NextInput | null };
// unread: nothing is known, so only a read is offered. none: a read found no account. known: `account` is the last read.
type Known = "unread" | "none" | "known";

const button = "kbot-strategy-editor__action";
// The route's own limit on the whole request, refused here before anything is sent.
const LIMIT = 1024 * 1024;
const TOO_LARGE = "Use at most 1 MiB in all. Send fewer bars.";
// A long account replays every bar at each step: the ADR measured up to about 20 seconds.
const DEADLINE_MS = 120_000;
const STATES: Record<Status, string> = { active: "Active", closing: "Closing", closed: "Closed" };

// Every code the forward paper route can answer, in plain words. tests/test_forward_paper_screen_words_every_refusal.py
// checks this list against the route's own. forward_history_full names no limit: bars, book rows, fills or the file's size
// may be the cause, and a smaller bar may still fit.
const REFUSALS: Record<string, string> = {
  draft_not_found: "This saved revision was not found. Save and validate the plan again.",
  invalid_request: "The workstation could not read the request. Reload the page and try again.",
  recording_too_large: TOO_LARGE,
  grid_not_validated: "Save and validate this exact grid revision first.",
  basket_not_validated: "Save and validate this exact basket revision first.",
  margin_not_validated: "Save and validate this exact margin plan revision first.",
  grid_revision_unreadable: "The saved revision could not be read. Save the plan again.",
  invalid_forward_command: "The workstation could not read the request. Send one JSON object, with no field name used twice.",
  invalid_forward_observation: "The workstation refused this bar, so nothing changed.",
  forward_plan_refused: "This basket can't run: its markets, targets and account cap don't fit together. Change the plan, then " +
    "save and validate it.",
  forward_account_not_found: "This account no longer exists. It may have been retired by hand. Read the account again.",
  forward_account_exists: "This revision already has an account, perhaps started in another window. Read it to carry on.",
  forward_entries_frozen: "Entries are frozen, so a new account can't start. Release the freeze in Operations first. An account " +
    "that is already running can still take bars, reduce what it holds and close during a freeze.",
  forward_receipt_stale: "The account changed since you last read it, perhaps in another window. Read it again before the next step.",
  forward_close_requested: "A close was already requested for this account. Read it to see where it stands.",
  forward_account_closed: "This account is closed, so it takes no more bars. Read it to see its final result.",
  forward_history_full: "This bar would take the account past its size limits, so nothing changed. Until it takes a bar, " +
    "nothing it holds can sell and its holdings go stale: retire it by hand, as the forward paper guide says, then " +
    "release any freeze in Operations.",
  forward_replay_changed: "This version of Krellbot replays the account's earlier bars differently, so nothing changed. The " +
    "account can't carry on in this version: retire it by hand, as the forward paper guide says.",
  forward_busy: "Another paper change was in progress, or on Windows the account's file was open elsewhere or read-only, so " +
    "nothing changed. Wait a second and try again; a read-only file keeps refusing until you clear its read-only attribute.",
  forward_account_unreadable: "The account's file failed its checks, so nothing changed. It is never repaired for you: the forward " +
    "paper guide says how to retire it by hand.",
  forward_account_unwritable: "The account could not be saved, so nothing changed. Read it, then try again.",
};
// After these the account as last read is no longer the account, or every later step would get the same refusal, so the
// panel offers only a read.
const REREAD = new Set([
  "forward_receipt_stale", "forward_close_requested", "forward_account_closed", "forward_account_exists",
  "forward_account_not_found", "forward_replay_changed", "forward_account_unreadable",
]);
// What a refused next bar most likely lacks, by kind. A basket's or margin plan's bar can also need more digits than its
// exact ledger holds, which a later send may avoid (docs/forward-paper.md), so that comes next and retiring the account last.
const digits = (only: string) => " If that is what you sent, its amounts may need more digits than the account's exact " +
  "ledger holds: send it again after the next bar has closed, when it can only " + only + ". If it is still refused, " +
  "retire the account by hand, as the forward paper guide says.";
const NEXT_BAR: Record<Kind, string> = {
  grid: " Send only the next bar shown above, once it has closed, for this plan's market and timeframe.",
  basket: " Send only the next bar shown above, once it has closed, for this plan's timeframe, with that bar of every " +
    "market in the plan and no other market." + digits("sell"),
  margin: " Send only the next bar shown above, once it has closed, for this plan's market and timeframe, with its mark " +
    "and any rate due at its open." + digits("reduce the position"),
};
const STARTING = "The workstation refused these bars, so nothing started. Send 2 to 2,048 bars in a row of this plan's market " +
  "and timeframe, ending with the bar that closed most recently, without frozen_ms.";
const UNCLEAR: Record<Exclude<Action, "read">, string> = {
  start: "whether the account started",
  advance: "whether the bar was added",
  close: "whether the close was requested",
};
const WORKING: Record<Action, string> = {
  read: "Reading the account…",
  start: "Starting the account…",
  advance: "Adding the bar… A long account can take up to a minute.",
  close: "Requesting the close…",
};

function words(kind: Kind) {
  return kind === "margin"
    ? { buy: "open a position", sells: "Its carry, stop, exit and liquidation still counted.", close: "stop new positions and close any open one" }
    : { buy: "buy", sells: "Its sales and stops still counted.", close: "stop buying and sell every holding" };
}

function when(ms: number) {
  return new Date(ms).toLocaleString();
}

/** What a step must hold, by kind: a grid or margin plan's one market, or every market of a basket. */
function Needs({ kind, starting, structured }: { kind: Kind; starting: boolean; structured: boolean }) {
  if (starting) return <ul>
    <li>{kind === "grid" ? "The grid replay's recording: venue, pair, timeframe, cash, fee_bps and frames, with a book for each " +
      "frame for a depth-limited grid."
      : kind === "basket" ? "The basket replay's recording without frozen_ms: venue, timeframe, cash, fee_bps and series, with " +
      "every market's bars at the same times."
      : "The margin replay's recording without frozen_ms: venue, pair, timeframe, cash, fee_bps, instrument, frames and a mark " +
      "in marks at each of their times, and rates for every carry time."}</li>
    <li>2 to 2,048 bars in a row that end with the bar that closed most recently. None of them can {words(kind).buy}.</li>
    <li>Cash, fees{kind === "margin" && " and contract terms"} are fixed from then on.</li>
  </ul>;
  return <ul>
    <li>{kind === "grid" ? "venue, pair, timeframe and frames holding only the next bar, with its book for a depth-limited grid."
      : kind === "basket" ? "venue, timeframe and series holding only the next bar of every market, each in a list of one."
      : "venue, pair, timeframe, frames and marks holding only the next bar and its mark, and rates holding the rate due at " +
      "its open, or an empty list."}</li>
    {kind === "margin" && <li>A rate is due when the bar opens at first_rate_ms, or a whole number of rate_period_bars bars
      after it, as the instrument in your starting bars set them. {structured ? "The fields show whether a rate is due." :
        "This page can't tell you: the account's answer doesn't hold those terms."}</li>}
    <li>Times are bar openings in milliseconds. Leave out cash, fees{kind === "margin" && " and contract terms"}.</li>
    <li>Send each bar once it has closed. A bar sent after the next bar has closed can't {words(kind).buy}.</li>
  </ul>;
}

/** The answer as an account of this revision and kind, or null unless every field is the route's and its result checks. */
async function checked(answer: unknown, revision: string, kind: Kind, plan: Record<string, unknown> | undefined) {
  const fields = "revision_id status receipt next_close_ms blocked result";
  if (!(shaped(answer, fields) || shaped(answer, fields + " next_input")) || answer.revision_id !== revision
    || typeof answer.receipt !== "string" || !HEX.test(answer.receipt)
    || !(answer.status === "active" || answer.status === "closing" || answer.status === "closed")
    || !Number.isSafeInteger(answer.next_close_ms) || (answer.next_close_ms as number) <= 0
    || typeof answer.blocked !== "boolean") return null;
  const shown: Shown | null = kind === "grid"
    ? wrap("grid", await checkedForwardGrid(answer.result, revision, plan))
    : kind === "basket" ? wrap("basket", await checkedForwardBasket(answer.result, revision, plan))
    : wrap("margin", await checkedForwardMargin(answer.result, revision, plan));
  if (!shown) return null;
  const nextInput = answer.next_input;
  if (nextInput !== undefined && (answer.status === "closed" ? nextInput !== null :
    !validInput(nextInput, shown.result.model.id, answer.next_close_ms as number))) return null;
  // One decision for every bar after the first.
  const bars = (shown.result as { decisions: unknown[] }).decisions.length + 1;
  return { ...shown, bars, next_input: nextInput, receipt: answer.receipt, status: answer.status as Status,
    next_close_ms: answer.next_close_ms as number, blocked: answer.blocked } as Account;
}

function wrap<K extends Kind>(kind: K, result: unknown): Shown | null {
  return result ? { kind, result } as Shown : null;
}

function gate(status: number, answer: { code?: unknown } | null) {
  // Only Tailscale answers 401: it no longer knows this login, as after a restart. A reload opens its login page.
  if (status === 401) return "This page's session has ended. Reload the page and log in again, then read the account.";
  if (status === 403 && answer?.code === "remote_read_only")
    return "This Tailscale session is read-only, so it can't use a forward paper account. Use a local session on this computer.";
  return "This page's session has ended. Reload the page, then read the account again.";
}

/** The result in one line. A closed basket holds nothing, so it is in no drift band. */
function summary(account: Account) {
  if (account.kind !== "basket" || account.status !== "closed") return told(account);
  const count = account.result.fills.length;
  return count + " simulated fill" + (count === 1 ? "" : "s") + (count ? " · Everything sold" : " · Nothing was held")
    + " · Cash " + account.result.cash + " " + account.result.quote;
}

function stage(account: Account) {
  return STATES[account.status] + " · " + account.bars + " bars · " + summary(account);
}

/**
 * One forward paper account for a validated grid, basket or margin revision: started, advanced one closed bar at a time
 * and closed only by what the person sends. Each change carries the receipt of the account as last read, and an answer
 * this page can't confirm leaves only a read on offer, never a retry.
 */
export function ForwardAccount({ revision, kind, plan }: { revision: string; kind: Kind; plan?: Record<string, unknown> }) {
  const [known, setKnown] = useState<Known>("unread");
  const [account, setAccount] = useState<Account | null>(null);
  // Whether the account shown is the answer to its start, whose bars never buy.
  const [started, setStarted] = useState(false);
  const [raw, setRaw] = useState("");
  const [technical, setTechnical] = useState(true);
  const [setup, setSetup] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [working, setWorking] = useState<Action | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  // A second press before the first answer must not send a second step.
  const busy = useRef(false);
  const request = useRef<AbortController | null>(null);
  const fileInput = useRef(0);
  const heading = useRef<HTMLHeadingElement>(null);
  const alert = useRef<HTMLParagraphElement>(null);
  const controls = useRef<HTMLDivElement>(null);
  const wasWorking = useRef(false);
  const noun = words(kind);
  const startShape = inputShape(plan, kind);
  const period = typeof plan?.timeframe === "string" ? PERIODS[plan.timeframe] : undefined;

  // Each revision and kind has its own panel, so moving to another unmounts this one: its request stops, and an answer
  // that still arrives changes nothing.
  useEffect(() => () => request.current?.abort(), []);
  // Focus still on a control of this panel, or dropped to the page, moves to the outcome. Focus taken elsewhere stays.
  useLayoutEffect(() => {
    const finished = wasWorking.current && working === null;
    wasWorking.current = working !== null;
    const active = document.activeElement;
    if (!finished || (active && active !== document.body && !controls.current?.contains(active))) return;
    if (error) alert.current?.focus();
    else if (account) heading.current?.focus();
  }, [working, error, account]);

  function clearObservation() {
    fileInput.current++;
    setRaw("");
    setError("");
  }

  async function load(file: File) {
    const token = ++fileInput.current;
    setError("");
    if (file.size > LIMIT) return setError(TOO_LARGE);
    try {
      const rawFile = await file.text();
      if (token === fileInput.current) setRaw(rawFile);
    } catch {
      if (token === fileInput.current) setError("Could not read the file.");
    }
  }

  /** Until a read, nothing about the account is known. A typed CLOSE waits for the next answer, which clears it. */
  function forget() {
    setAccount(null);
    setKnown("unread");
  }

  async function send(action: Action, observation = raw) {
    if (busy.current) return;
    if ((action === "advance" || action === "close") && !account) return;
    if (action === "close" && confirmation !== "CLOSE") return;
    // Bars typed or loaded while the step is being sent stay in the box: only the bars it sent are cleared.
    const sent = observation;
    let body = JSON.stringify(action === "advance" || action === "close" ? { action, receipt: account!.receipt } : { action });
    if (action === "start" || action === "advance") {
      // The bars go as typed, so the route judges their exact spelling and any repeated field.
      const text = sent.replace(/^\uFEFF/, "");
      let value: unknown;
      try {
        value = JSON.parse(text);
      } catch {
        value = null;
      }
      if (typeof value !== "object" || value === null || Array.isArray(value)) {
        setError("Enter one JSON object.");
        return;
      }
      body = body.slice(0, -1) + ',"observation":' + text + "}";
      if (new TextEncoder().encode(body).length > LIMIT) {
        setError(TOO_LARGE);
        return;
      }
    }
    busy.current = true;
    const controller = new AbortController();
    request.current = controller;
    const deadline = window.setTimeout(() => controller.abort(), DEADLINE_MS);
    setWorking(action);
    setError("");
    setNote("");
    const unclear = () => {
      if (action === "read") {
        setError("No answer this page can check arrived. Read the account again.");
        return;
      }
      // The step may have counted. Only a read says, so nothing is offered until then and nothing is sent again.
      forget();
      setError("No confirmed answer arrived, so this page can't tell " + UNCLEAR[action] +
        ". Read the account to see where it stands before you try again.");
    };
    try {
      const response = await fetch("/api/v1/strategies/drafts/" + encodeURIComponent(revision) + "/forward-paper", {
        method: "POST", credentials: "same-origin", cache: "no-store", redirect: "error", signal: controller.signal,
        headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() }, body,
      });
      const answer = await response.json().catch(() => null);
      if (!response.ok) {
        // The session gate answers before the route runs, so nothing changed.
        if (response.status === 401 || (response.status === 403 && !answer?.error)) {
          setError(gate(response.status, answer));
          return;
        }
        const code = answer?.error?.code;
        if (typeof code !== "string" || !Object.hasOwn(REFUSALS, code)) {
          unclear();
          return;
        }
        if (action === "read" && code === "forward_account_not_found") {
          setAccount(null);
          setKnown("none");
          setNote("This revision has no forward paper account yet.");
          return;
        }
        if (REREAD.has(code) || action === "read") forget();
        setError(code !== "invalid_forward_observation" ? REFUSALS[code] : action === "start" ? STARTING
          : REFUSALS[code] + NEXT_BAR[kind]);
        return;
      }
      const verified = await checked(answer, revision, kind, plan);
      if (!verified) {
        if (action === "read") {
          forget();
          setError("This page could not check the account's answer, so it shows nothing. Read the account again.");
        } else {
          unclear();
        }
        return;
      }
      setAccount(verified);
      setKnown("known");
      setStarted(action === "start");
      if (action === "start" && setup) setTechnical(false);
      setConfirmation("");
      if (action === "start" || action === "advance") setRaw(current => current === sent ? "" : current);
      setNote((action === "start" ? "Account started · " : action === "advance" ? "Bar added · "
        : action === "close" ? "Close requested · " : "") + stage(verified));
    } catch {
      unclear();
    } finally {
      window.clearTimeout(deadline);
      request.current = null;
      busy.current = false;
      setWorking(null);
    }
  }

  const starting = known === "none";
  const sending = starting || (known === "known" && account?.status !== "closed");
  const nextOpen = account && period ? account.next_close_ms - period : null;
  // Only a depth-limited grid sells into recorded bids, and only it records book rows.
  const depth = account?.kind === "grid" && account.result.model.id === "depth_constrained";
  return <section className="kbot-forward" aria-labelledby={"kbot-forward-" + revision}>
    <h4 id={"kbot-forward-" + revision}>Forward paper account</h4>
    <p>Runs this exact revision on bars you send, one closed bar at a time, with its own simulated cash. Nothing advances
      by itself, and no order leaves this computer.</p>
    <p>With a paper loss limit in its currency and the default price age, an account that holds anything goes stale 5
      minutes after each bar closes, so for most of every hour on hourly bars. The next loss check then freezes every new
      entry in this home until you send the next bar and release the freeze. A longer price age avoids this, as the forward
      paper guide says.</p>
    <div className="kbot-forward__controls" ref={controls}>
      <button type="button" className={button} aria-disabled={working !== null} onClick={() => void send("read")}>
        Read account
      </button>
      {/* One region, always present, so each step and then its outcome are announced once. While it holds the outcome,
          the account's own line below gives way to it, so the state shows once. */}
      <div role="status">{working ? WORKING[working] : note}</div>
      {error && <p role="alert" tabIndex={-1} ref={alert}>{error}</p>}
      {known === "known" && account && <div className="kbot-forward__state">
        {!note && <p><strong>{STATES[account.status]}</strong> · {account.bars} bars · {summary(account)}</p>}
        {account.status === "active" && <p>{nextOpen !== null
          ? "Next bar: opens " + when(nextOpen) + " (ts_ms " + nextOpen + "). Send it after it closes at "
            + when(account.next_close_ms) + "."
          : "The next bar closes at " + when(account.next_close_ms) + "."}</p>}
        {/* The answer doesn't say who asked for the close, so these words are true either way. */}
        {account.status === "closing" && <p>{account.kind === "margin"
          ? "Any open position closes at the first bar that opens after the account began closing."
          : depth
            ? "From the first bar that opens after the account began closing, every holding sells as far as recorded bids "
              + "reach, and the rest waits for later bids."
            : "Every holding sells at the first bar that opens after the account began closing."}
          {" An account also closes itself near its limits on " + (depth ? "bars, book rows or fills" : "bars or fills")
            + ". Keep sending bars until this reads closed"}
          {nextOpen !== null && <>: the next opens {when(nextOpen)} (ts_ms {nextOpen})</>}.</p>}
        {account.status === "closed" && <p>Closed. This account takes no more bars, and this revision can't start another.</p>}
        {account.blocked && account.status === "active" && <p>{started
          ? "Starting bars never " + noun.buy + ", and the bar open at the start usually can't either."
          : "The last bar could not " + noun.buy + ". " + noun.sells + " Starting bars never can, the bar open at the start "
            + "usually can't, and no bar can when sent late, during a freeze or past a paper loss limit."}</p>}
      </div>}
      {sending && <>
        <details className="kbot-forward__needs">
          <summary>{starting ? "What to send to start" : "What to send for each bar"}</summary>
          <Needs kind={kind} starting={starting} structured={Boolean(account?.next_input) && !technical} />
          <p>Bars are not checked against any venue: check where they came from yourself. Starting bars never {noun.buy},
            and the bar open at the start usually can't. No bar can {noun.buy} while entries are frozen, past a paper loss
            limit, when sent late or once the account is closing. A freeze never stops sales, stops or a close.</p>
        </details>
        {starting && startShape && <button type="button" className={button} disabled={working !== null}
          onClick={() => { clearObservation(); setSetup(!setup); }}>
          {setup ? "Enter starting JSON" : "Enter starting data"}
        </button>}
        {account?.next_input && <button type="button" className={button} disabled={working !== null}
          onClick={() => { clearObservation(); setTechnical(!technical); }}>
          {technical ? "Enter observed fields" : "Enter observation as JSON"}
        </button>}
        {starting && setup && startShape ?
          <StartingFields shape={startShape} busy={working !== null}
            send={value => void send("start", JSON.stringify(value))} /> :
          account?.next_input && !technical ?
          <ObservationFields key={account.receipt} input={account.next_input} model={account.result.model.id}
            busy={working !== null} borrow={account.kind === "margin" && account.result.product === "spot_margin_short"}
            send={value => void send("advance", JSON.stringify(value))} /> : <>
          <label>{starting ? "Starting bars file" : "Next bar file"}<input type="file" accept=".json,application/json"
            onChange={event => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (file) void load(file);
            }} /></label>
          <label>{starting ? "Starting bars JSON" : "Next bar JSON"}<textarea rows={4} spellCheck={false} value={raw}
            onChange={event => {
              fileInput.current++;
              setRaw(event.target.value);
            }} /></label>
          <button type="button" className={button} disabled={!raw.trim()} aria-disabled={working !== null}
            onClick={() => void send(starting ? "start" : "advance")}>
            {starting ? "Start account" : "Add next bar"}
          </button>
        </>}
      </>}
      {known === "known" && account?.status === "active" && <>
        <label>Type CLOSE to {noun.close}<input value={confirmation} autoComplete="off" spellCheck={false}
          onChange={event => setConfirmation(event.target.value)} /></label>
        <button type="button" className={button} disabled={confirmation !== "CLOSE"} aria-disabled={working !== null}
          onClick={() => void send("close")}>Request close</button>
      </>}
    </div>
    {known === "known" && account?.kind === "grid" && <GridResults key={account.receipt} result={account.result} heading={heading} />}
    {known === "known" && account?.kind === "basket" && <BasketResults key={account.receipt} result={account.result} heading={heading}
      closed={account.status === "closed"} />}
    {known === "known" && account?.kind === "margin" && <MarginResults key={account.receipt} result={account.result} heading={heading} />}
  </section>;
}

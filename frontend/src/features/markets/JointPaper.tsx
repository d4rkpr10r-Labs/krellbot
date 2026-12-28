import { useEffect, useId, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { getCsrf } from "../../session";
import { PROVIDERS } from "./client";
import { JointStudy } from "./StudyPanel";
import "./JointPaper.css";

const ROUTE = "/api/v1/prediction-joint/";
/** The most the workstation reads of a joint pack and of the inputs, each in its small request (ADR 1305). */
const PACK_LIMIT = 64 * 1024;
const INPUTS_LIMIT = 2 * 1024 * 1024;
/** A receipt in any other format is not one this page can read. */
const FORMAT = "krellbot.joint-paper.v1";
const REVIEW_KEYS = ["status", "revision_id", "id", "provider", "market_id", "prior_yes", "minimum_edge", "max_loss",
  "rules_digest", "decision_ms", "as_of_ms", "reference", "timezone", "cutoff_ms", "strike_usd", "comparison", "venue",
  "pair", "timeframe"];
const RECEIPT_KEYS = ["format", "engine", "pack_sha256", "recording_sha256", "spot_sha256", "contract_sha256",
  "study_sha256", "label", "probe", "probability_yes", "paper", "receipt_sha256"];
const PAPER_KEYS = ["status", "reason", "probability_yes", "pack_sha256", "input_sha256", "costs", "sequence",
  "sequence_sha256", "ledger_sha256"];
const STEP_KEYS = ["at_ms", "status", "reason", "intent", "limit", "requested", "quantity", "cash", "fees", "payout",
  "fills", "stop"];
const FILL_KEYS = ["side", "quantity", "price", "fee", "is_stop"];
const STATUS = { ran: "simulated", skipped: "skipped", blocked: "blocked" } as const;
const BUSY = { inspect: "Checking the pack…", save: "Saving the draft…", replay: "Replaying the decision…" } as const;

type Action = keyof typeof BUSY;
type Review = {
  revision_id: string; id: string; provider: keyof typeof PROVIDERS; market_id: string; prior_yes: string;
  minimum_edge: string; max_loss: string; rules_digest: string; decision_ms: number; as_of_ms: number;
  reference: string; cutoff_ms: number; strike_usd: string; comparison: string; venue: string; pair: string;
  timeframe: string;
};
/** What was inspected: the answer and the exact text sent, which Save as draft sends again. */
type Inspected = { review: Review; text: string };
type Fill = { side: string; quantity: string; price: string; fee: string };
type Step = { at_ms: number; status: string; cash: string; fees: string; payout: string; fills: Fill[] };
type Receipt = {
  receipt_sha256: string;
  label: { effect: string; reason: string } | null;
  probability_yes: string | null;
  paper: { status: keyof typeof STATUS; reason: string | null; sequence: Step[] };
  digests: [string, string | null][];
};

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
/** Exactly these fields, so an answer carrying anything more, such as a verdict, is refused. */
const exactly = (v: Record<string, unknown>, fields: string[]) =>
  Object.keys(v).length === fields.length && fields.every(field => Object.hasOwn(v, field));
const hash = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{64}$/.test(v);
const text = (v: unknown): v is string => typeof v === "string" && v.length > 0;
const amount = (v: unknown): v is string => typeof v === "string" && /^\d+(\.\d+)?$/.test(v);
const probability = (v: unknown): v is string => amount(v) && Number(v) <= 1;
const time = (v: unknown): v is number => Number.isSafeInteger(v) && (v as number) >= 0 && (v as number) <= 253402300799999;
const words = (value: string) => value.replaceAll("_", " ");
/** To the millisecond: a joint pack's source time and decision can be one millisecond apart. */
const utc = (ms: number) => new Date(ms).toISOString().replace("T", " ").replace("Z", " UTC");

function readReview(v: unknown): Review | null {
  if (!isObject(v) || !exactly(v, REVIEW_KEYS) || v.status !== "inspected" || !hash(v.revision_id)
    || !hash(v.rules_digest) || typeof v.provider !== "string" || !Object.hasOwn(PROVIDERS, v.provider)
    || v.timezone !== "UTC" || (v.comparison !== "above" && v.comparison !== "below")
    || ![v.id, v.market_id, v.reference, v.venue, v.pair, v.timeframe].every(text)
    || !probability(v.prior_yes) || !probability(v.minimum_edge) || !amount(v.max_loss) || !amount(v.strike_usd)
    || ![v.decision_ms, v.as_of_ms, v.cutoff_ms].every(time)) return null;
  return v as unknown as Review;
}

function readSaved(v: unknown, revision: string): "draft" | "validated" | null {
  return isObject(v) && exactly(v, ["status", "revision_id", "state"]) && v.status === "saved"
    && v.revision_id === revision && (v.state === "draft" || v.state === "validated") ? v.state : null;
}

// An event contract paper fill only ever buys YES or NO (experiment_manifest's fill sides).
const fill = (v: unknown): v is Fill => isObject(v) && exactly(v, FILL_KEYS)
  && (v.side === "buy_yes" || v.side === "buy_no") && amount(v.quantity) && amount(v.price) && amount(v.fee)
  && typeof v.is_stop === "boolean";
const step = (v: unknown): v is Step => isObject(v) && exactly(v, STEP_KEYS) && time(v.at_ms) && text(v.status)
  && text(v.reason) && amount(v.cash) && amount(v.fees) && amount(v.payout) && Array.isArray(v.fills)
  && v.fills.every(fill);

/** The receipt, or null when any part of it is unreadable, belongs to another revision or contradicts itself. */
function readReceipt(v: unknown, revision: string): Receipt | null {
  if (!isObject(v) || !exactly(v, RECEIPT_KEYS) || v.format !== FORMAT || v.pack_sha256 !== revision
    || !isObject(v.engine) || ![v.recording_sha256, v.spot_sha256, v.study_sha256, v.receipt_sha256].every(hash)
    || (v.contract_sha256 !== null && !hash(v.contract_sha256))
    || (v.probability_yes !== null && !probability(v.probability_yes)) || (v.probe !== null && !isObject(v.probe)))
    return null;
  const { label, paper } = v;
  if (label !== null && !(isObject(label) && exactly(label, ["effect", "reason"]) && text(label.effect)
    && text(label.reason))) return null;
  // The study blocks every execution of a decision it labels blocked.
  if (isObject(label) && label.effect === "blocked" && isObject(paper) && paper.status !== "blocked") return null;
  if (!isObject(paper) || !exactly(paper, PAPER_KEYS) || !Array.isArray(paper.sequence)) return null;
  const { status, reason, sequence } = paper;
  if (status === "ran") {
    // A run has its steps in time order and the digests of its sequence and ledger.
    if (reason !== null || !sequence.length || !sequence.every(step) || !hash(paper.sequence_sha256)
      || !hash(paper.ledger_sha256) || v.probability_yes === null
      || !(sequence as Step[]).every((s, i) => i === 0 || s.at_ms > (sequence as Step[])[i - 1].at_ms)) return null;
  } else if (status === "skipped" || status === "blocked") {
    // A decision that never ran names why and has no steps.
    if (!text(reason) || sequence.length || paper.sequence_sha256 !== null || paper.ledger_sha256 !== null) return null;
  } else {
    return null;
  }
  return {
    receipt_sha256: v.receipt_sha256 as string,
    label: label as Receipt["label"],
    probability_yes: v.probability_yes as string | null,
    paper: { status, reason: reason as string | null, sequence: sequence as Step[] },
    digests: [
      ["Receipt", v.receipt_sha256 as string], ["Study", v.study_sha256 as string], ["Revision", revision],
      ["Contract terms", v.contract_sha256 as string | null], ["Event recording", v.recording_sha256 as string],
      ["Spot history", v.spot_sha256 as string], ["Paper sequence", paper.sequence_sha256 as string | null],
      ["Paper ledger", paper.ledger_sha256 as string | null],
    ],
  };
}

/** The workstation refused. `code` is its own reason. The loopback session checks send none. */
class Refusal extends Error {
  constructor(readonly status: number, readonly code: string) { super(code); }
}
/** The answer does not match what was asked. */
class Mismatch extends Error {}
/** No answer arrived. */
class NoAnswer extends Error {}
/** The browser can no longer read the chosen file, as after it changed or moved. */
class Unreadable extends Error {}
/** The file is not UTF-8 text, so it cannot be sent as its own text. */
class NotText extends Error {}

/** A file's text, read when it is used. Strict UTF-8, so the text sent is the file's own. */
async function read(file: File, signal: AbortSignal): Promise<string> {
  let bytes: ArrayBuffer;
  try {
    bytes = await file.arrayBuffer();
  } catch {
    throw new Unreadable();
  }
  // Another file was chosen or the panel closed during the read, so nothing is sent.
  signal.throwIfAborted();
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    throw new NotText();
  }
}

/** The file's text goes into the request as it is, so the workstation refuses a repeated key or another JSON trick. */
async function send(route: "inspect" | "import" | "replay", body: string, signal: AbortSignal): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(ROUTE + route, {
      method: "POST", body, cache: "no-store", credentials: "same-origin", redirect: "error", signal,
      headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
    });
  } catch (cause) {
    if (signal.aborted) throw cause;
    throw new NoAnswer();
  }
  if (!response.ok) {
    const data: unknown = await response.json().catch(() => null);
    // A route refusal names its reason under `error`. A read-only Tailscale session names it at the top.
    const code = isObject(data) && isObject(data.error) && typeof data.error.code === "string" ? data.error.code
      : isObject(data) && typeof data.code === "string" ? data.code : "";
    throw new Refusal(response.status, code);
  }
  // A body cut off mid-read is no answer. A whole body that is not JSON is not this answer.
  let raw: string;
  try {
    raw = await response.text();
  } catch (cause) {
    if (signal.aborted) throw cause;
    throw new NoAnswer();
  }
  try {
    return JSON.parse(raw);
  } catch {
    throw new Mismatch();
  }
}

/** The page's own words for each failure. Text from the workstation is never shown. */
function failure(error: unknown, action: Action) {
  if (error instanceof Refusal) {
    // Only Tailscale answers 401: it no longer knows this login, as after a restart.
    if (error.status === 401) return "This page's session has ended. Reload the page and log in again.";
    // A read-only Tailscale session refuses every POST before the route runs, even one that saves nothing.
    if (error.status === 403 && error.code === "remote_read_only")
      return "This Tailscale session is read-only, so it cannot run this experiment. Use a local session on this computer.";
    if (error.status === 403) return "This page's session has ended. Reload the page, then try again.";
    if (error.status === 413) return action === "replay"
      ? "This file is larger than 2 MiB, the most the workstation reads of the inputs."
      : "This file is larger than 64 KiB, the most the workstation reads of a pack.";
    if (error.code === "invalid_request")
      return "The workstation could not read this file as one JSON object in UTF-8 with no repeated keys.";
    if (error.code === "invalid_joint_pack")
      return "The workstation refused this pack. Choose a joint pack 3 file that passes lint.";
    if (error.code === "joint_pack_changed") return "The pack is not the revision that was inspected. Inspect it again.";
    if (error.code === "joint_revision_not_saved" && action === "replay")
      return "This revision is no longer saved in your strategy drafts, so nothing was replayed. Save it as a draft again, then replay.";
    // The draft store never rewrites a revision file it finds, so only moving that file lets a save store it again.
    // Another save of the same revision may still be writing its second file, so the words for Save allow a moment.
    // Only <revision SHA-256>.json is in the way, not the .meta.json beside it, and the revision comes back as a new draft.
    if (error.code === "joint_revision_damaged" && action === "replay")
      return "The saved copy of this revision in your strategy drafts is damaged or incomplete, so nothing was replayed, and saving again cannot replace it. Move <revision SHA-256>.json out of the drafts folder in your Krellbot home, then save it again as a new draft.";
    if (error.code === "joint_revision_damaged" && action === "save")
      return "The copy of this revision in your strategy drafts is damaged or incomplete, and saving again cannot replace it. If Save as draft still says this a moment later, move <revision SHA-256>.json out of the drafts folder in your Krellbot home, then save it again as a new draft.";
    if (error.code === "invalid_joint_inputs")
      return "The workstation could not replay these inputs. The file must hold exactly one event recording and one spot history, both for the contract and spot feed this pack names.";
    // A save that fails may leave a file, and it reads no forecast records or holdout locks.
    if (error.status === 503 && action === "replay")
      return "The workstation could not read its forecast records, holdout locks or draft files, so nothing was replayed. Try again shortly.";
    if (error.status === 503 && action === "save")
      return "The workstation could not read or write this revision's draft files, so it could not confirm the draft is saved. Try again shortly.";
    return "The workstation could not finish this request. Try again.";
  }
  if (error instanceof NoAnswer) return "The file could not be sent or the workstation did not answer. Try again.";
  if (error instanceof Unreadable)
    return "The browser can no longer read the chosen file. It may have changed or moved since you chose it. Choose it again.";
  if (error instanceof NotText) return "This file is not UTF-8 text. Choose a JSON file.";
  return "The answer did not match this request, so nothing is shown. Try again.";
}

function Terms({ review, heading }: { review: Review; heading: RefObject<HTMLHeadingElement | null> }) {
  const id = useId();
  return <section className="joint-paper-step" aria-labelledby={id}>
    <h3 id={id} tabIndex={-1} ref={heading}>Review · {review.id}</h3>
    <dl className="market-facts">
      <div><dt>Contract</dt><dd>{PROVIDERS[review.provider]} · {review.market_id}</dd></div>
      <div><dt>YES if the reference is</dt><dd>{review.comparison} {review.strike_usd} USD at {utc(review.cutoff_ms)}</dd></div>
      <div><dt>Settlement reference</dt><dd>{review.reference}</dd></div>
      <div><dt>Spot proxy</dt><dd>{review.venue} {review.pair} · {review.timeframe} bars</dd></div>
      <div><dt>Prior YES probability</dt><dd>{review.prior_yes}</dd></div>
      <div><dt>Minimum edge</dt><dd>{review.minimum_edge}</dd></div>
      <div><dt>Maximum loss</dt><dd>{review.max_loss}</dd></div>
      <div><dt>Source time</dt><dd>{utc(review.as_of_ms)}</dd></div>
      <div><dt>Decision time</dt><dd>{utc(review.decision_ms)}</dd></div>
      <div><dt>Rules digest</dt><dd><code>{review.rules_digest}</code></dd></div>
      <div><dt>Revision SHA-256</dt><dd><code>{review.revision_id}</code></dd></div>
    </dl>
    <p className="market-caution">Check the contract's written settlement source, comparison, strike, cutoff and market
      yourself. The rules digest records which terms this pack was written for, not that they were read correctly.
      Only the venue settles the contract.</p>
  </section>;
}

function Result({ receipt, heading }: { receipt: Receipt; heading: RefObject<HTMLHeadingElement | null> }) {
  const id = useId();
  const { label, paper } = receipt;
  return <section className="joint-paper-step" aria-labelledby={id}>
    <h3 id={id} tabIndex={-1} ref={heading}>Paper decision · {STATUS[paper.status]}</h3>
    {label && <p className="market-caution">Not judged by the study: {words(label.effect)} · {words(label.reason)}. Any
      fill or payout below is no evidence for the forecast.</p>}
    <dl className="market-facts">
      <div><dt>Blended YES probability</dt><dd>{receipt.probability_yes ?? "None"}</dd></div>
      <div><dt>Paper execution</dt>
        <dd>{STATUS[paper.status]}{paper.reason !== null && <> · {words(paper.reason)}</>}</dd></div>
    </dl>
    {paper.sequence.length > 0 && <ol className="joint-paper-steps">{paper.sequence.map(s => <li key={s.at_ms}>
      <strong>{words(s.status)} · {utc(s.at_ms)}</strong>
      <span>Cash {s.cash} · Fees {s.fees} · Payout {s.payout}</span>
      {s.fills.map((f, i) => <span key={i}>{words(f.side)} {f.quantity} at {f.price} · fee {f.fee}</span>)}
    </li>)}</ol>}
    <p className="market-note">Simulated paper research on the recorded data, in a ledger of its own. One decision is
      not a score or market performance, and no paper account, run or draft changed.</p>
    <details>
      <summary>Evidence digests</summary>
      <dl className="market-facts">{receipt.digests.map(([name, value]) =>
        <div key={name}><dt>{name}</dt><dd>{value === null ? "None" : <code>{value}</code>}</dd></div>)}</dl>
    </details>
  </section>;
}

/** A problem to show. Each one gets its own id, so the same words a second time are a new alert. */
type Problem = { text: string; id: number };

function Experiment() {
  const [pack, setPack] = useState<File>();
  const [inspected, setInspected] = useState<Inspected>();
  const [saved, setSaved] = useState<"draft" | "validated">();
  const [inputs, setInputs] = useState<File>();
  const [receipt, setReceipt] = useState<Receipt>();
  const [busy, setBusy] = useState<Action | null>(null);
  const [problem, setProblem] = useState<Problem>();
  const body = useRef<HTMLDivElement>(null);
  const problemRef = useRef<HTMLParagraphElement>(null);
  const termsHeading = useRef<HTMLHeadingElement>(null);
  const savedRef = useRef<HTMLParagraphElement>(null);
  const resultHeading = useRef<HTMLHeadingElement>(null);
  const focusNext = useRef<RefObject<HTMLElement | null> | null>(null);
  const controller = useRef<AbortController | null>(null);
  const problems = useRef(0);
  const packNote = useId();
  const packChosen = useId();
  const saveNote = useId();
  const inputsNote = useId();
  const inputsChosen = useId();

  // Focus moves in the commit that shows its target, and only if the person has not moved it out of the panel.
  useLayoutEffect(() => {
    const target = focusNext.current?.current;
    focusNext.current = null;
    const active = document.activeElement;
    if (target && (!active || active === document.body || body.current?.contains(active))) target.focus();
  });

  // Closing the panel drops the answer in flight.
  useEffect(() => () => { controller.current?.abort(); controller.current = null; }, []);

  /** A new alert every time, so it is announced and takes focus in the commit that shows it, and never later. */
  function refuse(message: string) {
    problems.current += 1;
    setProblem({ text: message, id: problems.current });
    focusNext.current = problemRef;
  }

  function stop() {
    controller.current?.abort();
    controller.current = null;
    setBusy(null);
  }

  function choosePack(next: File | undefined) {
    // Another pack makes every later step stale: its review, its draft, the inputs and any receipt.
    stop();
    setProblem(undefined);
    setPack(undefined);
    setInspected(undefined);
    setSaved(undefined);
    setInputs(undefined);
    setReceipt(undefined);
    if (!next) return;
    if (!next.size || next.size > PACK_LIMIT) {
      refuse("Choose a joint pack file between 1 byte and 64 KiB.");
      return;
    }
    setPack(next);
  }

  function chooseInputs(next: File | undefined) {
    // Other inputs make a receipt shown or in flight stale. The saved draft stays.
    stop();
    setProblem(undefined);
    setInputs(undefined);
    setReceipt(undefined);
    if (!next) return;
    if (!next.size || next.size > INPUTS_LIMIT) {
      refuse("Choose an inputs file between 1 byte and 2 MiB.");
      return;
    }
    setInputs(next);
  }

  /** One request at a time. An answer that arrives after another file is chosen or the panel closes is dropped. */
  async function run(action: Action, work: (signal: AbortSignal) => Promise<void>) {
    if (controller.current) return;
    const ctl = new AbortController();
    controller.current = ctl;
    setBusy(action);
    setProblem(undefined);
    try {
      await work(ctl.signal);
    } catch (error) {
      if (ctl.signal.aborted) return;
      // Only choosing the file again lets the browser read it again.
      if (error instanceof Unreadable) (action === "replay" ? setInputs : setPack)(undefined);
      // A revision that is no longer saved, or whose saved copy is damaged, offers Save as draft again.
      if (error instanceof Refusal && (error.code === "joint_revision_not_saved" || error.code === "joint_revision_damaged"))
        setSaved(undefined);
      refuse(failure(error, action));
    } finally {
      if (controller.current === ctl) {
        controller.current = null;
        setBusy(null);
      }
    }
  }

  function inspect() {
    const file = pack;
    if (!file) return;
    void run("inspect", async signal => {
      setInspected(undefined);
      setSaved(undefined);
      setInputs(undefined);
      setReceipt(undefined);
      const sent = await read(file, signal);
      const review = readReview(await send("inspect", '{"pack":' + sent + "}", signal));
      if (signal.aborted) return;
      if (!review) throw new Mismatch();
      setInspected({ review, text: sent });
      focusNext.current = termsHeading;
    });
  }

  function save() {
    const current = inspected;
    if (!current) return;
    void run("save", async signal => {
      // The text that was inspected, not the file read again, so the draft is exactly the revision reviewed.
      const revision = current.review.revision_id;
      const state = readSaved(await send("import", '{"revision_id":"' + revision + '","pack":' + current.text + "}",
        signal), revision);
      if (signal.aborted) return;
      if (!state) throw new Mismatch();
      setSaved(state);
      focusNext.current = savedRef;
    });
  }

  function replay() {
    const file = inputs;
    const current = inspected;
    if (!file || !current || !saved) return;
    void run("replay", async signal => {
      setReceipt(undefined);
      const revision = current.review.revision_id;
      const sent = await read(file, signal);
      const answer = readReceipt(await send("replay", '{"revision_id":"' + revision + '","inputs":' + sent + "}",
        signal), revision);
      if (signal.aborted) return;
      if (!answer) throw new Mismatch();
      setReceipt(answer);
      focusNext.current = resultHeading;
    });
  }

  const waiting = busy !== null || undefined;
  return <div className="joint-paper-content" ref={body}>
    <p>Inspect a joint pack 3 file, save that exact revision as a draft, then replay one paper decision of it on a
      recorded event contract and BTC/USD spot history.</p>
    <p className="market-caution">Research only. The replay runs in a ledger of its own. It never arms anything or
      touches a paper account, and its spot model is fixed and uncalibrated.</p>
    <div className="market-controls">
      <label className="market-field">Joint pack file
        <input type="file" accept=".json,application/json" aria-describedby={pack ? `${packChosen} ${packNote}` : packNote}
          onChange={event => {
            const input = event.currentTarget;
            const next = input.files?.[0];
            // Cleared at once, so choosing the same file again, as after editing it, is a new choice. The panel keeps it.
            input.value = "";
            choosePack(next);
          }} /></label>
      <button type="button" disabled={!pack} aria-disabled={waiting} onClick={inspect}>Inspect pack</button>
    </div>
    {pack && <p className="market-note" id={packChosen}>Chosen pack: {pack.name}</p>}
    <p className="market-note" id={packNote}>A joint pack 3 JSON file of at most 64 KiB. Inspect pack sends it to the
      workstation, which checks it and saves nothing.</p>
    {inspected && <Terms review={inspected.review} heading={termsHeading} />}
    {inspected && !saved && <div className="joint-paper-step">
      <p className="market-note" id={saveNote}>Save as draft keeps this exact revision in your strategy drafts. No engine
        can arm, schedule or backtest a joint pack, so this panel never offers to arm it.</p>
      <button type="button" aria-describedby={saveNote} aria-disabled={waiting} onClick={save}>Save as draft</button>
    </div>}
    {inspected && saved && <div className="joint-paper-step">
      <p tabIndex={-1} ref={savedRef}>{saved === "draft" ? "Saved as a draft. A joint pack never arms."
        : "This revision was already saved and validated. It keeps that state, and a joint pack never arms."}</p>
      <div className="market-controls">
        <label className="market-field">Event recording and spot history
          <input type="file" accept=".json,application/json"
            aria-describedby={inputs ? `${inputsChosen} ${inputsNote}` : inputsNote} onChange={event => {
              const input = event.currentTarget;
              const next = input.files?.[0];
              input.value = "";
              chooseInputs(next);
            }} /></label>
        <button type="button" disabled={!inputs} aria-disabled={waiting} onClick={replay}>Replay decision</button>
      </div>
      {inputs && <p className="market-note" id={inputsChosen}>Chosen inputs: {inputs.name}</p>}
      <p className="market-note" id={inputsNote}>One JSON object of at most 2 MiB with exactly an event recording,
        <code>recording</code>, and a spot history, <code>spot</code>. The workstation replays the saved revision on
        them in a temporary ledger of its own outside your Krellbot home, and saves nothing.</p>
    </div>}
    {busy && <p role="status">{BUSY[busy]}</p>}
    {problem && <p key={problem.id} role="alert" tabIndex={-1} ref={problemRef}>{problem.text}</p>}
    {receipt && <Result receipt={receipt} heading={resultHeading} />}
    {/* Other inputs, another pack or another replay clear the receipt, and with it this study and all it holds. */}
    {receipt && inspected && inputs && <JointStudy decision={{ revision_id: inspected.review.revision_id,
      receipt_sha256: receipt.receipt_sha256, inputs }} />}
  </div>;
}

/** Opens on demand. Nothing is sent until Inspect pack, and closing drops every answer and file. */
export function JointPaper() {
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  return <section className="market-panel joint-paper" aria-label="Joint BTC paper experiment">
    <div className="market-heading">
      <h2><button type="button" aria-controls={bodyId} aria-expanded={open} onClick={() => setOpen(!open)}>
        Joint BTC paper experiment</button></h2>
    </div>
    <div id={bodyId} className="joint-paper-body" hidden={!open}>{open && <Experiment />}</div>
  </section>;
}

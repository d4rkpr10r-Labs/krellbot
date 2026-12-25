import { Fragment, useEffect, useId, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { getCsrf } from "../../session";

/**
 * Share an experiment as a draft, or read and verify a draft from someone else (X-10, docs/experiments.md).
 *
 * Nothing runs until a button is pressed, and only Verify reruns a strategy. Every answer names the SHA-256 of
 * the bytes the workstation read. One that does not name the bytes chosen here, or that arrives after any input
 * changed, is never shown.
 */

const MIB = 1024 * 1024;
const LIMITS = { draft: 24 * MIB, pack: MIB, data: 24 * MIB };
// The route's own words for a file over its limit.
const TOO_LARGE = "Each experiment file can hold at most 24 MiB, and a pack at most 1 MiB.";
const NOT_TEXT = "Choose a JSON file saved as UTF-8 text.";
const UNREADABLE = "Krellbot could not read that file. Choose it again.";
const NO_FILES = "Choose the pack and the data files.";
const UNAVAILABLE = "The answer could not be checked, so nothing is shown. Try again.";
const OFFLINE = "The files could not be sent or the workstation did not answer. Try again.";
const HEX = /^[0-9a-f]{64}$/;

type Source = "rehearsal" | "spot" | "event";
type Draft = {
  status: "draft";
  embedded: boolean;
  kind: "spot" | "event_contract";
  count: number;
  input_sha256: string;
  pack_sha256: string;
};
type Made = { document: string; sha256: string; draft: Draft };
type Read = { sha256: string; text: string };
type Step = Record<string, unknown>;
type Result =
  | { status: "verified"; count: number }
  | { status: "mismatch"; group: string; index: number | null; expected: unknown; actual: unknown }
  | { status: "refused"; message: string };
type Answer = { status: number; body: unknown };

const SETTINGS = [
  ["starting_cash", "Starting cash"],
  ["fee_bps", "Fee per side (basis points)"],
  ["slippage_bps", "Slippage (basis points)"],
  ["slippage_mult", "Slippage multiplier"],
] as const;
type Settings = Record<(typeof SETTINGS)[number][0], string>;
// The rehearsal's own costs, which research uses for Kraken.
const DEFAULT_SETTINGS: Settings = { starting_cash: "10000", fee_bps: "40", slippage_bps: "5", slippage_mult: "1" };
// Groups a step can differ in, in the verifier's order, with the step fields each compares.
const STEP_GROUPS: Record<string, { name: string; fields: [string, string][] }> = {
  time: { name: "time", fields: [["at_ms", "Time (UTC)"]] },
  decision: {
    name: "decision",
    fields: [
      ["status", "Status"],
      ["reason", "Reason"],
      ["intent", "Intent"],
      ["limit", "Limit"],
      ["requested", "Requested"],
      ["stop", "Stop"],
    ],
  },
  fill: { name: "fills", fields: [["fills", "Fills"]] },
  fees: { name: "fees", fields: [["fees", "Fees"]] },
  settlement: { name: "settlement", fields: [["payout", "Payout"]] },
  quantity: { name: "quantity", fields: [["quantity", "Quantity"]] },
  cash: { name: "cash", fields: [["cash", "Cash"]] },
  count: { name: "step count", fields: [] },
};
// Differences that belong to no step.
const WHOLE_GROUPS: Record<string, string> = {
  engine: "The draft was recorded with another engine: another Krellbot or Python version, or another dependency lock.",
  input: "The data is not the input the draft names.",
  costs: "The costs differ from the draft's.",
  initial_state: "The starting cash or position differs from the draft's.",
  ledger: "Every step matches, but the final ledger differs.",
};

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const isHex = (value: unknown): value is string => typeof value === "string" && HEX.test(value);

/** Whether `value` is an object with exactly these keys, so nothing unexpected is shown or saved. */
function shaped(value: unknown, keys: string): value is Record<string, unknown> {
  if (!isRecord(value)) return false;
  const wanted = keys.split(" ");
  return Object.keys(value).length === wanted.length && wanted.every((key) => Object.hasOwn(value, key));
}

function draftOf(value: unknown): Draft | null {
  if (!shaped(value, "status embedded kind count input_sha256 pack_sha256")) return null;
  const { status, embedded, kind, count, input_sha256, pack_sha256 } = value;
  const valid =
    status === "draft" &&
    typeof embedded === "boolean" &&
    (kind === "spot" || kind === "event_contract") &&
    Number.isSafeInteger(count) &&
    (count as number) >= 1 &&
    isHex(input_sha256) &&
    isHex(pack_sha256);
  return valid ? (value as Draft) : null;
}

/** The verifier's result, checked in full. Anything else is not shown. */
function resultOf(value: unknown, draft: Draft): Result | null {
  if (!isRecord(value)) return null;
  if (value.status === "verified") {
    const valid =
      shaped(value, "status group index expected actual count sequence_sha256 ledger_sha256") &&
      value.group === null &&
      value.index === null &&
      value.count === draft.count &&
      isHex(value.sequence_sha256) &&
      isHex(value.ledger_sha256);
    return valid ? { status: "verified", count: draft.count } : null;
  }
  if (value.status === "mismatch" && shaped(value, "status group index expected actual")) {
    const { group, index, expected, actual } = value;
    if (typeof group !== "string") return null;
    if (Object.hasOwn(STEP_GROUPS, group)) {
      const steps = [expected, actual];
      const valid =
        Number.isSafeInteger(index) &&
        (index as number) >= 0 &&
        steps.every((step) => step === null || isRecord(step)) &&
        // Only a step that one side lacks is a count mismatch.
        (group === "count") === steps.includes(null);
      return valid ? { status: "mismatch", group, index: index as number, expected, actual } : null;
    }
    return Object.hasOwn(WHOLE_GROUPS, group) && index === null
      ? { status: "mismatch", group, index: null, expected, actual }
      : null;
  }
  if (value.status === "refused" && shaped(value, "status group index expected actual reason message")) {
    return typeof value.message === "string" && value.message ? { status: "refused", message: value.message } : null;
  }
  return null;
}

function hex(digest: ArrayBuffer): string {
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

/** The file's exact bytes as text, with their SHA-256, or the words that say why not. */
async function readFile(file: File, limit: number): Promise<Read | string> {
  if (file.size > limit) return TOO_LARGE;
  let bytes: ArrayBuffer;
  try {
    bytes = await file.arrayBuffer();
  } catch {
    return UNREADABLE;
  }
  let text: string;
  try {
    // A byte order mark stays in the text, so the workstation reads the file's exact bytes.
    text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
  } catch {
    return NOT_TEXT;
  }
  return { sha256: hex(await crypto.subtle.digest("SHA-256", bytes)), text };
}

async function post(command: string, body: Record<string, string>, signal: AbortSignal): Promise<Answer> {
  const response = await fetch("/api/v1/experiments/" + command, {
    method: "POST",
    credentials: "same-origin",
    redirect: "error",
    signal,
    headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
    body: JSON.stringify(body),
  });
  return { status: response.status, body: await response.json().catch(() => null) };
}

function refusal({ status, body }: Answer): string {
  // Only Tailscale answers 401: it no longer knows this login, as after a restart.
  if (status === 401) return "This page's session has ended. Reload the page and log in again.";
  if (status === 403 && isRecord(body) && body.code === "remote_read_only")
    return "This Tailscale session is read-only, so it can't make or check drafts. Use a local session on this computer.";
  if (status === 403) return "This page's session has ended. Reload the page, then try again.";
  // The routes answer in fixed words only.
  const message = isRecord(body) && isRecord(body.error) ? body.error.message : null;
  return typeof message === "string" && message ? message : UNAVAILABLE;
}

/**
 * The commands of one section. Each input change or new command makes every earlier answer and file read late,
 * and a late one is dropped.
 */
function useCommands() {
  const turn = useRef(0);
  const request = useRef<AbortController | null>(null);
  function change() {
    turn.current += 1;
    request.current?.abort();
    request.current = null;
  }
  // Closing the panel makes every answer late.
  useEffect(() => change, []);
  return {
    change,
    start() {
      change();
      const controller = new AbortController();
      request.current = controller;
      return { token: turn.current, signal: controller.signal };
    },
    late: (token: number) => token !== turn.current,
    end(token: number) {
      if (token === turn.current) request.current = null;
    },
  };
}

/**
 * Once a command ends with something to show below its button, focus it, unless the person moved focus
 * elsewhere meanwhile. The status line announces every outcome either way.
 */
function useOutcomeFocus(busy: boolean, pressed: RefObject<HTMLElement | null>, outcome: RefObject<HTMLElement | null>) {
  const wasBusy = useRef(false);
  useLayoutEffect(() => {
    const finished = wasBusy.current && !busy;
    wasBusy.current = busy;
    const active = document.activeElement;
    if (!finished || (active && active !== document.body && active !== pressed.current)) return;
    if (outcome.current?.firstElementChild) outcome.current.focus();
  }, [busy, pressed, outcome]);
}

function download(made: Made) {
  const url = URL.createObjectURL(new Blob([made.document], { type: "application/json" }));
  const link = document.createElement("a");
  link.download = "experiment-draft.json";
  link.href = url;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function steps(count: number) {
  return count === 1 ? "1 step" : `${count.toLocaleString("en-US")} steps`;
}

function summary(draft: Draft) {
  return `${draft.kind === "spot" ? "Spot" : "Prediction market"} experiment, ${steps(draft.count)}`;
}

function Overview({ draft, sha256, label }: { draft: Draft; sha256: string; label: string }) {
  return (
    <>
      {draft.embedded ? (
        <p className="kbot-research__panel-note">
          It carries the synthetic rehearsal: the built-in pack and 50 made-up hourly bars, not market data.
        </p>
      ) : (
        <p className="kbot-research__panel-note">
          It needs its original pack and data. Krellbot matches them by SHA-256 and never searches your disk.
        </p>
      )}
      <p className="kbot-research__hint">
        {label} SHA-256: <code>{sha256}</code>
      </p>
      <p className="kbot-research__hint">
        Pack SHA-256: <code>{draft.pack_sha256}</code>
      </p>
      <p className="kbot-research__hint">
        Data SHA-256: <code>{draft.input_sha256}</code>
      </p>
    </>
  );
}

type FileFieldProps = { label: string; hint?: string; input: RefObject<HTMLInputElement | null>; onChange: () => void };

function FileField({ label, hint, input, onChange }: FileFieldProps) {
  const id = useId();
  return (
    <div className="kbot-research__field">
      <label className="kbot-research__field-label" htmlFor={id}>
        {label}
      </label>
      <input
        id={id}
        ref={input}
        className="kbot-research__input"
        type="file"
        accept=".json,application/json"
        aria-describedby={hint ? id + "-hint" : undefined}
        onChange={onChange}
      />
      {hint && (
        <p className="kbot-research__hint" id={id + "-hint"}>
          {hint}
        </p>
      )}
    </div>
  );
}

async function chosen(field: RefObject<HTMLInputElement | null>, limit: number): Promise<Read | string> {
  const file = field.current?.files?.[0];
  return file ? readFile(file, limit) : NO_FILES;
}

function MakeDraft() {
  const commands = useCommands();
  const [source, setSource] = useState<Source>("rehearsal");
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS);
  const [made, setMade] = useState<Made | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const button = useRef<HTMLButtonElement>(null);
  const outcome = useRef<HTMLDivElement>(null);
  useOutcomeFocus(busy, button, outcome);

  const pack = useRef<HTMLInputElement>(null);
  const data = useRef<HTMLInputElement>(null);
  const hint = useId();

  function clear() {
    commands.change();
    setMade(null);
    setError("");
    setBusy(false);
  }

  async function make() {
    // The button stays focusable while busy, so a repeated press must not send a second command.
    if (busy) return;
    const { token, signal } = commands.start();
    setMade(null);
    setError("");
    setBusy(true);
    try {
      let body: Record<string, string> = { source };
      if (source !== "rehearsal") {
        // The files the controls hold now, read once.
        const files = [await chosen(pack, LIMITS.pack), await chosen(data, LIMITS.data)];
        if (commands.late(token)) return;
        const problem = files.find((file): file is string => typeof file === "string");
        if (problem) {
          setError(problem);
          return;
        }
        const [packFile, dataFile] = files as Read[];
        body = { ...body, pack: packFile.text, data: dataFile.text, ...(source === "spot" ? settings : {}) };
      }
      let answer: Answer;
      try {
        answer = await post("export", body, signal);
      } catch {
        if (!commands.late(token)) setError(OFFLINE);
        return;
      }
      if (commands.late(token)) return;
      if (answer.status !== 200) {
        setError(refusal(answer));
        return;
      }
      const sent = answer.body;
      const draft = shaped(sent, "document sha256 draft") ? draftOf(sent.draft) : null;
      const text = isRecord(sent) ? sent.document : null;
      const digest = isRecord(sent) ? sent.sha256 : null;
      // The draft is checked against its own digest before it can be saved.
      const sealed =
        draft !== null &&
        typeof text === "string" &&
        isHex(digest) &&
        hex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text))) === digest;
      if (commands.late(token)) return;
      if (sealed) setMade({ document: text, sha256: digest, draft });
      else setError(UNAVAILABLE);
    } catch {
      if (!commands.late(token)) setError(UNAVAILABLE);
    } finally {
      if (!commands.late(token)) {
        commands.end(token);
        setBusy(false);
      }
    }
  }

  const title = useId();
  return (
    <section className="kbot-research__panel" aria-labelledby={title}>
      <h2 className="kbot-research__panel-title" id={title}>
        Make a draft to share
      </h2>
      <p className="kbot-research__panel-note">
        A draft holds the experiment's steps without its pack, market names or data: only their SHA-256 links them.
        It still shows each step's time, codes, fills, fees and cash, the costs, the starting cash, any holdout dates
        and the engine version. It is not anonymous. A digest can identify a public pack or dataset, and prices
        with their times can identify the market. Review it before you share it. Nothing is saved here.
      </p>
      <label className="kbot-research__field">
        <span className="kbot-research__field-label">Experiment</span>
        <select
          className="kbot-research__input"
          value={source}
          onChange={(event) => {
            clear();
            setSource(event.target.value as Source);
          }}
        >
          <option value="rehearsal">Synthetic rehearsal (50 made-up hourly bars)</option>
          <option value="spot">Spot pack and candles</option>
          <option value="event">Prediction pack and recording</option>
        </select>
      </label>
      {source === "rehearsal" ? (
        <p className="kbot-research__panel-note">
          The built-in pack on synthetic data, with 10,000 starting cash, a fee of 40 basis points per side and 5
          basis points of slippage. The draft carries both, so it verifies without files.
        </p>
      ) : (
        // Keyed by source, so a control from another source never brings back its file.
        <Fragment key={source}>
          <FileField label="Pack file" input={pack} onChange={clear} />
          <FileField
            label="Data file"
            input={data}
            onChange={clear}
            hint={
              source === "spot"
                ? "A krellbot.candles.v1 file: one row per bar, with no gaps, for one of the pack's markets."
                : "A prediction recording. The contract runs without a queue assumption."
            }
          />
        </Fragment>
      )}
      {source === "spot" && (
        <>
          {SETTINGS.map(([key, label]) => (
            <label className="kbot-research__field" key={key}>
              <span className="kbot-research__field-label">{label}</span>
              <input
                className="kbot-research__input"
                inputMode={key === "starting_cash" || key === "slippage_mult" ? "decimal" : "numeric"}
                aria-describedby={hint}
                value={settings[key]}
                onChange={(event) => {
                  clear();
                  setSettings({ ...settings, [key]: event.target.value });
                }}
              />
            </label>
          ))}
          <p className="kbot-research__hint" id={hint}>
            Write amounts as plain decimals with no trailing zeros, such as 10000 or 1.5. Fees and slippage are whole
            basis points: 40 is 0.40%.
          </p>
        </>
      )}
      {/* aria-disabled, not disabled, while busy: a disabled button would drop keyboard focus. */}
      <button
        type="button"
        ref={button}
        className="kbot-research__action kbot-research__action--primary"
        aria-disabled={busy}
        onClick={() => void make()}
      >
        Make draft
      </button>
      {/* Mounted before any command, so each outcome is announced once. */}
      <p className="kbot-research__panel-note" role="status">
        {busy ? "Making the draft…" : made ? `Draft ready: ${summary(made.draft)}.` : ""}
      </p>
      <div ref={outcome} tabIndex={-1}>
        {error && (
          <p className="kbot-research__error" role="alert">
            {error}
          </p>
        )}
        {made && (
          <>
            <Overview draft={made.draft} sha256={made.sha256} label="Draft" />
            <button type="button" className="kbot-research__action" onClick={() => download(made)}>
              Download draft
            </button>
          </>
        )}
      </div>
    </section>
  );
}

function amount(value: unknown): string {
  if (value === null) return "none";
  return typeof value === "string" ? value : "unreadable";
}

function fills(value: unknown): string {
  if (!Array.isArray(value)) return "unreadable";
  if (!value.length) return "none";
  return value
    .map((fill) =>
      isRecord(fill)
        ? `${amount(fill.side)} ${amount(fill.quantity)} at ${amount(fill.price)}, fee ${amount(fill.fee)}` +
          (fill.is_stop === true ? ", stop" : "")
        : "unreadable",
    )
    .join("; ");
}

function shown(field: string, step: Step): string {
  if (field === "fills") return fills(step.fills);
  if (field === "at_ms") {
    const ms = step.at_ms;
    return Number.isSafeInteger(ms) && Math.abs(ms as number) <= 8.64e15
      ? new Date(ms as number).toISOString().replace(".000Z", "Z")
      : "unreadable";
  }
  return amount(step[field]);
}

/** The group's fields that differ, or all of them if none can be told apart here. */
function differing(fields: [string, string][], expected: Step, actual: Step) {
  const changed = fields.filter(([field]) => JSON.stringify(expected[field]) !== JSON.stringify(actual[field]));
  return changed.length ? changed : fields;
}

function engine(value: unknown): string | null {
  return isRecord(value) && typeof value.version === "string" && typeof value.python === "string"
    ? `Krellbot ${value.version} on Python ${value.python}`
    : null;
}

function Mismatch({ result }: { result: Extract<Result, { status: "mismatch" }> }) {
  if (result.index === null) {
    const [recorded, here] = [engine(result.expected), engine(result.actual)];
    return result.group === "engine" && recorded && here ? (
      <p className="kbot-research__hint">
        Draft: {recorded}. Here: {here}.
      </p>
    ) : null;
  }
  const group = STEP_GROUPS[result.group];
  const expected = result.expected as Step | null;
  const actual = result.actual as Step | null;
  return (
    <>
      <p className="kbot-research__panel-note">Steps count from 0, as in the draft.</p>
      {group.fields.length === 0 ? (
        <p className="kbot-research__panel-note">
          Step {result.index} is only in {expected ? "the draft" : "this rerun"}.
        </p>
      ) : (
        differing(group.fields, expected as Step, actual as Step).map(([field, label]) => (
          <p className="kbot-research__hint" key={field}>
            {label} in the draft: {shown(field, expected as Step)}. In this rerun: {shown(field, actual as Step)}.
          </p>
        ))
      )}
    </>
  );
}

function verdict(result: Result): string {
  if (result.status === "verified") return `Verified: all ${steps(result.count)} reproduce on this workstation.`;
  if (result.status === "refused") return "Not verified: this workstation refused the rerun.";
  if (result.index === null) return `Does not verify. ${WHOLE_GROUPS[result.group]}`;
  return `Does not verify. First mismatch at step ${result.index}: ${STEP_GROUPS[result.group].name}.`;
}

function CheckDraft() {
  const commands = useCommands();
  const [read, setRead] = useState<{ file: Read; draft: Draft } | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState<"" | "reading" | "verifying">("");
  const [error, setError] = useState("");
  const pressed = useRef<HTMLButtonElement | null>(null);
  const readButton = useRef<HTMLButtonElement>(null);
  const verifyButton = useRef<HTMLButtonElement>(null);
  const outcome = useRef<HTMLDivElement>(null);
  useOutcomeFocus(busy !== "", pressed, outcome);

  const draftFile = useRef<HTMLInputElement>(null);
  const pack = useRef<HTMLInputElement>(null);
  const data = useRef<HTMLInputElement>(null);

  function clearResult() {
    commands.change();
    setResult(null);
    setError("");
    setBusy("");
  }
  // The attachment controls leave with the overview, so another draft's files never carry over.
  function clearDraft() {
    clearResult();
    setRead(null);
  }

  async function readDraft() {
    if (busy) return;
    pressed.current = readButton.current;
    const { token, signal } = commands.start();
    setRead(null);
    setResult(null);
    setError("");
    setBusy("reading");
    try {
      const file = await chosen(draftFile, LIMITS.draft);
      if (commands.late(token)) return;
      if (typeof file === "string") {
        setError(file === NO_FILES ? "Choose a draft file." : file);
        return;
      }
      let answer: Answer;
      try {
        answer = await post("inspect", { document: file.text }, signal);
      } catch {
        if (!commands.late(token)) setError(OFFLINE);
        return;
      }
      if (commands.late(token)) return;
      if (answer.status !== 200) {
        setError(refusal(answer));
        return;
      }
      const sent = answer.body;
      const draft = shaped(sent, "sha256 draft") && sent.sha256 === file.sha256 ? draftOf(sent.draft) : null;
      if (draft) setRead({ file, draft });
      else setError(UNAVAILABLE);
    } catch {
      if (!commands.late(token)) setError(UNAVAILABLE);
    } finally {
      if (!commands.late(token)) {
        commands.end(token);
        setBusy("");
      }
    }
  }

  async function verifyDraft() {
    if (busy || !read) return;
    pressed.current = verifyButton.current;
    const { token, signal } = commands.start();
    setResult(null);
    setError("");
    setBusy("verifying");
    try {
      // The bytes read above, so the verdict is for the draft whose overview is shown.
      let body: Record<string, string> = { document: read.file.text };
      if (!read.draft.embedded) {
        const files = [await chosen(pack, LIMITS.pack), await chosen(data, LIMITS.data)];
        if (commands.late(token)) return;
        const problem = files.find((file): file is string => typeof file === "string");
        if (problem) {
          setError(problem);
          return;
        }
        const [packFile, dataFile] = files as Read[];
        body = { ...body, pack: packFile.text, data: dataFile.text };
      }
      let answer: Answer;
      try {
        answer = await post("verify", body, signal);
      } catch {
        if (!commands.late(token)) setError(OFFLINE);
        return;
      }
      if (commands.late(token)) return;
      if (answer.status !== 200) {
        setError(refusal(answer));
        return;
      }
      const sent = answer.body;
      const checked = shaped(sent, "sha256 result") && sent.sha256 === read.file.sha256 ? resultOf(sent.result, read.draft) : null;
      if (checked) setResult(checked);
      else setError(UNAVAILABLE);
    } catch {
      if (!commands.late(token)) setError(UNAVAILABLE);
    } finally {
      if (!commands.late(token)) {
        commands.end(token);
        setBusy("");
      }
    }
  }

  const title = useId();
  const status =
    busy === "reading"
      ? "Reading the draft…"
      : busy === "verifying"
        ? "Verifying the draft…"
        : result
          ? verdict(result)
          : read
            ? `Draft read: ${summary(read.draft)}. Not verified.`
            : "";
  return (
    <section className="kbot-research__panel" aria-labelledby={title}>
      <h2 className="kbot-research__panel-title" id={title}>
        Check a draft
      </h2>
      <p className="kbot-research__panel-note">
        Reading a draft runs nothing. Verify reruns its strategy here, in memory, and saves nothing. Once started, a
        verification runs to its end, which can take minutes for a large draft. A match shows only that these files
        reproduce these steps, not that they are genuine or that the strategy profits.
      </p>
      <FileField label="Draft file" input={draftFile} onChange={clearDraft} />
      <button
        type="button"
        ref={readButton}
        className="kbot-research__action"
        aria-disabled={busy !== ""}
        onClick={() => void readDraft()}
      >
        Read draft
      </button>
      {read && (
        <>
          <Overview draft={read.draft} sha256={read.file.sha256} label="Draft file" />
          {!read.draft.embedded && (
            <>
              <FileField label="Original pack file" input={pack} onChange={clearResult} />
              <FileField label="Original data file" input={data} onChange={clearResult} />
            </>
          )}
          <button
            type="button"
            ref={verifyButton}
            className="kbot-research__action kbot-research__action--primary"
            aria-disabled={busy !== ""}
            onClick={() => void verifyDraft()}
          >
            Verify draft
          </button>
        </>
      )}
      <p className="kbot-research__panel-note" role="status">
        {status}
      </p>
      <div ref={outcome} tabIndex={-1}>
        {error && (
          <p className="kbot-research__error" role="alert">
            {error}
          </p>
        )}
        {result?.status === "mismatch" && <Mismatch result={result} />}
        {result?.status === "refused" && <p className="kbot-research__panel-note">{result.message}</p>}
        {result?.status === "verified" && read?.draft.embedded && (
          <p className="kbot-research__panel-note">Synthetic rehearsal data, not market performance.</p>
        )}
      </div>
    </section>
  );
}

export function ExperimentPanel() {
  const [open, setOpen] = useState(false);
  return (
    <details className="kbot-research__disclosure" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Share or verify an experiment</summary>
      {open && (
        <>
          <MakeDraft />
          <CheckDraft />
        </>
      )}
    </details>
  );
}

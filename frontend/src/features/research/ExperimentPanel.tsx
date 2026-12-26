import { Fragment, useEffect, useId, useRef, useState, type RefObject } from "react";
import { getCsrf } from "../../session";

/**
 * Share an experiment as a draft, or read and verify a draft from someone else (X-10, docs/experiments.md).
 *
 * Nothing runs until a button is pressed, and only Verify reruns a strategy. A draft or verification names the
 * SHA-256 of the bytes the workstation read. One that does not name the bytes chosen here, or that arrives after any
 * input changed, is never shown. The status line announces each outcome once, and an error is its own alert.
 */

const MIB = 1024 * 1024;
const LIMITS = { draft: 24 * MIB, pack: MIB, data: 24 * MIB };
// The route's own words for a file over its limit.
const TOO_LARGE = "Each experiment file can hold at most 24 MiB, and a pack at most 1 MiB.";
const NOT_TEXT = "Choose a JSON file saved as UTF-8 text.";
// A spot pack's candles can also be the dataset CSV Research saved. The workstation knows it by its first line.
const CANDLE_FILES = ".json,application/json,.csv,text/csv";
const NOT_CANDLE_TEXT = "Choose a JSON or CSV file saved as UTF-8 text.";
const CSV_MARKET = "Krellbot can't tell which market or timeframe a CSV holds: it uses the pack's.";
const UNREADABLE = "Krellbot could not read that file. Choose it again.";
const NO_FILES = "Choose the pack and the data files.";
const UNAVAILABLE = "The answer could not be checked, so nothing is shown. Try again.";
const OFFLINE = "The files could not be sent or the workstation did not answer. Try again.";
// The workstation runs each command to its end, whatever happens to the request that sent it.
const NO_STOP = "Changing anything here or closing this panel does not stop it.";
const LEFT = "An earlier command may still be finishing on this workstation. Its answer will not be shown.";
const LEFT_BUSY =
  "An earlier command is still finishing on this workstation, and its answer will not be shown. Try again when it ends.";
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
// A command whose answer this panel dropped may still hold the workstation, until the workstation answers again.
type Panel = { left: boolean; leave: () => void; answered: () => void };

// Each setting, with what to type in it.
const SETTINGS = [
  ["starting_cash", "Starting cash", "a number above 0, such as 10000 or 2500.5, with no thousands separators"],
  ["fee_bps", "Fee per side (basis points)", "a whole number from 0 to 10000, such as 40 for 0.40%"],
  ["slippage_bps", "Slippage (basis points)", "a whole number from 0 to 10000, such as 5"],
  ["slippage_mult", "Slippage multiplier", "a number of 0 or more, such as 1 or 1.5, with no thousands separators"],
] as const;
type Settings = Record<(typeof SETTINGS)[number][0], string>;
// The rehearsal's own costs, which research uses for Kraken.
const DEFAULT_SETTINGS: Settings = { starting_cash: "10000", fee_bps: "40", slippage_bps: "5", slippage_mult: "1" };
// The manifest's amount: no sign, exponent, separator or trailing zero.
const AMOUNT = /^(?:0|[1-9][0-9]{0,35})(?:\.[0-9]{0,59}[1-9])?$/;
const MAX_CASH = "1" + "0".repeat(20);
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

/** The settings without spaces or a fraction's trailing zeros, trimmed as text and never read as floats. */
function tidy(settings: Settings): Settings {
  const tidied = { ...settings };
  for (const [key] of SETTINGS) {
    const text = settings[key].trim();
    tidied[key] = /^[0-9]+\.[0-9]*$/.test(text) ? text.replace(/0+$/, "").replace(/\.$/, "") : text;
  }
  return tidied;
}

/** Words naming the first setting the library refuses and what to type there, or "" when it takes them all. */
function settingsProblem(settings: Settings): string {
  for (const [key, label, rule] of SETTINGS) {
    const text = settings[key];
    const valid = key.endsWith("_bps")
      ? /^[0-9]{1,5}$/.test(text) && Number(text) <= 10000
      : AMOUNT.test(text) && (key === "slippage_mult" || /[1-9]/.test(text));
    if (!valid) return `${label}: type ${rule}.`;
  }
  const { starting_cash: cash, slippage_bps: bps, slippage_mult: mult } = settings;
  if (cash.split(".")[0].length > 20 && cash !== MAX_CASH) return `Starting cash: type at most ${MAX_CASH}.`;
  // Slippage stays below the price: the multiplier times the basis points is under 10000.
  const [whole, fraction = ""] = mult.split(".");
  return BigInt(whole + fraction) * BigInt(bps) < 10000n * 10n ** BigInt(fraction.length)
    ? ""
    : "Slippage (basis points) times the slippage multiplier must be below 10000.";
}

function hex(digest: ArrayBuffer): string {
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

/** The file's exact bytes as text, with their SHA-256, or the words that say why not. */
async function readFile(file: File, limit: number, notText = NOT_TEXT): Promise<Read | string> {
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
    return notText;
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

function refusal({ status, body }: Answer, left: boolean): string {
  // Only Tailscale answers 401: it no longer knows this login, as after a restart.
  if (status === 401) return "This page's session has ended. Reload the page and log in again.";
  if (status === 403 && isRecord(body) && body.code === "remote_read_only")
    return "This Tailscale session is read-only, so it can't make or check drafts. Use a local session on this computer.";
  if (status === 403) return "This page's session has ended. Reload the page, then try again.";
  const error = isRecord(body) && isRecord(body.error) ? body.error : {};
  if (left && error.code === "experiment_busy") return LEFT_BUSY;
  // The routes answer in fixed words only.
  return typeof error.message === "string" && error.message ? error.message : UNAVAILABLE;
}

/**
 * The commands of one section. Each input change or new command makes every earlier answer and file read late,
 * and a late one is dropped. The workstation still runs a command it was sent, so `leave` hears of each one dropped.
 */
function useCommands(leave: () => void) {
  const turn = useRef(0);
  const request = useRef<AbortController | null>(null);
  function change() {
    turn.current += 1;
    if (!request.current) return;
    request.current.abort();
    request.current = null;
    leave();
  }
  // Closing the panel makes every answer late.
  useEffect(() => change, []);
  return {
    change,
    start() {
      change();
      return turn.current;
    },
    late: (token: number) => token !== turn.current,
    async send(command: string, body: Record<string, string>) {
      const controller = new AbortController();
      request.current = controller;
      try {
        return await post(command, body, controller.signal);
      } finally {
        if (request.current === controller) request.current = null;
      }
    },
  };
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

type FileFieldProps = {
  label: string;
  hint?: string;
  accept?: string;
  input: RefObject<HTMLInputElement | null>;
  onChange: () => void;
};

function FileField({ label, hint, accept = ".json,application/json", input, onChange }: FileFieldProps) {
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
        accept={accept}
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

async function chosen(field: RefObject<HTMLInputElement | null>, limit: number, notText?: string): Promise<Read | string> {
  const file = field.current?.files?.[0];
  return file ? readFile(file, limit, notText) : NO_FILES;
}

function MakeDraft({ panel }: { panel: Panel }) {
  const commands = useCommands(panel.leave);
  const [source, setSource] = useState<Source>("rehearsal");
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS);
  const [made, setMade] = useState<Made | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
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
    const token = commands.start();
    setMade(null);
    setError("");
    setBusy(true);
    try {
      let body: Record<string, string> = { source };
      if (source !== "rehearsal") {
        const costs = source === "spot" ? tidy(settings) : null;
        const wrong = costs && settingsProblem(costs);
        if (wrong) {
          setError(wrong);
          return;
        }
        // The files the controls hold now, read once.
        const notText = source === "spot" ? NOT_CANDLE_TEXT : NOT_TEXT;
        const files = [await chosen(pack, LIMITS.pack), await chosen(data, LIMITS.data, notText)];
        if (commands.late(token)) return;
        const problem = files.find((file): file is string => typeof file === "string");
        if (problem) {
          setError(problem);
          return;
        }
        const [packFile, dataFile] = files as Read[];
        body = { ...body, pack: packFile.text, data: dataFile.text, ...costs };
      }
      let answer: Answer;
      try {
        answer = await commands.send("export", body);
      } catch {
        if (!commands.late(token)) setError(OFFLINE);
        return;
      }
      if (commands.late(token)) return;
      if (answer.status !== 200) {
        setError(refusal(answer, panel.left));
        return;
      }
      panel.answered();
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
      if (!commands.late(token)) setBusy(false);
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
        It still shows the Krellbot and Python versions and the dependency lock's digest, the timeframe, the costs,
        the starting cash, any holdout dates and their lock's digest, and each step's time, codes, limit, stop and
        requested amounts, fills, fees, cash, quantity and payout. A prediction draft's fee model can name its venue.
        It is not anonymous. A digest can identify a public pack or dataset, and prices with their times can
        identify the market. Review it before you share it. Nothing is saved here.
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
            accept={source === "spot" ? CANDLE_FILES : undefined}
            hint={
              source === "spot"
                ? "A krellbot.candles.v1 file: one row per bar, with no gaps, for one of the pack's markets. If the pack" +
                  " lists one market, the dataset CSV Research saved for it at the pack's timeframe works too. " +
                  CSV_MARKET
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
            Write amounts as plain decimals, such as 10000 or 1.5. Fees and slippage are whole basis points: 40 is
            0.40%.
          </p>
        </>
      )}
      {/* aria-disabled, not disabled, while busy: a disabled button would drop keyboard focus. */}
      <button type="button" className="kbot-research__action" aria-disabled={busy} onClick={() => void make()}>
        Make draft
      </button>
      {/* Mounted before any command, so a change of its text is announced. */}
      <p className="kbot-research__panel-note" role="status">
        {busy ? `Making the draft… ${NO_STOP}` : made ? `Draft ready: ${summary(made.draft)}.` : ""}
      </p>
      <div>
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
    if (result.group !== "engine" || !recorded || !here) return null;
    return (
      <p className="kbot-research__hint">
        {recorded === here ? `Both use ${here}. Only the dependency lock differs.` : `Draft: ${recorded}. Here: ${here}.`}
      </p>
    );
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

function CheckDraft({ panel }: { panel: Panel }) {
  const commands = useCommands(panel.leave);
  const [read, setRead] = useState<{ file: Read; draft: Draft } | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState<"" | "reading" | "verifying">("");
  const [error, setError] = useState("");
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
    const token = commands.start();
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
        answer = await commands.send("inspect", { document: file.text });
      } catch {
        if (!commands.late(token)) setError(OFFLINE);
        return;
      }
      if (commands.late(token)) return;
      if (answer.status !== 200) {
        setError(refusal(answer, panel.left));
        return;
      }
      panel.answered();
      const sent = answer.body;
      const draft = shaped(sent, "sha256 draft") && sent.sha256 === file.sha256 ? draftOf(sent.draft) : null;
      if (draft) setRead({ file, draft });
      else setError(UNAVAILABLE);
    } catch {
      if (!commands.late(token)) setError(UNAVAILABLE);
    } finally {
      if (!commands.late(token)) setBusy("");
    }
  }

  async function verifyDraft() {
    if (busy || !read) return;
    const token = commands.start();
    setResult(null);
    setError("");
    setBusy("verifying");
    try {
      // The bytes read above, so the verdict is for the draft whose overview is shown.
      let body: Record<string, string> = { document: read.file.text };
      if (!read.draft.embedded) {
        const notText = read.draft.kind === "spot" ? NOT_CANDLE_TEXT : NOT_TEXT;
        const files = [await chosen(pack, LIMITS.pack), await chosen(data, LIMITS.data, notText)];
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
        answer = await commands.send("verify", body);
      } catch {
        if (!commands.late(token)) setError(OFFLINE);
        return;
      }
      if (commands.late(token)) return;
      if (answer.status !== 200) {
        setError(refusal(answer, panel.left));
        return;
      }
      panel.answered();
      const sent = answer.body;
      const checked = shaped(sent, "sha256 result") && sent.sha256 === read.file.sha256 ? resultOf(sent.result, read.draft) : null;
      if (checked) setResult(checked);
      else setError(UNAVAILABLE);
    } catch {
      if (!commands.late(token)) setError(UNAVAILABLE);
    } finally {
      if (!commands.late(token)) setBusy("");
    }
  }

  const title = useId();
  const status =
    busy === "reading"
      ? `Reading the draft… ${NO_STOP}`
      : busy === "verifying"
        ? `Verifying the draft… ${NO_STOP}`
        : result
          ? verdict(result)
          : read && !error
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
      <button type="button" className="kbot-research__action" aria-disabled={busy !== ""} onClick={() => void readDraft()}>
        Read draft
      </button>
      {read && (
        <>
          <Overview draft={read.draft} sha256={read.file.sha256} label="Draft file" />
          {!read.draft.embedded && (
            <>
              <FileField label="Original pack file" input={pack} onChange={clearResult} />
              <FileField
                label="Original data file"
                input={data}
                onChange={clearResult}
                accept={read.draft.kind === "spot" ? CANDLE_FILES : undefined}
                hint={
                  read.draft.kind === "spot"
                    ? "The bars the draft was made from: a krellbot.candles.v1 file, or the dataset CSV Research saved" +
                      " if the pack lists one market and the draft was made at the pack's timeframe. " +
                      CSV_MARKET
                    : undefined
                }
              />
            </>
          )}
          <button
            type="button"
            className="kbot-research__action"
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
      <div>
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
  const [left, setLeft] = useState(false);
  const panel: Panel = { left, leave: () => setLeft(true), answered: () => setLeft(false) };
  return (
    <details className="kbot-research__disclosure" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Share or verify an experiment</summary>
      {open && (
        <>
          {left && <p className="kbot-research__panel-note">{LEFT}</p>}
          <MakeDraft panel={panel} />
          <CheckDraft panel={panel} />
        </>
      )}
    </details>
  );
}

import { useEffect, useId, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { getCsrf } from "../../session";
import "./HistoricalForecastPanel.css";

const ROUTE = "/api/v1/prediction-forecasts/assessment/history";
/** The most the workstation reads of one forecast history (ADR 1205). */
const LIMIT = 2 * 1024 * 1024;
const MAX_ROWS = 2000;
/** Names the floors below (ADR 1207). An answer in any other format is not one this page can read. */
const FORMAT = "forecast-history-assessment/v1";
/** The workstation resamples event groups with this seed (ADR 1203). Any other seed is not its answer. */
export const SEED = 4703;
/** A calibration range with fewer forecasts than this shows no YES share. */
const FEW = 10;
/**
 * How far the difference may stray from the midpoint's Brier less the forecast's. The workstation rounds each of the
 * three once, to 48 significant digits, so they agree within 2e-47. Reading them as numbers here adds under 5e-16.
 */
export const AGREE = 1e-12;
/**
 * Version 1 coverage floors (ADR 1206). The workstation applies them. The page only checks that an answer agrees with
 * its own counts, so it never shows a figure the workstation withheld. The study panel checks its comparisons with the
 * same floors (ADR 1308).
 */
export const SCORED_FORECASTS = 100;
export const EVENT_GROUPS = 30;
const MIDPOINT_SHARE = [4, 5] as const;
const FLOORS = {
  scored_forecasts: "Scored forecasts",
  paired_midpoints: "Forecasts with a midpoint",
  event_groups: "Event groups with a midpoint",
};
/** What each part of a history rests on. A digest identifies bytes. Everything else is only declared by the file. */
const BASIS = {
  document_bytes: "sha256", reading_bytes: "sha256", reading_contents: "declared", midpoints: "declared",
  times: "declared", probabilities: "declared", outcomes: "declared", events: "declared",
};
const ANSWER_KEYS = ["format", "made", "registry", "basis", "input_sha256", "excluded", "readings", "scores"];
const SCORE_KEYS = ["n", "brier", "paired", "unmatched", "paired_brier", "midpoint_brier", "difference", "clusters",
  "seed", "interval", "deciles", "spreads"];
const COVERAGE_KEYS = ["coverage_only", "n", "paired", "unmatched", "clusters", "missed"];
const HORIZONS = ["resolution", "1h", "24h", "7d"];
const MARKET_IDS: Record<string, RegExp> = {
  kalshi: /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/,
  polymarket: /^[1-9][0-9]{0,19}$/,
};

type Value = string | null;
type Decile = { n: number; forecast: Value; observed: Value };
type Spread = { n: number; brier: Value; midpoint_brier: Value };
type Scores = {
  n: number; paired: number; unmatched: number; clusters: number; seed: number;
  brier: Value; paired_brier: Value; midpoint_brier: Value; difference: Value;
  interval: [string, string] | null; deciles: Decile[]; spreads: Spread[];
};
type Floor = keyof typeof FLOORS;
export type Missed = { floor: Floor; required: number; short: number };
type Coverage = { coverage_only: true; n: number; paired: number; unmatched: number; clusters: number; missed: Missed[] };
type Assessment = {
  input_sha256: string;
  excluded: { skipped: number; pending: number; void: number };
  scores: Coverage | (Scores & { coverage_only: false });
};
type Result = Assessment & { name: string };

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
/** Exactly these fields, so an answer carrying anything more, such as a verdict, is refused. */
const exactly = (v: Record<string, unknown>, fields: string[]) =>
  Object.keys(v).length === fields.length && fields.every(field => Object.hasOwn(v, field));
const count = (v: unknown): v is number => Number.isSafeInteger(v) && (v as number) >= 0;
const hash = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{64}$/.test(v);
const decimal = (v: unknown, min: number, max: number): v is string =>
  typeof v === "string" && /^-?\d+(\.\d+)?$/.test(v) && Number(v) >= min && Number(v) <= max;
const plural = (n: number, one: string, many = one + "s") => n.toLocaleString("en") + " " + (n === 1 ? one : many);

/** A mean is known only when it averages something. */
function metric(v: unknown, size: number, min = 0, max = 1) {
  return size > 0 ? decimal(v, min, max) : v === null;
}

/** Each floor these counts miss, as the workstation works it out: in whole numbers, so no rounding meets one. */
export function missed(n: number, paired: number, clusters: number): Missed[] {
  const floors: [Floor, number, number][] = [
    ["scored_forecasts", SCORED_FORECASTS, n],
    ["paired_midpoints", Math.ceil((MIDPOINT_SHARE[0] * n) / MIDPOINT_SHARE[1]), paired],
    ["event_groups", EVENT_GROUPS, clusters],
  ];
  return floors.filter(([, need, have]) => have < need).map(([floor, required, have]) => ({ floor, required, short: required - have }));
}

function figures(s: Record<string, unknown>): s is Scores {
  const { n, paired, unmatched, clusters, interval, deciles, spreads } = s;
  if (s.seed !== SEED || !count(n) || !count(paired) || !count(unmatched) || !count(clusters)) return false;
  if (!metric(s.brier, n) || !metric(s.paired_brier, paired) || !metric(s.midpoint_brier, paired)
    || !metric(s.difference, paired, -1)) return false;
  // The difference is the midpoint's Brier less the forecast's, on the same pairs, so one that contradicts them is refused.
  if (paired > 0 && !(Math.abs(Number(s.difference) - (Number(s.midpoint_brier) - Number(s.paired_brier))) <= AGREE))
    return false;
  // The workstation resamples only two or more groups. A one-group interval is refused, never shown.
  if (clusters >= 2 ? !(Array.isArray(interval) && interval.length === 2 && interval.every(x => decimal(x, -1, 1))
    && Number(interval[0]) <= Number(interval[1])) : interval !== null) return false;
  if (!Array.isArray(deciles) || deciles.length !== 10 || !Array.isArray(spreads) || spreads.length !== 3) return false;
  const ranges = deciles.every((d: unknown, i) => isObject(d) && exactly(d, ["n", "forecast", "observed"]) && count(d.n)
    && metric(d.forecast, d.n, i / 10, (i + 1) / 10) && metric(d.observed, d.n));
  const buckets = spreads.every((d: unknown) => isObject(d) && exactly(d, ["n", "brier", "midpoint_brier"]) && count(d.n)
    && metric(d.brier, d.n) && metric(d.midpoint_brier, d.n));
  return ranges && buckets && (deciles as Decile[]).reduce((sum, d) => sum + d.n, 0) === n
    && (spreads as Spread[]).reduce((sum, d) => sum + d.n, 0) === paired;
}

const reading = (r: unknown) => isObject(r) && exactly(r, ["provider", "market_id", "horizon", "frame_sha256"])
  && typeof r.provider === "string" && Object.hasOwn(MARKET_IDS, r.provider) && typeof r.market_id === "string"
  && MARKET_IDS[r.provider].test(r.market_id) && HORIZONS.includes(r.horizon as string) && hash(r.frame_sha256);

/** The answer, or null when any part of it is unreadable or contradicts another part or the floors. */
function readAssessment(v: unknown): Assessment | null {
  if (!isObject(v) || !exactly(v, ANSWER_KEYS) || v.format !== FORMAT || v.made !== "after_the_fact"
    || v.registry !== "untouched" || !hash(v.input_sha256)) return null;
  const { basis, excluded, readings, scores: s } = v;
  // The page says the file only declares its times, outcomes and readings, so an answer claiming more is refused.
  if (!isObject(basis) || !exactly(basis, Object.keys(BASIS))
    || Object.entries(BASIS).some(([key, value]) => basis[key] !== value)) return null;
  if (!isObject(excluded) || !exactly(excluded, ["skipped", "pending", "void"])) return null;
  const { skipped, pending, void: voided } = excluded;
  if (!count(skipped) || !count(pending) || !count(voided) || !isObject(s)) return null;
  const { n, paired, unmatched, clusters } = s;
  if (!count(n) || !count(paired) || !count(unmatched) || !count(clusters)) return null;
  // Every row of the file is scored, skipped, pending or void.
  const rows = n + skipped + pending + voided;
  if (paired + unmatched !== n || clusters > paired || (clusters === 0) !== (paired === 0) || rows < 1 || rows > MAX_ROWS)
    return null;
  // One reading for each forecast with a midpoint.
  if (!Array.isArray(readings) || readings.length !== paired || !readings.every(reading)
    || new Set(readings.map(r => JSON.stringify([r.provider, r.market_id, r.horizon]))).size !== paired) return null;
  const floors = missed(n, paired, clusters);
  if (s.coverage_only === true) {
    // Below a floor the workstation gives the counts and each floor missed, and nothing it could score.
    const listed = s.missed;
    if (!exactly(s, COVERAGE_KEYS) || !floors.length || !Array.isArray(listed) || listed.length !== floors.length
      || !floors.every((floor, i) => isObject(listed[i]) && exactly(listed[i], ["floor", "required", "short"])
        && listed[i].floor === floor.floor && listed[i].required === floor.required && listed[i].short === floor.short))
      return null;
  } else if (s.coverage_only !== false || floors.length || !exactly(s, [...SCORE_KEYS, "coverage_only"]) || !figures(s)) {
    return null;
  }
  return { input_sha256: v.input_sha256, excluded: { skipped, pending, void: voided }, scores: s as Assessment["scores"] };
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

async function send(file: File, signal: AbortSignal): Promise<unknown> {
  // Read when scored, and sent as read. A browser may refuse to read a file that changed or moved after it was
  // chosen. Then nothing is sent.
  let bytes: ArrayBuffer;
  try {
    bytes = await file.arrayBuffer();
  } catch {
    throw new Unreadable();
  }
  // Another file was chosen or the panel closed during the read, so nothing is sent.
  signal.throwIfAborted();
  let response: Response;
  try {
    // The file's own bytes, so the workstation refuses a repeated key or another JSON trick itself.
    response = await fetch(ROUTE, {
      method: "POST", body: bytes, cache: "no-store", credentials: "same-origin", redirect: "error", signal,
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

/** The page's own words for each failure. Text from the workstation is never shown. */
function failure(error: unknown) {
  if (error instanceof Refusal) {
    // Only Tailscale answers 401: it no longer knows this login, as after a restart.
    if (error.status === 401) return "This page's session has ended. Reload the page and log in again.";
    // A read-only Tailscale session refuses every POST before the route runs, even one that saves nothing.
    if (error.status === 403 && error.code === "remote_read_only")
      return "This Tailscale session is read-only, so it cannot score a file. Use a local session on this computer.";
    if (error.status === 403) return "This page's session has ended. Reload the page, then try again.";
    if (error.status === 413) return "This file is larger than 2 MiB, the most the workstation reads.";
    if (error.status === 400 && error.code === "invalid_history")
      return "The workstation could not score this file. Check every field, time, outcome and reading against forecast-history/v1.";
    if (error.status === 400 && error.code === "invalid_request")
      return "The workstation could not read this file as one JSON object in UTF-8 with no repeated keys.";
    return "The workstation could not score this file. Try again.";
  }
  if (error instanceof NoAnswer) return "The file could not be sent or the workstation did not answer. Try again.";
  if (error instanceof Unreadable)
    return "The browser can no longer read the chosen file. It may have changed or moved since you chose it. Choose it again.";
  return "The answer did not match this request, so nothing is shown. Try again.";
}

const number = new Intl.NumberFormat("en", { maximumSignificantDigits: 4 });
export function shown(x: Value, percent = false) {
  return x === null ? "Unknown" : number.format(Number(x) * (percent ? 100 : 1)).replace("-", "−") + (percent ? "%" : "");
}
export function signed(x: Value) {
  return x !== null && Number(x) > 0 ? "+" + shown(x) : shown(x);
}

function CoverageOnly({ s }: { s: Coverage }) {
  return <>
    <p className="market-caution">{s.n === 0 ? "No forecast in this file settled YES or NO, so nothing is scored."
      : "This file is below the coverage floors, so the workstation gives counts only and no score."}</p>
    <ul>{s.missed.map(m => <li key={m.floor}>
      {FLOORS[m.floor]}: needs {m.required.toLocaleString("en")}{m.floor === "paired_midpoints" && " (80% of those scored)"},
      {" "}{m.short.toLocaleString("en")} short</li>)}</ul>
    <p className="market-note">Figures need {SCORED_FORECASTS} scored forecasts, a market midpoint for 80% of them, and
      {" "}{EVENT_GROUPS} event groups with a midpoint.</p>
  </>;
}

function Figures({ s }: { s: Scores }) {
  const interval = s.interval ? `${signed(s.interval[0])} to ${signed(s.interval[1])}` : "Unknown";
  return <>
    <dl className="market-facts">
      <div><dt>Forecast Brier · all {plural(s.n, "forecast")}</dt><dd>{shown(s.brier)}</dd></div>
      <div><dt>Forecast Brier · {plural(s.paired, "forecast")} with a midpoint</dt><dd>{shown(s.paired_brier)}</dd></div>
      <div><dt>Midpoint Brier · the same {plural(s.paired, "forecast")}</dt><dd>{shown(s.midpoint_brier)}</dd></div>
      <div><dt>Midpoint minus forecast · {plural(s.paired, "pair")}</dt><dd>{signed(s.difference)}</dd></div>
      <div><dt>95% interval of that difference · {plural(s.clusters, "event group")} resampled 1,000 times</dt><dd>{interval}</dd></div>
    </dl>
    <p className="market-note">Brier is the mean squared probability error. Lower is better. Midpoint minus forecast is
      the midpoint's Brier less the forecast's, on the same pairs. No conclusion is drawn from it here: the file declares
      its own times, outcomes and readings, and nothing kept these forecasts from being fitted to them. These figures
      describe this file only. They are not an edge, a track record or market performance, and no fill, order, balance,
      profit or return enters them.</p>
    <div className="forecast-grids">
      <div className="market-table">
        <table className="market-quotes">
          <caption>Calibration · {plural(s.n, "forecast")} in ten YES ranges</caption>
          <thead><tr><th scope="col">YES range</th><th scope="col">Forecasts</th><th scope="col">Mean forecast</th>
            <th scope="col">Resolved YES</th></tr></thead>
          <tbody>{s.deciles.map((d, i) => <tr key={i}>
            <th scope="row">{10 * i}–{10 * i + 10}%</th><td>{d.n}</td><td>{shown(d.forecast, true)}</td>
            <td>{d.n > 0 && d.n < FEW ? "Too few to judge" : shown(d.observed, true)}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <div className="market-table">
        <table className="market-quotes">
          <caption>Brier by quoted spread · {plural(s.paired, "forecast")} with a midpoint</caption>
          <thead><tr><th scope="col">Spread</th><th scope="col">Forecasts</th><th scope="col">Forecast</th>
            <th scope="col">Midpoint</th></tr></thead>
          <tbody>{s.spreads.map((d, i) => <tr key={i}>
            <th scope="row">{["Up to 2¢", "Over 2¢ to 5¢", "Over 5¢"][i]}</th><td>{d.n}</td>
            <td>{shown(d.brier)}</td><td>{shown(d.midpoint_brier)}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </div>
    <p className="market-note">Each YES range includes its lower edge, and the last includes 100%. A range with fewer
      than {FEW} forecasts shows no YES share, because so few events cannot show calibration. Unknown means empty.</p>
  </>;
}

function Report({ result, heading }: { result: Result; heading: RefObject<HTMLHeadingElement | null> }) {
  const id = useId();
  const { scores: s, excluded } = result;
  const rows = s.n + excluded.skipped + excluded.pending + excluded.void;
  return <section className="forecast-report" aria-labelledby={id}>
    <h3 id={id} tabIndex={-1} ref={heading}>Unverified history · {s.coverage_only ? "coverage only" : "scores"}</h3>
    <dl className="market-facts">
      <div><dt>File</dt><dd>{result.name}</dd></div>
      <div><dt>Rows in the file</dt><dd>{rows.toLocaleString("en")}</dd></div>
      <div><dt>Scored · settled YES or NO</dt><dd>{s.n.toLocaleString("en")}</dd></div>
      <div><dt>With a market midpoint</dt><dd>{s.paired.toLocaleString("en")} · {plural(s.clusters, "event group")}</dd></div>
      <div><dt>Without a midpoint</dt><dd>{s.unmatched.toLocaleString("en")}</dd></div>
      <div><dt>Not scored</dt><dd>{excluded.skipped} skipped · {excluded.pending} pending · {excluded.void} void</dd></div>
      <div><dt>SHA-256 of the parsed document</dt><dd><code>{result.input_sha256}</code></dd></div>
    </dl>
    {s.coverage_only ? <CoverageOnly s={s} /> : <Figures s={s} />}
  </section>;
}

/** A problem to show. Each one gets its own id, so the same words a second time are a new alert. */
type Problem = { text: string; id: number };

function History() {
  const [file, setFile] = useState<File>();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Problem>();
  const [result, setResult] = useState<Result>();
  const body = useRef<HTMLDivElement>(null);
  const problemRef = useRef<HTMLParagraphElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const focusNext = useRef<RefObject<HTMLElement | null> | null>(null);
  const controller = useRef<AbortController | null>(null);
  const problems = useRef(0);
  const noteId = useId();
  const chosenId = useId();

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
  function refuse(text: string) {
    problems.current += 1;
    setProblem({ text, id: problems.current });
    focusNext.current = problemRef;
  }

  function choose(next: File | undefined) {
    // Another file makes any answer in flight or shown stale.
    controller.current?.abort();
    controller.current = null;
    setBusy(false);
    setResult(undefined);
    setProblem(undefined);
    setFile(undefined);
    if (!next) return;
    if (!next.size || next.size > LIMIT) {
      refuse("Choose a JSON file between 1 byte and 2 MiB.");
      return;
    }
    setFile(next);
  }

  async function score() {
    if (!file || controller.current) return;
    const ctl = new AbortController();
    controller.current = ctl;
    const name = file.name;
    setBusy(true);
    setProblem(undefined);
    setResult(undefined);
    try {
      const answer = readAssessment(await send(file, ctl.signal));
      if (ctl.signal.aborted) return;
      if (!answer) throw new Mismatch();
      setResult({ ...answer, name });
      focusNext.current = heading;
    } catch (error) {
      if (ctl.signal.aborted) return;
      // Only choosing the file again lets the browser read it again.
      if (error instanceof Unreadable) setFile(undefined);
      refuse(failure(error));
    } finally {
      if (controller.current === ctl) {
        controller.current = null;
        setBusy(false);
      }
    }
  }

  return <div className="market-forecast-content" ref={body}>
    <p>Score a file of forecasts made after the fact. The file declares every time, probability, event, outcome and
      market reading in it, and none of them can be checked here, so its scores may reflect hindsight.</p>
    <p className="market-caution">Research only. A scored file never joins your declared forecasts, the frozen split or
      its scores, and nothing is saved.</p>
    <div className="market-controls">
      <label className="market-field">Forecast history file
        <input type="file" accept=".json,application/json" aria-describedby={file ? `${chosenId} ${noteId}` : noteId}
          onChange={event => {
            const input = event.currentTarget;
            const next = input.files?.[0];
            // Cleared at once, so choosing the same file again, as after editing it, is a new choice. The panel keeps it.
            input.value = "";
            choose(next);
          }} /></label>
      <button type="button" disabled={!file} aria-disabled={busy || undefined} onClick={() => void score()}>Score file</button>
    </div>
    {file && <p className="market-note" id={chosenId}>Chosen file: {file.name}</p>}
    <p className="market-note" id={noteId}>Use a forecast-history/v1 JSON file of 1 to 2,000 rows and at most 2 MiB.
      Score file sends it to the workstation, which scores it in memory.</p>
    {busy && <p role="status">Scoring the file…</p>}
    {problem && <p key={problem.id} role="alert" tabIndex={-1} ref={problemRef}>{problem.text}</p>}
    {result && <Report result={result} heading={heading} />}
  </div>;
}

/** Opens on demand, as Forecast evaluation does. Nothing is sent until Score file, and closing drops every answer. */
export function HistoricalForecastPanel() {
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  return <section className="market-panel market-forecast forecast-history" aria-label="Unverified forecast history">
    <div className="market-heading">
      <h2><button type="button" aria-controls={bodyId} aria-expanded={open} onClick={() => setOpen(!open)}>
        Unverified forecast history</button></h2>
    </div>
    <div id={bodyId} className="market-forecast-body" hidden={!open}>{open && <History />}</div>
  </section>;
}

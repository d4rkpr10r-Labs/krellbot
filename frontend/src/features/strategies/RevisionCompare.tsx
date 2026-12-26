import { useCallback, useEffect, useId, useRef, useState, type JSX } from "react";
import { formatMarket, formatVenueName } from "../../components/format/marketName";
import { getCsrf } from "../../session";
import type { LibraryClient, OwnedDraftSummary, RunningRevision } from "./libraryClient";
import "./RevisionCompare.signal.css";

/**
 * Read-only comparison of two actual saved owned revisions. Both packs are
 * fetched through the same authenticated read client the library already
 * uses; nothing is rewritten, validated, or armed here, and no value is
 * invented — differences are computed from the stored bytes only.
 *
 * When the client can read what runs (`listRunning`), a second mode compares
 * the revision that opened this surface with the saved revision an armed run
 * of the same strategy uses (M31.2), and says when each change would take
 * effect on that run. On a paper run, once that diff is shown and this
 * revision is validated to run, it offers to apply this revision to the run
 * in one confirmed step (M31.6): a stop and a start of the same venue and pair
 * after which anything the run holds, and any stop resting for it, is still
 * its own. While the paper wallet holds a position the run bought that its
 * journal doesn't show, or while the check that made the run's last buy isn't
 * in the journal and no later check of the run is, the apply is refused. The apply
 * names the running revision whose diff was shown, and replaces only that one.
 * A change of markets or timeframe is not applied: the person is told to stop
 * the run and start it again. A live run gets no action.
 */

export type RevisionCompareChange = {
  /** Dotted path with [index] segments, rooted at the pack. */
  path: string;
  kind: "added" | "removed" | "changed";
  /** Value in the earlier revision; null when the path was added. */
  previous: string | null;
  /** Value in the later revision; null when the path was removed. */
  next: string | null;
};

/** A saved revision to apply to the paper run on `venue` and `pair`. */
export type ApplyRevisionRequest = {
  venue: string;
  pair: string;
  revisionId: string;
  /**
   * The running revision whose changes were shown: the only one the apply
   * replaces. A run switched to another revision since then is refused.
   */
  runningRevisionId: string;
};

/**
 * What an apply answered: applied; refused with a typed code, which changed
 * nothing; or an outcome Krellbot couldn't confirm (no answer, a failed write,
 * an answer the screen can't read).
 */
export type ApplyRevisionAnswer =
  | { outcome: "applied" }
  | { outcome: "refused"; code: string; detail: string }
  | { outcome: "unknown"; detail: string };

export type ApplyToPaperRun = (request: ApplyRevisionRequest) => Promise<ApplyRevisionAnswer>;

export type RevisionCompareProps = {
  client: LibraryClient;
  /** The already-listed revisions this surface can choose between. */
  rows: ReadonlyArray<OwnedDraftSummary>;
  /** The row whose Compare control opened this surface. */
  row: OwnedDraftSummary;
  onClose?: () => void;
  /**
   * Switches a paper run to `row`'s revision. Defaults to
   * `applyRevisionOverHttp` (`POST /api/v1/paper/apply-revision`).
   */
  applyToPaperRun?: ApplyToPaperRun;
};

const APPLY_ROUTE = "/api/v1/paper/apply-revision";
const CODE_REVISION_APPLIED = "revision_applied";
/** The state-change gate's 403 with no code (no session, no CSRF token, not a loopback origin). */
const CODE_GATE_REFUSED = "http_403";

/** An apply's answer, from the route's status and body. Only a typed refusal counts as "changed nothing". */
export function readApplyAnswer(status: number, body: unknown): ApplyRevisionAnswer {
  const code = isRecord(body) && typeof body.code === "string" ? body.code : "";
  if (isRecord(body)) {
    if (status === 200 && body.ok === true && code === CODE_REVISION_APPLIED) {
      return { outcome: "applied" };
    }
    // The paper command's refusals, once it has read the run.
    if (status === 200 && body.ok === false && body.effect === "refused" && code !== "") {
      return { outcome: "refused", code, detail: code };
    }
    // The route's refusals of the request, before any run is read.
    if ((status === 400 || status === 403 || status === 404) && body.ok === false && code !== "") {
      return { outcome: "refused", code, detail: code };
    }
    // The state-change gate, before the route runs: a read-only remote session, or no session.
    if (status === 403 && code === "remote_read_only") {
      return { outcome: "refused", code, detail: code };
    }
    if (status === 403 && code === "") {
      const why = typeof body.detail === "string" ? body.detail : "";
      return { outcome: "refused", code: CODE_GATE_REFUSED, detail: why === "" ? "403" : `403 ${why}` };
    }
  }
  return { outcome: "unknown", detail: `apply answered ${status}${code === "" ? "" : ` ${code}`}` };
}

/** `POST /api/v1/paper/apply-revision`, behind the state-change gate's session cookie and CSRF header. */
export async function applyRevisionOverHttp(request: ApplyRevisionRequest): Promise<ApplyRevisionAnswer> {
  let response: Response;
  try {
    response = await fetch(APPLY_ROUTE, {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        "X-Krellbot-CSRF": getCsrf(),
      },
      body: JSON.stringify({
        venue: request.venue,
        pair: request.pair,
        revision_id: request.revisionId,
        running_revision_id: request.runningRevisionId,
      }),
    });
  } catch (err: unknown) {
    return { outcome: "unknown", detail: reasonText(err) };
  }
  let body: unknown = null;
  try {
    body = (await response.json()) as unknown;
  } catch {
    body = null;
  }
  return readApplyAnswer(response.status, body);
}

type ComparePhase = "idle" | "loading" | "done" | "error";

/** Two saved revisions, or the opening revision against what an armed run uses. */
type CompareMode = "saved" | "running";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

type JsonValueKind =
  | "string"
  | "number"
  | "boolean"
  | "null"
  | "object"
  | "array"
  | "other";

function jsonValueKind(value: unknown): JsonValueKind {
  if (value === null) {
    return "null";
  }
  if (Array.isArray(value)) {
    return "array";
  }
  if (isRecord(value)) {
    return "object";
  }
  const type = typeof value;
  if (type === "string" || type === "number" || type === "boolean") {
    return type;
  }
  return "other";
}

function formatValue(value: unknown): string {
  if (typeof value === "string") {
    return value;
  }
  try {
    const text = JSON.stringify(value);
    if (typeof text === "string") {
      return text;
    }
  } catch {
    // Circular or otherwise unserializable; fall through to String().
  }
  return String(value);
}

function formatTypeChangedValue(value: unknown): string {
  if (typeof value === "string") {
    // On a type-changed row a JSON string is shown JSON-quoted (with
    // escaping) so a stored number 14 and a stored string "14" stay
    // distinguishable in both directions.
    const text = JSON.stringify(value);
    return typeof text === "string" ? text : `"${value}"`;
  }
  return formatValue(value);
}

function childPath(path: string, key: string): string {
  return path === "" ? key : `${path}.${key}`;
}

function elementPath(path: string, index: number): string {
  return `${path}[${index}]`;
}

function diffValue(
  previous: unknown,
  next: unknown,
  path: string,
  out: RevisionCompareChange[],
): void {
  if (previous === next) {
    return;
  }
  if (isRecord(previous) && isRecord(next)) {
    const keys = Array.from(
      new Set([...Object.keys(previous), ...Object.keys(next)]),
    ).sort();
    for (const key of keys) {
      const inPrevious = Object.prototype.hasOwnProperty.call(previous, key);
      const inNext = Object.prototype.hasOwnProperty.call(next, key);
      const child = childPath(path, key);
      if (inPrevious && inNext) {
        diffValue(previous[key], next[key], child, out);
      } else if (inNext) {
        out.push({
          path: child,
          kind: "added",
          previous: null,
          next: formatValue(next[key]),
        });
      } else {
        out.push({
          path: child,
          kind: "removed",
          previous: formatValue(previous[key]),
          next: null,
        });
      }
    }
    return;
  }
  if (Array.isArray(previous) && Array.isArray(next)) {
    const shared = Math.min(previous.length, next.length);
    for (let index = 0; index < shared; index += 1) {
      diffValue(previous[index], next[index], elementPath(path, index), out);
    }
    for (let index = shared; index < next.length; index += 1) {
      out.push({
        path: elementPath(path, index),
        kind: "added",
        previous: null,
        next: formatValue(next[index]),
      });
    }
    for (let index = shared; index < previous.length; index += 1) {
      out.push({
        path: elementPath(path, index),
        kind: "removed",
        previous: formatValue(previous[index]),
        next: null,
      });
    }
    return;
  }
  // Compare the parsed JSON values, never their formatted display text:
  // formatValue unquotes strings, so a stored number 14 and a stored
  // string "14" would otherwise collide. Identical values returned above
  // and same-type containers handled above, so a differing kind at this
  // point is always a real type change and must produce a row.
  if (jsonValueKind(previous) === jsonValueKind(next)) {
    const previousText = formatValue(previous);
    const nextText = formatValue(next);
    if (previousText !== nextText) {
      out.push({
        path,
        kind: "changed",
        previous: previousText,
        next: nextText,
      });
    }
    return;
  }
  out.push({
    path,
    kind: "changed",
    previous: formatTypeChangedValue(previous),
    next: formatTypeChangedValue(next),
  });
}

/**
 * The path-level differences between two parsed packs, in sorted path
 * order. Also used by the paper start form to compare the revision it is
 * about to arm with the one already running (M31.1).
 */
export function diffRevisionPacks(
  previous: unknown,
  next: unknown,
): RevisionCompareChange[] {
  const out: RevisionCompareChange[] = [];
  diffValue(previous, next, "", out);
  return out;
}

/*
 * When a change reaches a run, as the engine applies it today on paper and
 * live. Each sentence is pinned against the real arm path and tick in
 * `tests/test_when_a_revision_change_reaches_a_run.py`. A saved revision's
 * file never changes and the tick reads only the file the record armed, so no
 * change reaches a run before a re-arm (a disarm, then an arm) with this
 * revision:
 *
 * - Rules (`indicators`, `entry`, `exit`): the tick decides only the latest
 *   closed bar not yet decided for the strategy (`_already_journaled`, by pack
 *   id), so new rules first decide the next closed bar it checks after the
 *   re-arm, never a bar the running revision decided.
 * - `risk.stop`: the run moves a resting stop only when a bar's entry rule
 *   holds while the position is held, and only to the price that rule's stop
 *   gives. The run compares that price with the first stop listed on the pair,
 *   and the venue applies it. On paper the venue only ever raises a stop, so
 *   the paper sentence says no stop is lowered. Live, Kraken's
 *   `raise_linked_stop` only raises the run's own stop, but Coinbase's
 *   `raise_stop` sets every stop on the pair to that price, which can lower
 *   the run's stop. So the live sentence claims no direction. With no stop
 *   resting, the re-armed rule prices the one put back, so nothing is said
 *   about direction then either.
 * - `risk.max_account_pct`: copied to the record's cap at arm and read only to
 *   size an entry; the engine never adds to or trims an open position, which
 *   the re-armed run keeps as its own (same pack id, venue, pair and mode).
 * - `markets`, `timeframe`: a venue and pair keep one armed record until it is
 *   disarmed, with the pair it armed and the timeframe of the file it armed. A
 *   revision with another pair arms as a run of its own.
 * - `label`, `author`, `origin`, `parameters`: no venue call or decision reads
 *   them. `version` is not among them: it names the run's orders (their client
 *   ids, and the resting stops the run counts as its own).
 * - Anything else (a whole risk block, `version`, `schema_version`, the pack
 *   id, `mode`, a field the schema doesn't know) claims no more than the
 *   re-arm.
 */
const TAKES_EFFECT = {
  rules: "From the next closed bar Krellbot checks after you re-arm with this revision.",
  stopOnPaper:
    "After you re-arm with this revision. The run never lowers a resting stop: it raises one only on a bar where " +
    "this revision's entry rule holds, and only to this revision's stop when that is higher.",
  stop:
    "After you re-arm with this revision. The run moves a resting stop only on a bar where this revision's entry " +
    "rule holds, and only to this revision's stop.",
  size: "On the next entry after you re-arm with this revision. An open position keeps its size.",
  market: "Only on a run armed with this revision. This run keeps its market and timeframe until it is disarmed.",
  notTraded: "Not used to decide trades.",
  rearm: "When you re-arm with this revision.",
} as const;

const RULE_KEYS = new Set(["indicators", "entry", "exit"]);
const MARKET_KEYS = new Set(["markets", "timeframe"]);
const NOT_TRADED_KEYS = new Set(["label", "author", "origin", "parameters"]);

/** The first two keys of a dotted path with [index] segments: "risk.stop.pct" → ["risk", "stop"]. */
const PATH_HEAD = /^([^.[]*)(?:\.([^.[]*))?/;

/**
 * When a change at `path` (a `diffRevisionPacks` path) takes effect on a run
 * in `mode`. Only a paper run is told that no resting stop is lowered.
 */
export function changeTakesEffect(path: string, mode?: string): string {
  const match = PATH_HEAD.exec(path);
  const top = match?.[1] ?? "";
  const second = match?.[2];
  if (RULE_KEYS.has(top)) {
    return TAKES_EFFECT.rules;
  }
  if (MARKET_KEYS.has(top)) {
    return TAKES_EFFECT.market;
  }
  if (NOT_TRADED_KEYS.has(top)) {
    return TAKES_EFFECT.notTraded;
  }
  if (top === "risk" && second === "stop") {
    return mode === "paper" ? TAKES_EFFECT.stopOnPaper : TAKES_EFFECT.stop;
  }
  if (top === "risk" && second === "max_account_pct") {
    return TAKES_EFFECT.size;
  }
  return TAKES_EFFECT.rearm;
}

function parseRevisionBytes(bytes: string, revisionId: string): unknown {
  try {
    return JSON.parse(bytes) as unknown;
  } catch (err: unknown) {
    throw new Error(
      `revision ${revisionId} is not readable JSON: ${
        err instanceof Error ? err.message : String(err)
      }`,
    );
  }
}

function optionLabel(row: OwnedDraftSummary): string {
  const name = row.label || row.strategy_id || row.id || "(untitled)";
  return `${row.revision_id} — ${name} (${row.created_at || "unknown date"})`;
}

const KIND_TEXT: Record<RevisionCompareChange["kind"], string> = {
  added: "added",
  removed: "removed",
  changed: "changed",
};

const SUMMARY_KINDS = ["added", "removed", "changed"] as const;

export function RevisionCompare({
  client,
  rows,
  row,
  onClose,
  applyToPaperRun = applyRevisionOverHttp,
}: RevisionCompareProps): JSX.Element {
  const parentInRows =
    row.parent_revision_id !== null &&
    rows.some((candidate) => candidate.revision_id === row.parent_revision_id);
  const [leftId, setLeftId] = useState<string>(
    parentInRows ? (row.parent_revision_id as string) : row.revision_id,
  );
  const [rightId, setRightId] = useState<string>(
    parentInRows ? row.revision_id : "",
  );
  const [phase, setPhase] = useState<ComparePhase>("idle");
  const [error, setError] = useState<string | null>(null);
  const [changes, setChanges] = useState<ReadonlyArray<RevisionCompareChange>>([]);
  const [compared, setCompared] = useState<{ left: string; right: string } | null>(
    null,
  );
  const [mode, setMode] = useState<CompareMode>("saved");
  const canReadRunning = typeof client.listRunning === "function";
  const requestSeq = useRef(0);

  const invalidateComparison = useCallback((): void => {
    requestSeq.current += 1;
    setPhase("idle");
    setError(null);
    setChanges([]);
    setCompared(null);
  }, []);

  useEffect(() => {
    invalidateComparison();
    return () => {
      requestSeq.current += 1;
    };
  }, [client, invalidateComparison]);

  const readyToCompare = leftId !== "" && rightId !== "" && leftId !== rightId;

  const runCompare = (): void => {
    if (!readyToCompare) {
      return;
    }
    const left = leftId;
    const right = rightId;
    const seq = requestSeq.current + 1;
    requestSeq.current = seq;
    setPhase("loading");
    setError(null);
    setChanges([]);
    setCompared({ left, right });
    Promise.all([client.getJson(left), client.getJson(right)])
      .then(([earlier, later]) => {
        // Ignore superseded responses: only the newest selection counts.
        if (seq !== requestSeq.current) {
          return;
        }
        const previous = parseRevisionBytes(earlier.bytes, left);
        const next = parseRevisionBytes(later.bytes, right);
        setChanges(diffRevisionPacks(previous, next));
        setPhase("done");
      })
      .catch((err: unknown) => {
        if (seq !== requestSeq.current) {
          return;
        }
        setError(err instanceof Error ? err.message : String(err));
        setPhase("error");
      });
  };

  const title = mode === "running" ? "Compare with what runs now" : "Compare saved revisions";

  return (
    <section
      className="kbot-shell__revision-root"
      role="region"
      aria-label={title}
      data-testid="revision-compare"
    >
      <header className="kbot-revision-compare__head">
        <h3 className="kbot-revision-compare__title">
          {title}
        </h3>
        {onClose ? (
          <button
            type="button"
            className="kbot-revision-compare__close"
            data-testid="revision-compare-close"
            onClick={onClose}
          >
            Close
          </button>
        ) : null}
      </header>
      {canReadRunning ? (
        <div
          className="kbot-revision-compare__picks"
          role="group"
          aria-label="What to compare"
        >
          <button
            type="button"
            className="kbot-revision-compare__run"
            data-testid="revision-compare-mode-saved"
            aria-pressed={mode === "saved"}
            onClick={() => {
              setMode("saved");
            }}
          >
            Two saved revisions
          </button>
          <button
            type="button"
            className="kbot-revision-compare__run"
            data-testid="revision-compare-mode-running"
            aria-pressed={mode === "running"}
            onClick={() => {
              setMode("running");
            }}
          >
            This revision and what runs
          </button>
        </div>
      ) : null}
      {mode === "running" ? (
        <RunningCompare client={client} row={row} apply={applyToPaperRun} />
      ) : (
      <>
      <p className="kbot-revision-compare__note" data-testid="revision-compare-note">
        Compare the saved rules field by field. To compare how the revisions
        traded, backtest both using the same candles, dates and costs.
      </p>
      <div className="kbot-revision-compare__picks">
        <label htmlFor="revision-compare-left">Earlier revision</label>
        <select
          id="revision-compare-left"
          data-testid="revision-compare-left"
          value={leftId}
          onChange={(event) => {
            invalidateComparison();
            setLeftId(event.target.value);
          }}
        >
          <option value="">(choose a revision)</option>
          {rows.map((candidate) => (
            <option
              key={candidate.revision_id}
              value={candidate.revision_id}
            >
              {optionLabel(candidate)}
            </option>
          ))}
        </select>
        <label htmlFor="revision-compare-right">Later revision</label>
        <select
          id="revision-compare-right"
          data-testid="revision-compare-right"
          value={rightId}
          onChange={(event) => {
            invalidateComparison();
            setRightId(event.target.value);
          }}
        >
          <option value="">(choose a revision)</option>
          {rows.map((candidate) => (
            <option
              key={candidate.revision_id}
              value={candidate.revision_id}
            >
              {optionLabel(candidate)}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="kbot-revision-compare__run"
          data-testid="revision-compare-run"
          onClick={runCompare}
          disabled={!readyToCompare}
        >
          Compare revisions
        </button>
      </div>
      {leftId !== "" && rightId !== "" && leftId === rightId ? (
        <p className="kbot-revision-compare__hint" data-testid="revision-compare-hint">
          Pick two different revisions to compare.
        </p>
      ) : null}
      {phase === "loading" ? (
        <p
          className="kbot-revision-compare__loading"
          role="status"
          data-testid="revision-compare-loading"
        >
          Comparing revisions…
        </p>
      ) : null}
      {phase === "error" && error !== null ? (
        <p
          className="kbot-revision-compare__error"
          role="alert"
          data-testid="revision-compare-error"
        >
          Comparison failed: {error}
        </p>
      ) : null}
      {phase === "done" && compared !== null ? (
        changes.length === 0 ? (
          <p
            className="kbot-shell__revision-empty"
            data-testid="revision-compare-identical"
          >
            No differences between {compared.left} and {compared.right}: the
            compared rule values are identical.
          </p>
        ) : (
          <>
            <header
              className="kbot-shell__revision-summary"
              data-testid="revision-compare-summary"
            >
              {changes.length} difference{changes.length === 1 ? "" : "s"} between{" "}
              {compared.left} and {compared.right}:
              {SUMMARY_KINDS.map((kind) => {
                const count = changes.filter(
                  (change) => change.kind === kind,
                ).length;
                return (
                  <span
                    key={kind}
                    className={`kbot-shell__revision-summary--${kind}`}
                    data-testid={`revision-summary-${kind}`}
                  >
                    {count} {KIND_TEXT[kind]}
                  </span>
                );
              })}
            </header>
            <div
              className="kbot-revision-compare__scroll"
              data-testid="revision-compare-scroll"
            >
            <table className="kbot-revision-compare__table">
              <thead>
                <tr>
                  <th scope="col">Path</th>
                  <th scope="col">Change</th>
                  <th scope="col">Earlier value ({compared.left})</th>
                  <th scope="col">Later value ({compared.right})</th>
                </tr>
              </thead>
              <tbody data-testid="revision-compare-changes">
                {changes.map((change) => (
                  <tr
                    key={`${change.kind}:${change.path}`}
                    className={`kbot-shell__revision-row kbot-shell__revision-row--${change.kind}`}
                    data-testid="revision-compare-change"
                    data-kind={change.kind}
                  >
                    <td className="kbot-shell__revision-row__path">
                      <code>{change.path}</code>
                    </td>
                    <td>
                      <span
                        className={`kbot-shell__revision-row__kind kbot-shell__revision-row__kind--${change.kind}`}
                      >
                        {KIND_TEXT[change.kind]}
                      </span>
                    </td>
                    <td className="kbot-shell__revision-row__previous">
                      <code>{change.previous ?? "— (not present)"}</code>
                    </td>
                    <td className="kbot-shell__revision-row__next">
                      <code>{change.next ?? "— (not present)"}</code>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
            <span
              className="kbot-shell__revision-caption"
              data-testid="revision-compare-caption"
            >
              Read-only comparison of revisions {compared.left} and{" "}
              {compared.right} · {changes.length} difference
              {changes.length === 1 ? "" : "s"}
            </span>
          </>
        )
      ) : null}
      </>
      )}
    </section>
  );
}

/** "Kraken · SUI/USD", the market's one name. */
function runMarket(run: RunningRevision): string {
  return formatMarket({ venue: run.venue, pair: run.pair });
}

function runKey(run: RunningRevision): string {
  return `${run.venue}\u0000${run.pair}`;
}

function runOptionLabel(run: RunningRevision): string {
  if (run.mode === "live") {
    return `${runMarket(run)}, live`;
  }
  return run.mode === "paper" ? `${runMarket(run)}, on paper` : runMarket(run);
}

/** What a run is, and that nothing here changes it, or only an apply the person confirms. */
function runModeLine(run: RunningRevision, canApply: boolean): string {
  if (run.mode === "live") {
    return `Running live on ${runMarket(run)}. Nothing here changes the live run.`;
  }
  if (run.mode === "paper") {
    return canApply
      ? `Running on paper on ${runMarket(run)}. Nothing changes that run until you apply this revision and confirm.`
      : `Running on paper on ${runMarket(run)}. Nothing here changes that run.`;
  }
  return `Running on ${runMarket(run)}. Nothing here changes that run.`;
}

/** True when a change at `path` is to the markets or timeframe: a run keeps those until it is stopped. */
function changesMarket(path: string): boolean {
  return MARKET_KEYS.has(PATH_HEAD.exec(path)?.[1] ?? "");
}

/**
 * What a refused apply says, by its code: that nothing was changed, and what
 * to do. The code itself stays under Details.
 */
function applyRefusalText(code: string, run: RunningRevision): string {
  const where = runMarket(run);
  const venue = formatVenueName(run.venue);
  switch (code) {
    case "running_revision_changed":
      return (
        `The revision the run on ${where} uses changed since this comparison was shown, so nothing was changed. ` +
        "Check the changes shown now, then apply this revision again."
      );
    case "unresolved_order":
      return (
        `An order whose outcome isn't known yet holds new buys on ${venue}, so nothing was changed. Resolve it in ` +
        "Operations, under Unresolved orders, then apply this revision again."
      );
    case "position_not_journaled":
      return (
        `The paper wallet on ${venue} holds a position the run on ${where} bought that its journal doesn't show, ` +
        "so nothing was changed: with this revision, the run could buy again while that position is held. Try " +
        "again once it's gone, for example after its stop fills."
      );
    case "entry_not_journaled":
      return (
        `The check that made the last buy of the run on ${where} isn't in the journal, so nothing was changed: ` +
        "with this revision, the run's next check could buy again on that bar. Try again after the run's next " +
        "check."
      );
    case "paper_wallet_unreadable":
      return (
        `Krellbot couldn't read the paper wallet on ${venue} to check what the run holds, so nothing was ` +
        "changed. Try again once that wallet can be read."
      );
    case "journal_unreadable":
      return (
        `Krellbot couldn't read the journal to check the run on ${where}, so nothing was changed. Try again once ` +
        "the journal can be read."
      );
    case "obligations_unavailable":
      return (
        `Krellbot couldn't check ${venue} for unresolved orders, so nothing was changed. Check Unresolved orders ` +
        "in Operations, then try again."
      );
    case "markets_changed":
      return (
        `This revision changes the markets the run trades, so nothing was changed. To use it on ${where}, stop ` +
        "the run and start it again with this revision."
      );
    case "timeframe_changed":
      return (
        `This revision changes the timeframe, so nothing was changed. To use it on ${where}, stop the run and ` +
        "start it again with this revision."
      );
    case "running_pack_unreadable":
      return (
        `Krellbot couldn't read or verify the revision the run on ${where} uses, so nothing was changed. To use ` +
        "this revision there, stop the run and start it again with this revision."
      );
    case "invalid_balance":
      return (
        `The run on ${where} has no paper balance on record, so nothing was changed. To use this revision there, ` +
        "stop the run and start it again with this revision."
      );
    case "tick_running":
      return `A check is running on ${venue} right now, so nothing was changed. Try again in a moment.`;
    case "config_busy":
      return "Another change to your runs was being saved, so nothing was changed. Try again in a moment.";
    case "kill_switch_engaged":
      return "The kill switch is on, so nothing was changed. Release the kill switch first.";
    case "user_policy_denied":
      return (
        "Your Agents & limits settings don't allow paper arming, so nothing was changed. Turn on Allow paper " +
        "arming in Settings → Agents & limits first."
      );
    case "over_reserved":
      return (
        "With this revision's risk cap, your paper runs together would set aside more paper cash than there is, " +
        "so nothing was changed. Save a revision with a lower risk cap, or stop another paper run first."
      );
    case "minimum_not_met":
      return (
        "With this revision's risk cap, each entry from the run's paper balance would be too small to place, so " +
        "nothing was changed. Save a revision with a higher risk cap to use it there."
      );
    case "not_armed":
      return `Nothing runs on ${where} now, so nothing was changed. To use this revision there, start a paper run with it.`;
    case "stored_mode_not_paper":
      return `The run on ${where} isn't on paper, so nothing was changed. Only a paper run can switch revisions here.`;
    case "revision_already_running":
      return `This revision already runs on ${where}, so nothing was changed.`;
    case "different_strategy":
      return `The run on ${where} uses another strategy now, so nothing was changed.`;
    case "invalid_pack":
    case "legacy_pack_not_runnable":
    case "pack_has_no_market":
    case "draft_not_runnable":
      return "Krellbot can't run this revision as it is saved, so nothing was changed. Open it in the editor and validate it again.";
    case "draft_not_found":
      return "This revision is no longer saved, so nothing was changed.";
    case "revision_too_large_for_paper":
      return (
        "This revision's file is larger than 1 MiB, the most a paper run reads on each check, so nothing was " +
        "changed. To use it on paper, save a smaller version of the strategy as a new revision and apply that."
      );
    case "remote_read_only":
      return (
        "This Tailscale session can view but can't change anything, so nothing was changed. Apply this revision " +
        "from a local session."
      );
    case CODE_GATE_REFUSED:
      return "This page's session has ended, so nothing was changed. Reload the page, then apply this revision again.";
    default:
      return `Krellbot refused to apply this revision to the run on ${where}, so nothing was changed.`;
  }
}

/** One run's apply of this revision: asked to confirm, sent, or answered. */
type ApplyState =
  | { phase: "confirm" }
  | { phase: "pending" }
  | { phase: "applied" }
  | { phase: "refused"; code: string; detail: string }
  | { phase: "unknown"; detail: string };

function applyStateFor(answer: ApplyRevisionAnswer): ApplyState {
  if (answer.outcome === "applied") {
    return { phase: "applied" };
  }
  if (answer.outcome === "refused") {
    return { phase: "refused", code: answer.code, detail: answer.detail };
  }
  return { phase: "unknown", detail: answer.detail };
}

type RunningListState =
  | { phase: "loading" }
  | { phase: "error"; detail: string }
  | { phase: "ready"; runs: ReadonlyArray<RunningRevision> };

/** The diff for one running revision; `runningId` keeps a slower, earlier read from showing. */
type RunningDiffState =
  | { phase: "idle" }
  | { phase: "loading"; runningId: string }
  | { phase: "error"; runningId: string; detail: string }
  | {
      phase: "done";
      runningId: string;
      changes: ReadonlyArray<RevisionCompareChange>;
      /** The revision to apply buys on a schedule (`buysOnSchedule`). */
      scheduled: boolean;
    };

/**
 * True when `pack` is a spot plan that buys on a schedule (`execution.budget_schedule`).
 *
 * The schedule's budget belongs to the arm, so an apply starts a new one, and
 * a run that holds a position then buys nothing until it sells that position
 * (`execution.recurring.inherits_position`).
 */
function buysOnSchedule(pack: unknown): boolean {
  if (typeof pack !== "object" || pack === null) {
    return false;
  }
  const execution = (pack as Record<string, unknown>).execution;
  if (typeof execution !== "object" || execution === null) {
    return false;
  }
  const schedule = (execution as Record<string, unknown>).budget_schedule;
  return typeof schedule === "object" && schedule !== null;
}

function reasonText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/** Raw text from a failed read, only ever under a closed Details. */
function ReadFailureDetails({ detail, testId }: { detail: string; testId: string }): JSX.Element | null {
  if (detail === "") {
    return null;
  }
  return (
    <details data-testid={testId}>
      <summary>Details</summary>
      <code>{detail}</code>
    </details>
  );
}

/**
 * The revision that opened the surface (`row`) against the saved revision an
 * armed run of the same strategy uses. Reads the armed runs through
 * `listRunning`, then both revisions' stored bytes through `getJson`. On a
 * paper run, once the diff is shown, it offers to apply `row` to that run
 * (`apply`); nothing is sent until the person confirms.
 */
function RunningCompare({
  client,
  row,
  apply,
}: {
  client: LibraryClient;
  row: OwnedDraftSummary;
  apply: ApplyToPaperRun;
}): JSX.Element {
  const packId = row.id || row.strategy_id;
  const [list, setList] = useState<RunningListState>({ phase: "loading" });
  const [pickedKey, setPickedKey] = useState<string | null>(null);
  const [diff, setDiff] = useState<RunningDiffState>({ phase: "idle" });
  // Each run's apply of this revision, by run and revision, so an answer only ever shows on its own run.
  const [applies, setApplies] = useState<Readonly<Record<string, ApplyState>>>({});
  const listSeq = useRef(0);
  const diffSeq = useRef(0);
  const mounted = useRef(true);
  // Applies sent and not yet answered, by run: one at a time per run, whatever the clicks.
  const inFlight = useRef(new Set<string>());
  const openerRef = useRef<HTMLButtonElement>(null);
  const focusOpener = useRef(false);
  const pickId = useId();

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // A cancelled confirm hands focus back to the control that opened it.
  useEffect(() => {
    if (focusOpener.current) {
      focusOpener.current = false;
      openerRef.current?.focus();
    }
  });

  useEffect(() => {
    const seq = listSeq.current + 1;
    listSeq.current = seq;
    setList({ phase: "loading" });
    setPickedKey(null);
    const read = client.listRunning;
    if (typeof read !== "function") {
      setList({ phase: "ready", runs: [] });
      return undefined;
    }
    read
      .call(client, packId)
      .then((runs) => {
        if (seq === listSeq.current) {
          setList({ phase: "ready", runs });
        }
      })
      .catch((err: unknown) => {
        if (seq === listSeq.current) {
          setList({ phase: "error", detail: reasonText(err) });
        }
      });
    return () => {
      listSeq.current += 1;
    };
  }, [client, packId]);

  const runs = list.phase === "ready" ? list.runs : [];
  const picked = runs.find((run) => runKey(run) === pickedKey) ?? runs[0] ?? null;
  const runningId = picked?.revision_id ?? null;
  const comparable = runningId !== null && runningId !== row.revision_id;
  // Only the diff read for the revision picked now is shown.
  const shown: RunningDiffState =
    comparable && diff.phase !== "idle" && diff.runningId === runningId ? diff : { phase: "idle" };

  useEffect(() => {
    const seq = diffSeq.current + 1;
    diffSeq.current = seq;
    if (!comparable || runningId === null) {
      setDiff({ phase: "idle" });
      return undefined;
    }
    setDiff({ phase: "loading", runningId });
    const draftId = row.revision_id;
    Promise.all([client.getJson(runningId), client.getJson(draftId)])
      .then(([running, draft]) => {
        if (seq !== diffSeq.current) {
          return;
        }
        const next = parseRevisionBytes(draft.bytes, draftId);
        const changes = diffRevisionPacks(parseRevisionBytes(running.bytes, runningId), next);
        setDiff({ phase: "done", runningId, changes, scheduled: buysOnSchedule(next) });
      })
      .catch((err: unknown) => {
        if (seq === diffSeq.current) {
          setDiff({ phase: "error", runningId, detail: reasonText(err) });
        }
      });
    return () => {
      diffSeq.current += 1;
    };
  }, [client, comparable, runningId, row.revision_id]);

  // After an apply answers, read what runs again, keeping the pick and what is shown until that read answers.
  const rereadRuns = useCallback((): void => {
    const read = client.listRunning;
    if (typeof read !== "function") {
      return;
    }
    const seq = listSeq.current + 1;
    listSeq.current = seq;
    read
      .call(client, packId)
      .then((runs) => {
        if (seq === listSeq.current) {
          setList({ phase: "ready", runs });
        }
      })
      .catch(() => {
        // Keep the runs shown: the apply's own answer already says what happened.
      });
  }, [client, packId]);

  const setApplyFor = useCallback((key: string, state: ApplyState | null): void => {
    setApplies((current) => {
      const next = { ...current };
      if (state === null) {
        delete next[key];
      } else {
        next[key] = state;
      }
      return next;
    });
  }, []);

  // Apply only to a paper run, with this revision validated to run, once its diff is shown and the
  // diff changes something. A change of markets or timeframe needs a stop and a start instead.
  const applyKey = picked !== null ? `${runKey(picked)}\u0000${row.revision_id}` : null;
  const applyState = applyKey !== null ? applies[applyKey] ?? null : null;
  const applyConsidered =
    picked !== null &&
    picked.mode === "paper" &&
    comparable &&
    row.runnable === true &&
    shown.phase === "done" &&
    shown.changes.length > 0;
  const mustRestart = applyConsidered && shown.changes.some((change) => changesMarket(change.path));
  const canApply = applyConsidered && !mustRestart;
  const offerApply =
    canApply && (applyState === null || applyState.phase === "refused" || applyState.phase === "unknown");

  const confirmApply = (): void => {
    // The running revision whose diff is on screen: the apply replaces that one or nothing.
    const comparedWith = shown.phase === "done" ? shown.runningId : null;
    if (picked === null || applyKey === null || comparedWith === null) {
      return;
    }
    const key = applyKey;
    if (inFlight.current.has(key)) {
      return;
    }
    inFlight.current.add(key);
    const request: ApplyRevisionRequest = {
      venue: picked.venue,
      pair: picked.pair,
      revisionId: row.revision_id,
      runningRevisionId: comparedWith,
    };
    setApplyFor(key, { phase: "pending" });
    let answer: Promise<ApplyRevisionAnswer>;
    try {
      answer = apply(request);
    } catch (err: unknown) {
      answer = Promise.reject(err);
    }
    answer
      .catch((err: unknown): ApplyRevisionAnswer => ({ outcome: "unknown", detail: reasonText(err) }))
      .then((result) => {
        inFlight.current.delete(key);
        if (!mounted.current) {
          return;
        }
        setApplyFor(key, applyStateFor(result));
        rereadRuns();
      });
  };

  return (
    <div data-testid="revision-compare-running">
      <p className="kbot-revision-compare__note" data-testid="revision-compare-running-note">
        Compare this revision with the one a run uses now, field by field, and see when each
        change would take effect.{" "}
        {canApply
          ? "Nothing changes a paper run until you apply this revision to it and confirm."
          : "Nothing here arms, disarms or changes a run."}
      </p>
      {list.phase === "loading" ? (
        <p
          className="kbot-revision-compare__loading"
          role="status"
          data-testid="revision-compare-running-loading"
        >
          Reading what runs now…
        </p>
      ) : null}
      {list.phase === "error" ? (
        <>
          <p
            className="kbot-revision-compare__error"
            role="alert"
            data-testid="revision-compare-running-error"
          >
            Krellbot couldn&apos;t read what runs now.
          </p>
          <ReadFailureDetails detail={list.detail} testId="revision-compare-running-error-details" />
        </>
      ) : null}
      {list.phase === "ready" && picked === null ? (
        <p className="kbot-shell__revision-empty" data-testid="revision-compare-running-none">
          Nothing from this strategy is armed, so nothing runs to compare with.
        </p>
      ) : null}
      {picked !== null ? (
        <>
          {runs.length > 1 ? (
            <div className="kbot-revision-compare__picks">
              <label htmlFor={pickId}>Running on</label>
              <select
                id={pickId}
                data-testid="revision-compare-running-pick"
                value={runKey(picked)}
                onChange={(event) => {
                  setPickedKey(event.target.value);
                }}
              >
                {runs.map((run) => (
                  <option key={runKey(run)} value={runKey(run)}>
                    {runOptionLabel(run)}
                  </option>
                ))}
              </select>
            </div>
          ) : null}
          <p className="kbot-revision-compare__note" data-testid="revision-compare-running-mode">
            {runModeLine(picked, canApply)}
          </p>
          {runningId === null ? (
            <p className="kbot-shell__revision-empty" data-testid="revision-compare-running-unsaved">
              Krellbot couldn&apos;t match what runs on {runMarket(picked)} to a saved revision, so this
              revision can&apos;t be compared with it.
            </p>
          ) : null}
          {runningId !== null && !comparable ? (
            <p className="kbot-shell__revision-empty" data-testid="revision-compare-running-same">
              This revision is the one running on {runMarket(picked)}.
            </p>
          ) : null}
          {shown.phase === "loading" ? (
            <p
              className="kbot-revision-compare__loading"
              role="status"
              data-testid="revision-compare-running-diff-loading"
            >
              Comparing with what runs now…
            </p>
          ) : null}
          {shown.phase === "error" ? (
            <>
              <p
                className="kbot-revision-compare__error"
                role="alert"
                data-testid="revision-compare-running-diff-error"
              >
                Krellbot couldn&apos;t read both revisions to compare them.
              </p>
              <ReadFailureDetails detail={shown.detail} testId="revision-compare-running-diff-error-details" />
            </>
          ) : null}
          {shown.phase === "done" ? (
            <RunningChanges run={picked} changes={shown.changes} />
          ) : null}
          {mustRestart ? (
            <p className="kbot-revision-compare__hint" data-testid="revision-compare-apply-restart">
              This revision changes the market or timeframe, so it can&apos;t be applied to the paper run on{" "}
              {runMarket(picked)}. To use it there, stop the run and start it again with this revision.
            </p>
          ) : null}
          {offerApply ? (
            <div className="kbot-revision-compare__picks">
              <button
                ref={openerRef}
                type="button"
                className="kbot-revision-compare__run"
                data-testid="revision-compare-apply-open"
                onClick={() => {
                  if (applyKey !== null) {
                    setApplyFor(applyKey, { phase: "confirm" });
                  }
                }}
              >
                Apply to the paper run
              </button>
            </div>
          ) : null}
          {canApply && applyState !== null && (applyState.phase === "confirm" || applyState.phase === "pending") ? (
            <ApplyConfirm
              where={runMarket(picked)}
              scheduled={shown.phase === "done" && shown.scheduled}
              pending={applyState.phase === "pending"}
              onConfirm={confirmApply}
              onCancel={() => {
                if (applyKey !== null) {
                  focusOpener.current = true;
                  setApplyFor(applyKey, null);
                }
              }}
            />
          ) : null}
          {applyState?.phase === "applied" ? (
            <p className="kbot-revision-compare__note" role="status" data-testid="revision-compare-apply-applied">
              Applied. The paper run on {runMarket(picked)} now uses this revision. Anything it holds is still the
              run&apos;s own.
            </p>
          ) : null}
          {applyState?.phase === "refused" ? (
            <>
              <p
                className="kbot-revision-compare__error"
                role="alert"
                data-testid="revision-compare-apply-refused"
                data-code={applyState.code}
              >
                {applyRefusalText(applyState.code, picked)}
              </p>
              <ReadFailureDetails detail={applyState.detail} testId="revision-compare-apply-refused-details" />
            </>
          ) : null}
          {applyState?.phase === "unknown" ? (
            <>
              <p className="kbot-revision-compare__error" role="alert" data-testid="revision-compare-apply-unknown">
                Krellbot couldn&apos;t confirm whether this revision was applied to the run on {runMarket(picked)}.
                Check what runs there before you try again.
              </p>
              <ReadFailureDetails detail={applyState.detail} testId="revision-compare-apply-unknown-details" />
            </>
          ) : null}
          <details data-testid="revision-compare-running-details">
            <summary>Details</summary>
            <dl>
              <dt>Running revision</dt>
              <dd>
                {runningId === null ? (
                  "couldn't match it to a saved revision"
                ) : (
                  <code data-testid="revision-compare-running-details-running">{runningId}</code>
                )}
              </dd>
              <dt>This revision</dt>
              <dd>
                <code data-testid="revision-compare-running-details-draft">{row.revision_id}</code>
              </dd>
              <dt>Venue symbol</dt>
              <dd>
                <code>
                  {picked.venue} {picked.pair}
                </code>
              </dd>
            </dl>
          </details>
        </>
      ) : null}
    </div>
  );
}

/**
 * The question before an apply: what it does, what the run keeps, and the two answers.
 *
 * `scheduled`: the revision buys on a schedule, so the question also says that
 * the run starts a new budget, and buys nothing while it holds a position from
 * before until it sells that position.
 */
function ApplyConfirm({
  where,
  scheduled,
  pending,
  onConfirm,
  onCancel,
}: {
  where: string;
  scheduled: boolean;
  pending: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}): JSX.Element {
  const titleId = useId();
  const effectId = useId();
  const keepsId = useId();
  const scheduleId = useId();
  const headingRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    headingRef.current?.focus();
  }, []);
  return (
    <div role="region" aria-labelledby={titleId} data-testid="revision-compare-apply-confirm">
      <h4 id={titleId} ref={headingRef} tabIndex={-1} className="kbot-revision-compare__title">
        Apply this revision to the paper run on {where}?
      </h4>
      <p className="kbot-revision-compare__note" id={effectId} data-testid="revision-compare-apply-effect">
        Applying stops the paper run on {where} and starts it again with this revision, in one step: the re-arm
        each change above takes effect from.
      </p>
      <p className="kbot-revision-compare__note" id={keepsId} data-testid="revision-compare-apply-keeps">
        Anything the run holds stays its own, and so does any stop resting for it. The switch buys, sells and
        cancels nothing, and never lowers a resting stop. Its paper balance, its daily loss limit and any hold on
        new buys stay as they are.
      </p>
      {scheduled ? (
        <p className="kbot-revision-compare__note" id={scheduleId} data-testid="revision-compare-apply-schedule">
          This revision buys on a schedule, with a new budget. If the run holds a position when you apply it, it
          buys nothing until it sells that position.
        </p>
      ) : null}
      <div className="kbot-revision-compare__picks">
        <button
          type="button"
          className="kbot-revision-compare__run"
          data-testid="revision-compare-apply-go"
          aria-describedby={scheduled ? `${effectId} ${keepsId} ${scheduleId}` : `${effectId} ${keepsId}`}
          disabled={pending}
          onClick={onConfirm}
        >
          {pending ? "Applying…" : "Apply this revision"}
        </button>
        <button
          type="button"
          className="kbot-revision-compare__run"
          data-testid="revision-compare-apply-cancel"
          disabled={pending}
          onClick={onCancel}
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

function RunningChanges({
  run,
  changes,
}: {
  run: RunningRevision;
  changes: ReadonlyArray<RevisionCompareChange>;
}): JSX.Element {
  if (changes.length === 0) {
    return (
      <p className="kbot-shell__revision-empty" data-testid="revision-compare-running-identical">
        No field differs from the revision running on {runMarket(run)}.
      </p>
    );
  }
  return (
    <>
      <header className="kbot-shell__revision-summary" data-testid="revision-compare-running-summary">
        {changes.length} difference{changes.length === 1 ? "" : "s"} from the revision running on{" "}
        {runMarket(run)}:
        {SUMMARY_KINDS.map((kind) => (
          <span key={kind} className={`kbot-shell__revision-summary--${kind}`}>
            {changes.filter((change) => change.kind === kind).length} {KIND_TEXT[kind]}
          </span>
        ))}
      </header>
      <div className="kbot-revision-compare__scroll">
        <table className="kbot-revision-compare__table">
          <thead>
            <tr>
              <th scope="col">Path</th>
              <th scope="col">Change</th>
              <th scope="col">Running now</th>
              <th scope="col">This revision</th>
              <th scope="col">Takes effect</th>
            </tr>
          </thead>
          <tbody>
            {changes.map((change) => (
              <tr
                key={`${change.kind}:${change.path}`}
                className={`kbot-shell__revision-row kbot-shell__revision-row--${change.kind}`}
                data-testid="revision-compare-running-change"
                data-kind={change.kind}
                data-path={change.path}
              >
                <td className="kbot-shell__revision-row__path">
                  <code>{change.path}</code>
                </td>
                <td>
                  <span
                    className={`kbot-shell__revision-row__kind kbot-shell__revision-row__kind--${change.kind}`}
                  >
                    {KIND_TEXT[change.kind]}
                  </span>
                </td>
                <td className="kbot-shell__revision-row__previous">
                  <code data-testid="revision-compare-running-previous">
                    {change.previous ?? "— (not present)"}
                  </code>
                </td>
                <td className="kbot-shell__revision-row__next">
                  <code data-testid="revision-compare-running-next">{change.next ?? "— (not present)"}</code>
                </td>
                {/* The row's grid has four tracks: the timing note takes a full line under them. */}
                <td style={{ gridColumn: "1 / -1" }}>
                  Takes effect:{" "}
                  <span data-testid="revision-compare-running-effect">{changeTakesEffect(change.path, run.mode)}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

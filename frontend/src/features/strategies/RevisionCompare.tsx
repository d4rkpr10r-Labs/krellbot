import { useCallback, useEffect, useId, useRef, useState, type JSX } from "react";
import { formatMarket } from "../../components/format/marketName";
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
 * effect on that run. It offers no action, on a paper run or a live one.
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

export type RevisionCompareProps = {
  client: LibraryClient;
  /** The already-listed revisions this surface can choose between. */
  rows: ReadonlyArray<OwnedDraftSummary>;
  /** The row whose Compare control opened this surface. */
  row: OwnedDraftSummary;
  onClose?: () => void;
};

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
        <RunningCompare client={client} row={row} />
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

/**
 * What a run is, and that nothing here changes it. For a live run, what any
 * other revision needs before it runs live there (the arm path refuses a
 * second record on a venue and pair, and a live arm without an unexpired
 * authorization for them): necessary steps, never a promise that they suffice.
 */
function runModeLine(run: RunningRevision): string {
  if (run.mode === "live") {
    return (
      `Running live on ${runMarket(run)}. Nothing here changes the live run. To run live there, this revision ` +
      "must be armed live after that run is disarmed, with an unexpired live authorization for that venue and pair."
    );
  }
  if (run.mode === "paper") {
    return `Running on paper on ${runMarket(run)}. Nothing here changes that run.`;
  }
  return `Running on ${runMarket(run)}. Nothing here changes that run.`;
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
  | { phase: "done"; runningId: string; changes: ReadonlyArray<RevisionCompareChange> };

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
 * armed run of the same strategy uses. Reads only: the armed runs through
 * `listRunning`, then both revisions' stored bytes through `getJson`.
 */
function RunningCompare({
  client,
  row,
}: {
  client: LibraryClient;
  row: OwnedDraftSummary;
}): JSX.Element {
  const packId = row.id || row.strategy_id;
  const [list, setList] = useState<RunningListState>({ phase: "loading" });
  const [pickedKey, setPickedKey] = useState<string | null>(null);
  const [diff, setDiff] = useState<RunningDiffState>({ phase: "idle" });
  const listSeq = useRef(0);
  const diffSeq = useRef(0);
  const pickId = useId();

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
        const changes = diffRevisionPacks(
          parseRevisionBytes(running.bytes, runningId),
          parseRevisionBytes(draft.bytes, draftId),
        );
        setDiff({ phase: "done", runningId, changes });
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

  return (
    <div data-testid="revision-compare-running">
      <p className="kbot-revision-compare__note" data-testid="revision-compare-running-note">
        Compare this revision with the one a run uses now, field by field, and see when each
        change would take effect. Nothing here arms, disarms or changes a run.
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
            {runModeLine(picked)}
          </p>
          {runningId === null ? (
            <p className="kbot-shell__revision-empty" data-testid="revision-compare-running-unsaved">
              What runs on {runMarket(picked)} is not a saved revision, so this revision can&apos;t be
              compared with it.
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
          <details data-testid="revision-compare-running-details">
            <summary>Details</summary>
            <dl>
              <dt>Running revision</dt>
              <dd>
                {runningId === null ? (
                  "not a saved revision"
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

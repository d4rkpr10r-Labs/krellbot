import "./SavedStrategyLibrary.signal.css";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type JSX,
  type KeyboardEvent,
} from "react";
import { getCsrf } from "../../session";
import type {
  LibraryClient,
  OwnedDraftSummary,
} from "./libraryClient";
import { summarizeDraftState } from "./draftStateLabel";
import { RevisionCompare } from "./RevisionCompare";

export type {
  LibraryClient,
  OwnedDraftSummary,
  OwnedRevisionBytes,
} from "./libraryClient";

export type SavedStrategyLibraryProps = {
  client: LibraryClient;
  /** Host loads the fetched bytes into the Editor's revision state. */
  onReopen: (summary: OwnedDraftSummary, bytes: string) => void;
  /** Host starts a fresh, empty owned draft in the existing Editor. */
  onNewStrategy?: () => void;
  /** Host seeds a new draft from a copy of this owned revision's bytes. */
  onCopyAsNew?: (summary: OwnedDraftSummary, bytes: string) => void;
  /**
   * Host freezes the open editor while a Reopen/Copy read is in flight so
   * edits cannot be made and then silently dropped on remount.
   */
  onEditorReplaceBusyChange?: (busy: boolean) => void;
  /** Strategy file export and reviewed import; the loopback API when absent. */
  bundleClient?: StrategyBundleClient;
};

// ---- strategy files (M31.4) ----------------------------------------------
//
// Export downloads one saved strategy as a file. Import posts a file's own
// bytes for a dry run that saves nothing, shows what it would add, and saves
// new drafts only when the person confirms that exact plan.

const BUNDLE_ROUTE = "/api/v1/strategies/bundles";
const IMPORT_PLAN_HEADER = "X-Krellbot-Import-Plan";
/** The largest strategy file the import reads: 16 MiB, as the API bounds it. */
export const MAX_STRATEGY_FILE_BYTES = 16 * 1024 * 1024;
/** The strategy ids the export route accepts. */
const EXPORTABLE_STRATEGY_ID = /^[a-z0-9][a-z0-9-]{0,31}$/;
/** Research results listed in the review before the rest are counted. */
const RECEIPT_ROWS_SHOWN = 20;

export type BundleRevisionAction = "create" | "exists" | "left_out";

export type BundleRevisionReview = {
  revision_id: string;
  parent_revision_id: string | null;
  created_at: string;
  /** False when a new draft gets the time of the import, not the file's date. */
  created_at_kept: boolean;
  label: string;
  pair: string;
  timeframe: string;
  action: BundleRevisionAction;
  /** Why it is left out, in plain words; empty otherwise. */
  message: string;
  /** The first strategy-check errors; ``errors_total`` counts them all. */
  errors: ReadonlyArray<{ field: string; message: string }>;
  errors_total: number;
};

export type BundleReceiptReview = {
  index: number;
  matched: boolean;
  /** Why it is left out, in plain words; empty when matched. */
  message: string;
  revision_ids: ReadonlyArray<string>;
  venue: string;
  pair: string;
  tf: string;
  from: string;
  to: string;
  run_record: "names_this_result" | "does_not_match" | "none";
};

export type BundleDryRun = {
  strategy_id: string;
  plan_sha256: string;
  revisions_on_this_machine: number;
  revisions: ReadonlyArray<BundleRevisionReview>;
  receipts: ReadonlyArray<BundleReceiptReview>;
  unknown_fields: ReadonlyArray<string>;
  unknown_fields_total: number;
};

export type BundleCommitResult = {
  /** False when the import stopped part way: ``created`` lists what was saved. */
  ok: boolean;
  strategy_id: string;
  message: string;
  created: ReadonlyArray<string>;
  already_here: ReadonlyArray<string>;
  /** Not on this computer. */
  not_created: ReadonlyArray<string>;
  /** A file that does not read as a complete draft, or an unreadable drafts folder: the library does not show them. */
  not_usable: ReadonlyArray<string>;
  left_out: ReadonlyArray<string>;
};

export type StrategyBundleClient = {
  exportBundle(strategyId: string): Promise<Blob>;
  dryRun(bytes: ArrayBuffer): Promise<BundleDryRun>;
  commit(bytes: ArrayBuffer, planSha256: string): Promise<BundleCommitResult>;
};

type RawRecord = Record<string, unknown>;

function asRecord(raw: unknown): RawRecord {
  return raw !== null && typeof raw === "object" && !Array.isArray(raw)
    ? (raw as RawRecord)
    : {};
}

function asText(raw: unknown): string {
  return typeof raw === "string" ? raw : "";
}

function asTexts(raw: unknown): string[] {
  return Array.isArray(raw)
    ? raw.filter((item): item is string => typeof item === "string")
    : [];
}

function asCount(raw: unknown): number {
  return typeof raw === "number" && Number.isFinite(raw) && raw > 0
    ? Math.floor(raw)
    : 0;
}

function adaptRevisionReview(raw: unknown): BundleRevisionReview {
  const row = asRecord(raw);
  return {
    revision_id: asText(row.revision_id),
    parent_revision_id:
      typeof row.parent_revision_id === "string" ? row.parent_revision_id : null,
    created_at: asText(row.created_at),
    // The file's date is shown as kept only when the review says so.
    created_at_kept: row.created_at_kept === true,
    label: asText(row.label),
    pair: asText(row.pair),
    timeframe: asText(row.timeframe),
    // Anything the review does not name as created or already here is left out.
    action:
      row.action === "create" || row.action === "exists" ? row.action : "left_out",
    message: asText(row.message),
    errors: Array.isArray(row.errors)
      ? row.errors.map((error) => {
          const item = asRecord(error);
          return { field: asText(item.field), message: asText(item.message) };
        })
      : [],
    errors_total: asCount(row.errors_total),
  };
}

function adaptReceiptReview(raw: unknown, index: number): BundleReceiptReview {
  const row = asRecord(raw);
  return {
    index: typeof row.index === "number" ? row.index : index,
    matched: row.status === "matched",
    message: asText(row.message),
    revision_ids: asTexts(row.revision_ids),
    venue: asText(row.venue),
    pair: asText(row.pair),
    tf: asText(row.tf),
    from: asText(row.from),
    to: asText(row.to),
    run_record:
      row.run_record === "names_this_result" || row.run_record === "does_not_match"
        ? row.run_record
        : "none",
  };
}

function adaptDryRun(raw: unknown): BundleDryRun {
  const body = asRecord(raw);
  return {
    strategy_id: asText(body.strategy_id),
    plan_sha256: asText(body.plan_sha256),
    revisions_on_this_machine: asCount(body.revisions_on_this_machine),
    revisions: Array.isArray(body.revisions)
      ? body.revisions.map(adaptRevisionReview)
      : [],
    receipts: Array.isArray(body.receipts)
      ? body.receipts.map(adaptReceiptReview)
      : [],
    unknown_fields: asTexts(body.unknown_fields),
    unknown_fields_total: asCount(body.unknown_fields_total),
  };
}

function adaptCommit(raw: unknown): BundleCommitResult {
  const body = asRecord(raw);
  return {
    ok: body.ok === true,
    strategy_id: asText(body.strategy_id),
    message: asText(body.message),
    created: asTexts(body.created),
    already_here: asTexts(body.already_here),
    not_created: asTexts(body.not_created),
    not_usable: asTexts(body.not_usable),
    left_out: asTexts(body.left_out),
  };
}

async function readBody(response: Response): Promise<RawRecord> {
  try {
    return asRecord(await response.json());
  } catch {
    return {};
  }
}

/** The API's own plain-words refusal, or what failed and its status. */
async function refusalOf(response: Response, failure: string): Promise<Error> {
  const message = asText((await readBody(response)).message);
  return new Error(message || `${failure} (${response.status})`);
}

export function createStrategyBundleClient(): StrategyBundleClient {
  const post = (path: string, bytes: ArrayBuffer, headers: Record<string, string> = {}) =>
    fetch(`${BUNDLE_ROUTE}/${path}`, {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        "X-Krellbot-CSRF": getCsrf(),
        ...headers,
      },
      body: bytes,
    });
  return {
    async exportBundle(strategyId: string): Promise<Blob> {
      const response = await fetch(
        `${BUNDLE_ROUTE}/${encodeURIComponent(strategyId)}`,
        {
          method: "GET",
          credentials: "include",
          headers: { "X-Krellbot-CSRF": getCsrf() },
        },
      );
      if (!response.ok) {
        throw await refusalOf(response, "Export failed");
      }
      return response.blob();
    },
    async dryRun(bytes: ArrayBuffer): Promise<BundleDryRun> {
      const response = await post("dry-run", bytes);
      if (!response.ok) {
        throw await refusalOf(response, "The file could not be reviewed");
      }
      return adaptDryRun(await response.json());
    },
    async commit(bytes: ArrayBuffer, planSha256: string): Promise<BundleCommitResult> {
      const response = await post("commit", bytes, {
        [IMPORT_PLAN_HEADER]: planSha256,
      });
      const body = await readBody(response);
      // An import that stopped part way still says which drafts it saved.
      if (response.ok || body.code === "bundle_import_incomplete") {
        return adaptCommit(body);
      }
      throw new Error(
        asText(body.message) || `The import failed (${response.status})`,
      );
    },
  };
}

function readFileBytes(file: Blob): Promise<ArrayBuffer> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = reader.result;
      if (result !== null && typeof result !== "string") {
        resolve(result);
      } else {
        reject(new Error("The file could not be read."));
      }
    };
    reader.onerror = () => {
      reject(new Error("The file could not be read."));
    };
    reader.readAsArrayBuffer(file);
  });
}

function saveDownload(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = fileName;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

function shortId(revisionId: string): string {
  return revisionId.slice(0, 12);
}

const ACTION_WORDS: Record<BundleRevisionAction, string> = {
  create: "New draft",
  exists: "Already here",
  left_out: "Left out",
};

function receiptWords(receipt: BundleReceiptReview): string {
  if (!receipt.matched) {
    return `Entry ${receipt.index + 1} is left out: ${receipt.message || "it is not used."}`;
  }
  const market = [receipt.venue, receipt.pair, receipt.tf].filter(Boolean).join(" ");
  const window =
    receipt.from && receipt.to ? `, ${receipt.from} to ${receipt.to}` : "";
  const revisions = receipt.revision_ids.map(shortId).join(", ");
  const run =
    receipt.run_record === "names_this_result"
      ? "Its run record is in the file."
      : receipt.run_record === "does_not_match"
        ? "Its run record does not name this result."
        : "No run record.";
  return `${market || "Backtest"}${window}, for revision ${revisions}. ${run}`;
}

type ImportState =
  | { kind: "idle" }
  | { kind: "reading"; fileName: string }
  | { kind: "review"; fileName: string; bytes: ArrayBuffer; report: BundleDryRun }
  | { kind: "saving"; fileName: string; bytes: ArrayBuffer; report: BundleDryRun }
  | { kind: "saved"; result: BundleCommitResult }
  | { kind: "failed"; stage: "review" | "save"; message: string };

function countActions(report: BundleDryRun): Record<BundleRevisionAction, number> {
  const counts: Record<BundleRevisionAction, number> = {
    create: 0,
    exists: 0,
    left_out: 0,
  };
  for (const revision of report.revisions) {
    counts[revision.action] += 1;
  }
  return counts;
}

type ReviewState = Extract<ImportState, { kind: "reading" | "review" | "saving" }>;

/**
 * The dry run of one strategy file: what it would add, what is already
 * here, what is left out and why. Nothing is saved until Confirm.
 */
function StrategyFileReview({
  state,
  onConfirm,
  onCancel,
}: {
  state: ReviewState;
  onConfirm: () => void;
  onCancel: () => void;
}): JSX.Element {
  const headingId = useId();
  const effectId = useId();
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const report = state.kind === "reading" ? null : state.report;
  const saving = state.kind === "saving";

  // Move focus to the review when it opens and again when the dry run
  // arrives, so keyboard and screen reader users land on what changed.
  useEffect(() => {
    headingRef.current?.focus();
  }, [report]);

  if (report === null) {
    return (
      <section
        className="kbot-strategy-library__group"
        role="region"
        aria-labelledby={headingId}
        aria-busy="true"
        data-testid="library-import-review"
      >
        <div className="kbot-strategy-library__group-head">
          <h3
            ref={headingRef}
            id={headingId}
            tabIndex={-1}
            className="kbot-strategy-library__group-title"
          >
            Reviewing {state.fileName}…
          </h3>
          <div className="kbot-strategy-library__row-actions">
            <button
              type="button"
              className="kbot-strategy-library__btn"
              data-testid="library-import-cancel"
              onClick={onCancel}
            >
              Cancel
            </button>
          </div>
        </div>
        <p className="kbot-strategy-library__intro">
          Nothing has been saved. Krellbot is checking what this file would add.
        </p>
      </section>
    );
  }

  const counts = countActions(report);
  const strategyId = report.strategy_id || "(unknown strategy)";
  const receiptsShown = report.receipts.slice(0, RECEIPT_ROWS_SHOWN);
  const receiptsHidden = report.receipts.length - receiptsShown.length;
  const unknownHidden = report.unknown_fields_total - report.unknown_fields.length;

  return (
    <section
      className="kbot-strategy-library__group"
      role="region"
      aria-labelledby={headingId}
      aria-busy={saving || undefined}
      data-testid="library-import-review"
    >
      <div className="kbot-strategy-library__group-head">
        <h3
          ref={headingRef}
          id={headingId}
          tabIndex={-1}
          className="kbot-strategy-library__group-title"
        >
          Review {state.fileName} before saving
        </h3>
        <p className="kbot-strategy-library__group-count">
          Strategy {strategyId}
        </p>
      </div>
      <p className="kbot-strategy-library__intro" data-testid="library-import-summary">
        Nothing has been saved yet. This file holds{" "}
        {plural(report.revisions.length, "revision", "revisions")} of {strategyId}:{" "}
        {counts.create} would be new drafts, {counts.exists} already here,{" "}
        {counts.left_out} left out.
        {report.revisions_on_this_machine > 0
          ? ` This computer already has ${plural(report.revisions_on_this_machine, "saved revision", "saved revisions")} of ${strategyId}.`
          : ""}
      </p>
      <ul className="kbot-strategy-library__list">
        {report.revisions.map((revision) => (
          <li
            key={revision.revision_id}
            className="kbot-strategy-library__row"
            data-testid="library-import-revision"
            data-revision-id={revision.revision_id}
            data-action={revision.action}
          >
            <div className="kbot-strategy-library__row-main">
              <p className="kbot-strategy-library__row-title">
                {revision.label || "(no label)"}
              </p>
              <p className="kbot-strategy-library__row-meta">
                <span className="kbot-strategy-library__meta-item">
                  {displayValue(revision.pair, "(no pair)")}
                </span>
                <span className="kbot-strategy-library__meta-sep" aria-hidden="true">
                  ·
                </span>
                <span className="kbot-strategy-library__meta-item">
                  {displayValue(revision.timeframe, "(no timeframe)")}
                </span>
              </p>
              <p className="kbot-strategy-library__row-identity">
                <span className="kbot-strategy-library__state">
                  {ACTION_WORDS[revision.action]}
                </span>
                <span className="kbot-strategy-library__identity-item">
                  {revision.revision_id}
                </span>
                <span className="kbot-strategy-library__identity-item">
                  {revision.parent_revision_id === null
                    ? "First revision"
                    : `After ${shortId(revision.parent_revision_id)}`}
                </span>
                <span
                  className="kbot-strategy-library__identity-item"
                  data-testid="library-import-revision-date"
                >
                  {revision.action === "create" && !revision.created_at_kept
                    ? "Dated when saved: the file's date is not used"
                    : revision.created_at || "(unknown date)"}
                </span>
              </p>
              {revision.action === "left_out" ? (
                <p
                  className="kbot-strategy-library__row-meta"
                  data-testid="library-import-left-out-reason"
                >
                  {revision.message || "It cannot be imported."}
                </p>
              ) : null}
              {revision.errors.length > 0 ? (
                <ul
                  className="kbot-strategy-library__list"
                  aria-label={`Strategy check errors for revision ${shortId(revision.revision_id)}`}
                >
                  {revision.errors.map((error, index) => (
                    <li
                      key={`${index}-${error.field}`}
                      className="kbot-strategy-library__row-meta"
                    >
                      {error.field}: {error.message}
                    </li>
                  ))}
                  {revision.errors_total > revision.errors.length ? (
                    <li className="kbot-strategy-library__row-meta">
                      and {revision.errors_total - revision.errors.length} more
                    </li>
                  ) : null}
                </ul>
              ) : null}
            </div>
          </li>
        ))}
      </ul>
      {report.receipts.length > 0 ? (
        <div
          className="kbot-strategy-library__group"
          data-testid="library-import-receipts"
        >
          <h3 className="kbot-strategy-library__group-title">
            Research results in this file
          </h3>
          <p className="kbot-strategy-library__intro">
            The file says these are simulated backtests stored on the computer
            that exported it. They are listed for reference only and are not
            market performance. Krellbot did not re-run or check them here, and
            importing does not save them.
          </p>
          <ul className="kbot-strategy-library__list">
            {receiptsShown.map((receipt) => (
              <li
                key={receipt.index}
                className="kbot-strategy-library__row-meta"
                data-testid="library-import-receipt"
                data-matched={receipt.matched ? "true" : "false"}
              >
                {receiptWords(receipt)}
              </li>
            ))}
            {receiptsHidden > 0 ? (
              <li className="kbot-strategy-library__row-meta">
                and {receiptsHidden} more
              </li>
            ) : null}
          </ul>
        </div>
      ) : null}
      {report.unknown_fields_total > 0 ? (
        <p
          className="kbot-strategy-library__row-meta"
          data-testid="library-import-unknown-fields"
        >
          Left out because Krellbot does not use them:{" "}
          {report.unknown_fields.join(", ")}
          {unknownHidden > 0 ? `, and ${unknownHidden} more` : ""}.
        </p>
      ) : null}
      {counts.create > 0 ? (
        <p className="kbot-strategy-library__intro" id={effectId}>
          Confirming saves {plural(counts.create, "revision", "revisions")} of{" "}
          {strategyId} as new drafts on this computer. It does not start, arm or
          change any run, and it does not change your settings.
        </p>
      ) : (
        <p className="kbot-strategy-library__intro" data-testid="library-import-nothing-to-add">
          Nothing in this file would be added, so there is nothing to save.
        </p>
      )}
      <div className="kbot-strategy-library__row-actions">
        {counts.create > 0 ? (
          <button
            type="button"
            className="kbot-strategy-library__new"
            data-testid="library-import-confirm"
            aria-describedby={effectId}
            aria-busy={saving || undefined}
            disabled={saving}
            onClick={onConfirm}
          >
            {saving
              ? "Saving drafts…"
              : `Save ${plural(counts.create, "new draft", "new drafts")}`}
          </button>
        ) : null}
        <button
          type="button"
          className="kbot-strategy-library__btn"
          data-testid="library-import-cancel"
          disabled={saving}
          onClick={onCancel}
        >
          {counts.create > 0 ? "Cancel" : "Close"}
        </button>
      </div>
    </section>
  );
}

/**
 * What a commit saved, or why a file was not imported: announced and focused.
 * ``listed`` holds the revision ids the library lists now: another writer can
 * finish saving a revision after the import found it not usable, and once the
 * library lists it, it is no longer named as not usable.
 */
function StrategyFileOutcome({
  state,
  listed,
}: {
  state: Extract<ImportState, { kind: "saved" | "failed" }>;
  listed: ReadonlySet<string>;
}): JSX.Element {
  const outcomeRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    outcomeRef.current?.focus();
  }, [state]);

  if (state.kind === "failed") {
    return (
      <div
        ref={outcomeRef}
        tabIndex={-1}
        className="kbot-strategy-library__error"
        role="alert"
        data-testid="library-import-error"
      >
        {state.stage === "review"
          ? `This file was not imported: ${state.message}`
          : `Saving did not finish: ${state.message}`}
      </div>
    );
  }

  const { result } = state;
  const strategyId = result.strategy_id || "(unknown strategy)";
  if (!result.ok) {
    const notUsable = result.not_usable.filter((revisionId) => !listed.has(revisionId));
    return (
      <div
        ref={outcomeRef}
        tabIndex={-1}
        className="kbot-strategy-library__error"
        role="alert"
        data-testid="library-import-incomplete"
      >
        <p>{result.message || "The import stopped part way."}</p>
        <p>
          Saved as new drafts:{" "}
          <span className="kbot-strategy-library__identity-item">
            {result.created.length > 0 ? result.created.join(", ") : "none"}
          </span>
        </p>
        <p>
          Not saved:{" "}
          <span className="kbot-strategy-library__identity-item">
            {result.not_created.length > 0 ? result.not_created.join(", ") : "none"}
          </span>
        </p>
        {notUsable.length > 0 ? (
          <p data-testid="library-import-not-usable">
            Not usable here:{" "}
            <span className="kbot-strategy-library__identity-item">
              {notUsable.join(", ")}
            </span>
            . When the import checked, their files in the drafts folder did not
            read as complete drafts, or the folder could not be read. If the
            library still does not show one, moving its file out of the drafts
            folder in the Krellbot home lets an import save it.
          </p>
        ) : null}
      </div>
    );
  }
  return (
    <div
      ref={outcomeRef}
      tabIndex={-1}
      className="kbot-strategy-library__intro"
      role="status"
      data-testid="library-import-saved"
    >
      {result.created.length > 0
        ? `Saved ${plural(result.created.length, "new draft", "new drafts")} of ${strategyId} on this computer.`
        : `No new drafts were saved for ${strategyId}.`}
      {result.already_here.length > 0
        ? ` ${plural(result.already_here.length, "revision was", "revisions were")} already here.`
        : ""}
      {result.left_out.length > 0
        ? ` ${plural(result.left_out.length, "revision was", "revisions were")} left out.`
        : ""}{" "}
      Nothing was armed or started.
    </div>
  );
}

type LoadPhase = "loading" | "ready" | "error";

type StrategyGroup = {
  key: string;
  heading: string;
  revisions: OwnedDraftSummary[];
};

function rowTitle(row: OwnedDraftSummary): string {
  return row.label || row.id || row.strategy_id || "(untitled)";
}

function displayValue(value: string, placeholder: string): string {
  return value || placeholder;
}

/** Case-insensitive local match over the identity fields the rows carry. */
function matchesQuery(row: OwnedDraftSummary, query: string): boolean {
  const haystack = [
    row.label,
    row.id,
    row.strategy_id,
    row.revision_id,
    row.pair,
    row.timeframe,
  ]
    .join(" ")
    .toLowerCase();
  return haystack.includes(query);
}

function groupByStrategy(
  rows: ReadonlyArray<OwnedDraftSummary>,
): StrategyGroup[] {
  const groups: StrategyGroup[] = [];
  const byKey = new Map<string, StrategyGroup>();
  for (const row of rows) {
    const key = row.strategy_id || row.id || row.revision_id;
    const heading = row.strategy_id || row.id || "(untitled strategy)";
    let group = byKey.get(key);
    if (!group) {
      group = { key, heading, revisions: [] };
      byKey.set(key, group);
      groups.push(group);
    }
    group.revisions.push(row);
  }
  return groups;
}

/** A group exports when it is one saved strategy id the export route accepts. */
function isExportable(group: StrategyGroup): boolean {
  return (
    EXPORTABLE_STRATEGY_ID.test(group.key) &&
    group.revisions.some((row) => row.strategy_id === group.key)
  );
}

/** Missing or "workstation" origin is a plain draft; anything else was agent-drafted. */
function isAgentOrigin(origin: string | undefined): origin is string {
  return typeof origin === "string" && origin !== "" && origin !== "workstation";
}

export function SavedStrategyLibrary({
  client,
  onReopen,
  onNewStrategy,
  onCopyAsNew,
  onEditorReplaceBusyChange,
  bundleClient,
}: SavedStrategyLibraryProps): JSX.Element {
  const defaultBundleClient = useMemo(() => createStrategyBundleClient(), []);
  const bundles = bundleClient ?? defaultBundleClient;
  const [importState, setImportState] = useState<ImportState>({ kind: "idle" });
  const [exportingId, setExportingId] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const importInputId = useId();
  const importHintId = useId();
  const importFileRef = useRef<HTMLInputElement | null>(null);
  // Each file pick, Cancel or Confirm takes a new token: a dry run or a
  // commit that settles after a newer one started is not shown.
  const importTokenRef = useRef(0);
  // Dry runs and commits sent and not yet answered, one whose answer is
  // dropped after Cancel included. The engine reads one strategy file at a
  // time, so the picker stays disabled until each answer lands.
  const [importRequestsInFlight, setImportRequestsInFlight] = useState(0);
  // Cancel returns focus to the picker; while it is disabled, focus moves
  // there once it is enabled again.
  const focusPickerWhenEnabledRef = useRef(false);
  const importBusy =
    importState.kind === "reading" ||
    importState.kind === "saving" ||
    importRequestsInFlight > 0;
  const mountedRef = useRef(true);
  // Each list read takes a number; only the latest read decides what the
  // list shows, so a slow earlier read cannot hide drafts an import saved.
  const listReadRef = useRef(0);
  const listClientRef = useRef(client);
  listClientRef.current = client;
  const [rows, setRows] = useState<ReadonlyArray<OwnedDraftSummary>>([]);
  const listedRevisionIds = useMemo(
    () => new Set(rows.map((row) => row.revision_id)),
    [rows],
  );
  const [phase, setPhase] = useState<LoadPhase>("loading");
  const [error, setError] = useState<string | null>(null);
  const [reopenError, setReopenError] = useState<string | null>(null);
  const [copyError, setCopyError] = useState<string | null>(null);
  const [reopeningRevision, setOpeningRevision] = useState<string | null>(null);
  const [copyingRevisions, setCopyingRevisions] = useState<string[]>([]);
  const openingRevision = reopeningRevision ?? copyingRevisions[0] ?? null;
  const [compareRow, setCompareRow] = useState<OwnedDraftSummary | null>(null);
  const [query, setQuery] = useState("");
  const [stateFilter, setStateFilter] = useState<"all" | OwnedDraftSummary["state"]>("all");
  const searchRef = useRef<HTMLInputElement | null>(null);
  const stateFilterRef = useRef<HTMLSelectElement | null>(null);
  // Intent lifetime for editor-changing reads. Each Reopen/Copy read
  // captures the current generation; a newer New owned strategy intent,
  // a client replacement, or unmount retires the generation so a late
  // success/error/finalizer can no longer change the host editor or
  // this library's busy/error state. Reads started inside the current
  // generation (including parallel Copies) settle normally.
  const readGenerationRef = useRef(0);
  const editorReplaceBusyChangeRef = useRef(onEditorReplaceBusyChange);
  editorReplaceBusyChangeRef.current = onEditorReplaceBusyChange;
  const notifyEditorReplaceBusy = (busy: boolean): void => {
    editorReplaceBusyChangeRef.current?.(busy);
  };

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      importTokenRef.current += 1;
    };
  }, []);

  useEffect(() => {
    if (importBusy || !focusPickerWhenEnabledRef.current) {
      return;
    }
    focusPickerWhenEnabledRef.current = false;
    // Only when the closed review left focus nowhere: never take it from
    // where the person has moved it since.
    const active = document.activeElement;
    if (active === null || active === document.body) {
      importFileRef.current?.focus();
    }
  }, [importBusy]);

  useEffect(() => {
    let cancelled = false;
    const read = ++listReadRef.current;
    setPhase("loading");
    setError(null);
    // The effect only re-runs for a new client generation: retire the
    // previous generation's busy markers here because their finalizers
    // are invalidated below and would otherwise never clear them.
    setOpeningRevision(null);
    setCopyingRevisions([]);
    notifyEditorReplaceBusy(false);
    client
      .listOwned()
      .then((owned) => {
        if (cancelled || listReadRef.current !== read) {
          return;
        }
        setRows(owned);
        setPhase("ready");
      })
      .catch((err: unknown) => {
        if (cancelled || listReadRef.current !== read) {
          return;
        }
        // Empty-on-error: never render fabricated rows.
        setRows([]);
        setError(err instanceof Error ? err.message : String(err));
        setPhase("error");
      });
    return () => {
      cancelled = true;
      // Client replacement and unmount both retire every still-pending
      // revision read of the old generation.
      readGenerationRef.current += 1;
      notifyEditorReplaceBusy(false);
    };
  }, [client]);

  const trimmedQuery = query.trim().toLowerCase();
  const filteredRows = useMemo(() => {
    const stateRows = stateFilter === "all"
      ? rows
      : rows.filter((row) => row.state === stateFilter);
    if (trimmedQuery === "") {
      return stateRows;
    }
    return stateRows.filter((row) => matchesQuery(row, trimmedQuery));
  }, [rows, stateFilter, trimmedQuery]);
  const groups = useMemo(() => groupByStrategy(filteredRows), [filteredRows]);

  const handleReopen = (summary: OwnedDraftSummary): void => {
    if (openingRevision !== null) {
      return;
    }
    setReopenError(null);
    setOpeningRevision(summary.revision_id);
    // Freeze the open editor for the whole revision read so mid-wait
    // edits cannot land and then vanish when the remount applies.
    notifyEditorReplaceBusy(true);
    const generation = readGenerationRef.current;
    client
      .getJson(summary.revision_id)
      .then((loaded) => {
        if (readGenerationRef.current !== generation) {
          // A newer editor intent superseded this read: drop the late
          // result so it cannot replace the newer editor.
          return;
        }
        // Read-only open: the stored revision's state and bytes are
        // never rewritten and nothing is armed here.
        onReopen(summary, loaded.bytes);
      })
      .catch((err: unknown) => {
        if (readGenerationRef.current !== generation) {
          return;
        }
        setReopenError(
          err instanceof Error ? err.message : String(err),
        );
      })
      .finally(() => {
        if (readGenerationRef.current !== generation) {
          return;
        }
        setOpeningRevision(null);
        notifyEditorReplaceBusy(false);
      });
  };

  const handleCopyAsNew = (summary: OwnedDraftSummary): void => {
    if (reopeningRevision !== null || copyingRevisions.includes(summary.revision_id)) {
      return;
    }
    setCopyError(null);
    setCopyingRevisions((pending) => [...pending, summary.revision_id]);
    notifyEditorReplaceBusy(true);
    const generation = readGenerationRef.current;
    client
      .getJson(summary.revision_id)
      .then((loaded) => {
        if (readGenerationRef.current !== generation) {
          // A newer editor intent superseded this read: drop the late
          // result so it cannot replace the newer editor.
          return;
        }
        // Copy only reads bytes: the origin revision's stored bytes,
        // state and arm/deploy state are never touched, and no save,
        // validate or arm happens here.
        onCopyAsNew?.(summary, loaded.bytes);
      })
      .catch((err: unknown) => {
        if (readGenerationRef.current !== generation) {
          return;
        }
        setCopyError(
          err instanceof Error ? err.message : String(err),
        );
      })
      .finally(() => {
        if (readGenerationRef.current !== generation) {
          return;
        }
        // Keep the host editor frozen while any same-generation Copy
        // read is still outstanding.
        setCopyingRevisions((pending) => {
          const next = pending.filter(
            (revisionId) => revisionId !== summary.revision_id,
          );
          if (next.length === 0) {
            notifyEditorReplaceBusy(false);
          }
          return next;
        });
      });
  };

  const handleNewStrategyClick = (): void => {
    // The host replaces the editor with a fresh owned draft: every
    // still-pending Reopen/Copy read is superseded, so retire them and
    // release their busy markers (their finalizers will not run).
    readGenerationRef.current += 1;
    setOpeningRevision(null);
    setCopyingRevisions([]);
    notifyEditorReplaceBusy(false);
    onNewStrategy?.();
  };

  /** Read the saved list again, as the first read does, after an import. */
  const refreshRows = (): void => {
    const read = ++listReadRef.current;
    listClientRef.current
      .listOwned()
      .then((owned) => {
        if (!mountedRef.current || listReadRef.current !== read) {
          return;
        }
        setRows(owned);
        setError(null);
        setPhase("ready");
      })
      .catch((err: unknown) => {
        if (!mountedRef.current || listReadRef.current !== read) {
          return;
        }
        setRows([]);
        setError(errorText(err));
        setPhase("error");
      });
  };

  const handleExport = (strategyId: string): void => {
    if (exportingId !== null) {
      return;
    }
    setExportError(null);
    setExportingId(strategyId);
    bundles
      .exportBundle(strategyId)
      .then((blob) => {
        if (!mountedRef.current) {
          return;
        }
        // The name comes from this computer's own saved strategy id.
        saveDownload(blob, `${strategyId}.strategy-bundle.json`);
      })
      .catch((err: unknown) => {
        if (!mountedRef.current) {
          return;
        }
        setExportError(errorText(err));
      })
      .finally(() => {
        if (!mountedRef.current) {
          return;
        }
        setExportingId(null);
      });
  };

  /** Count one dry run or commit as in flight until it is answered, whatever becomes of the answer. */
  const trackImportRequest = <T,>(request: Promise<T>): Promise<T> => {
    setImportRequestsInFlight((count) => count + 1);
    return request.finally(() => {
      if (mountedRef.current) {
        setImportRequestsInFlight((count) => count - 1);
      }
    });
  };

  const handleImportFile = (event: ChangeEvent<HTMLInputElement>): void => {
    const input = event.currentTarget;
    const file = input.files?.[0] ?? null;
    // Clear the picker so choosing the same file again starts a new review.
    input.value = "";
    // The picker is disabled while a file is read or an import is in
    // flight; a file that still arrives then is not sent.
    if (file === null || importBusy) {
      return;
    }
    const token = ++importTokenRef.current;
    if (file.size > MAX_STRATEGY_FILE_BYTES) {
      setImportState({
        kind: "failed",
        stage: "review",
        message: "The file is larger than a strategy file can be (16 MiB).",
      });
      return;
    }
    setImportState({ kind: "reading", fileName: file.name });
    readFileBytes(file)
      .then((bytes) => {
        // Cancelled while the file was read: nothing is sent.
        if (importTokenRef.current !== token) {
          return null;
        }
        return trackImportRequest(bundles.dryRun(bytes)).then((report) => ({
          bytes,
          report,
        }));
      })
      .then((reviewed) => {
        if (reviewed === null || importTokenRef.current !== token) {
          return;
        }
        setImportState({
          kind: "review",
          fileName: file.name,
          bytes: reviewed.bytes,
          report: reviewed.report,
        });
      })
      .catch((err: unknown) => {
        if (importTokenRef.current !== token) {
          return;
        }
        setImportState({ kind: "failed", stage: "review", message: errorText(err) });
      });
  };

  const handleConfirmImport = (): void => {
    if (importState.kind !== "review") {
      return;
    }
    const { fileName, bytes, report } = importState;
    const token = ++importTokenRef.current;
    setImportState({ kind: "saving", fileName, bytes, report });
    // The same bytes the review read, bound to the plan it showed.
    trackImportRequest(bundles.commit(bytes, report.plan_sha256))
      .then((result) => {
        if (importTokenRef.current !== token) {
          return;
        }
        setImportState({ kind: "saved", result });
      })
      .catch((err: unknown) => {
        if (importTokenRef.current !== token) {
          return;
        }
        setImportState({ kind: "failed", stage: "save", message: errorText(err) });
      })
      .finally(() => {
        // Whatever the answer, show what is saved on this computer now.
        if (mountedRef.current) {
          refreshRows();
        }
      });
  };

  const handleCancelImport = (): void => {
    if (importState.kind === "saving") {
      return;
    }
    importTokenRef.current += 1;
    setImportState({ kind: "idle" });
    const picker = importFileRef.current;
    if (picker !== null && !picker.disabled) {
      picker.focus();
    } else {
      // Disabled while the file is read or its review is in flight.
      focusPickerWhenEnabledRef.current = true;
    }
  };

  const clearQuery = (): void => {
    setQuery("");
  };

  const focusSearch = (): void => {
    searchRef.current?.focus();
  };

  /**
   * Library-scoped keyboard contract. The handler lives on the library
   * region, so it only sees keys typed while focus is inside the mounted
   * library: browser/editor shortcuts elsewhere are never intercepted.
   * Auto-repeat never re-fires an activation.
   */
  const handleLibraryKeyDown = (event: KeyboardEvent<HTMLElement>): void => {
    const chordOf = (key: string): boolean =>
      (event.ctrlKey || event.metaKey) &&
      !event.shiftKey &&
      (event.key === key || event.key === key.toUpperCase());

    // Control+Alt+S / Meta+Alt+S → focus the state filter. The chord is
    // claimed only when that control is actually rendered: with no toolbar
    // (loading, empty or failed list) the browser keeps its own shortcut.
    if (event.altKey && chordOf("s")) {
      if (!stateFilterRef.current) {
        return;
      }
      event.preventDefault();
      if (!event.repeat) {
        stateFilterRef.current.focus();
      }
      return;
    }
    // Control+F / Meta+F → focus search, again only when the search input
    // is rendered. Alt/Shift variants stay with the browser so unrelated
    // chords keep their native behavior.
    if (!event.altKey && chordOf("f")) {
      if (!searchRef.current) {
        return;
      }
      event.preventDefault();
      if (!event.repeat) {
        focusSearch();
      }
      return;
    }
    if (!event.altKey || !(event.ctrlKey || event.metaKey)) {
      return;
    }
    // Ctrl+Alt+C / Cmd+Alt+C opens Compare for the row whose Compare button
    // holds focus; when the library region itself holds focus, the first
    // filtered visible row's Compare opens.
    if (event.key !== "c" && event.key !== "C") {
      return;
    }
    event.preventDefault();
    if (event.repeat) {
      return;
    }
    const active = document.activeElement;
    if (
      active instanceof Element &&
      active.matches('button[data-testid="library-row-compare"]')
    ) {
      const revisionId =
        active
          .closest('li[data-testid="library-row"]')
          ?.getAttribute("data-revision-id") ?? null;
      setCompareRow(
        rows.find((row) => row.revision_id === revisionId) ?? null,
      );
      return;
    }
    if (active === event.currentTarget) {
      setCompareRow(filteredRows[0] ?? null);
    }
  };

  const searching = trimmedQuery !== "";
  const showInventory = phase === "ready" && rows.length > 0;

  return (
    <section
      className="kbot-strategy-library"
      role="region"
      aria-label="Saved strategy library"
      data-testid="saved-strategy-library"
      tabIndex={0}
      onKeyDown={handleLibraryKeyDown}
    >
      <header className="kbot-strategy-library__head">
        <div className="kbot-strategy-library__heading">
          <h2 className="kbot-strategy-library__title">
            Saved strategy library
          </h2>
          <p className="kbot-strategy-library__intro">
            Reopen a saved version to edit it, or choose Copy as new to start a separate draft.
          </p>
        </div>
        {onNewStrategy ? (
          <button
            type="button"
            data-testid="library-new-owned-strategy"
            className="kbot-strategy-library__new"
            onClick={handleNewStrategyClick}
          >
            New owned strategy
          </button>
        ) : null}
      </header>
      <div className="kbot-strategy-library__toolbar" data-testid="library-import">
        <div className="kbot-strategy-library__search">
          <label htmlFor={importInputId}>Import a strategy file</label>
          <input
            ref={importFileRef}
            id={importInputId}
            type="file"
            accept="application/json,.json"
            className="kbot-strategy-library__search-input"
            data-testid="library-import-file"
            aria-describedby={importHintId}
            disabled={importBusy}
            onChange={handleImportFile}
          />
        </div>
        <p className="kbot-strategy-library__count" id={importHintId}>
          {importState.kind === "idle" && importRequestsInFlight > 0
            ? "Krellbot is finishing the review you cancelled. You can choose a file once it is done."
            : "You review what a file adds before anything is saved."}
        </p>
      </div>
      {importState.kind === "reading" ||
      importState.kind === "review" ||
      importState.kind === "saving" ? (
        <StrategyFileReview
          state={importState}
          onConfirm={handleConfirmImport}
          onCancel={handleCancelImport}
        />
      ) : null}
      {importState.kind === "saved" || importState.kind === "failed" ? (
        <StrategyFileOutcome state={importState} listed={listedRevisionIds} />
      ) : null}
      {showInventory ? (
        <div className="kbot-strategy-library__toolbar kbot-strategy-library__filters">
          <div className="kbot-strategy-library__search">
            <input
              ref={searchRef}
              type="search"
              id="library-search"
              className="kbot-strategy-library__search-input"
              data-testid="library-search"
              aria-label="Search saved strategies"
              aria-keyshortcuts="Control+F Meta+F"
              placeholder="Search by name, ID, pair or timeframe"
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
              }}
              onKeyDown={(event) => {
                if (event.key === "Escape") {
                  event.preventDefault();
                  clearQuery();
                }
              }}
            />
            {searching ? (
              <button
                type="button"
                className="kbot-strategy-library__search-clear"
                data-testid="library-search-clear"
                aria-label="Clear search query"
                aria-keyshortcuts="Escape"
                onClick={clearQuery}
                onKeyDown={(event) => {
                  if (event.key === "Escape") {
                    event.preventDefault();
                    clearQuery();
                    // The Clear control unmounts with the query, so focus
                    // returns to the search input it serves.
                    focusSearch();
                  }
                }}
              >
                Clear search
              </button>
            ) : null}
          </div>
          <div className="kbot-strategy-library__search">
            <label htmlFor="library-state-filter">State</label>
            <select
              ref={stateFilterRef}
              id="library-state-filter"
              data-testid="library-state-filter"
              className="kbot-strategy-library__select kbot-strategy-library__search-input"
              aria-keyshortcuts="Control+Alt+S Meta+Alt+S"
              value={stateFilter}
              onChange={(event) => {
                setStateFilter(event.target.value as "all" | OwnedDraftSummary["state"]);
              }}
            >
              <option value="all">All states</option>
              <option value="draft">{summarizeDraftState("draft").label}</option>
              <option value="validated">{summarizeDraftState("validated").label}</option>
              <option value="deployed">{summarizeDraftState("deployed").label}</option>
              <option value="archived">{summarizeDraftState("archived").label}</option>
            </select>
          </div>
          <p
            className="kbot-strategy-library__count"
            data-testid="library-search-count"
            aria-live="polite"
          >
            {filteredRows.length} of {rows.length} saved {rows.length === 1 ? "revision" : "revisions"}
          </p>
        </div>
      ) : null}
      {phase === "loading" ? (
        <p
          className="kbot-strategy-library__loading"
          data-testid="library-loading"
        >
          Loading saved strategies…
        </p>
      ) : null}
      {phase === "error" ? (
        <p
          className="kbot-strategy-library__error"
          data-testid="library-error"
          role="alert"
        >
          No saved strategies to show: {error ?? "list request failed"}
        </p>
      ) : null}
      {phase === "ready" && rows.length === 0 ? (
        <p className="kbot-strategy-library__empty" data-testid="library-empty">
          No saved strategies yet. Save a draft in the editor to build your
          library.
        </p>
      ) : null}
      {showInventory && filteredRows.length === 0 ? (
        <p
          className="kbot-strategy-library__empty"
          data-testid="library-search-empty"
        >
          No saved strategies match “{query.trim()}”. Clear the search
          to see all {rows.length} saved revisions.
        </p>
      ) : null}
      {showInventory && filteredRows.length > 0
        ? groups.map((group) => (
            <section
              key={group.key}
              className="kbot-strategy-library__group"
              aria-label={"Strategy " + group.heading}
            >
              <div className="kbot-strategy-library__group-head">
                <h3 className="kbot-strategy-library__group-title">
                  {group.heading}
                </h3>
                <div className="kbot-strategy-library__row-actions">
                  <p className="kbot-strategy-library__group-count">
                    {group.revisions.length === 1
                      ? "1 revision"
                      : group.revisions.length + " revisions"}
                  </p>
                  {isExportable(group) ? (
                    <button
                      type="button"
                      className="kbot-strategy-library__btn"
                      data-testid="library-export-strategy"
                      aria-label={`Export strategy ${group.key} to a file`}
                      aria-busy={exportingId === group.key || undefined}
                      disabled={exportingId !== null}
                      onClick={() => {
                        handleExport(group.key);
                      }}
                    >
                      {exportingId === group.key ? "Exporting…" : "Export"}
                    </button>
                  ) : null}
                </div>
              </div>
              <ul className="kbot-strategy-library__list">
                {group.revisions.map((row) => {
                  const state = summarizeDraftState(row.state);
                  const copying = copyingRevisions.includes(row.revision_id);
                  return (
                    <li
                      key={row.revision_id}
                      className="kbot-strategy-library__row"
                      data-testid="library-row"
                      data-revision-id={row.revision_id}
                      aria-busy={
                        reopeningRevision === row.revision_id || undefined
                      }
                    >
                      <div className="kbot-strategy-library__row-main">
                        <p className="kbot-strategy-library__row-title">
                          {rowTitle(row)}
                        </p>
                        <p className="kbot-strategy-library__row-meta">
                          <span className="kbot-strategy-library__meta-item">
                            {displayValue(row.pair, "(no pair)")}
                          </span>
                          <span
                            className="kbot-strategy-library__meta-sep"
                            aria-hidden="true"
                          >
                            ·
                          </span>
                          <span className="kbot-strategy-library__meta-item">
                            {displayValue(row.timeframe, "(no timeframe)")}
                          </span>
                        </p>
                        <p
                          className="kbot-strategy-library__row-identity"
                          title={"Revision " + row.revision_id + " saved " + row.created_at}
                        >
                          <span
                            className="kbot-strategy-library__state"
                            data-state={row.state}
                          >
                            {state.label}
                          </span>
                          {isAgentOrigin(row.origin) ? (
                            <span
                              className="kbot-strategy-library__origin"
                              data-testid="library-row-agent-origin"
                              title={row.origin}
                            >
                              Drafted by agent
                            </span>
                          ) : null}
                          <span className="kbot-strategy-library__identity-item">
                            {row.strategy_id || row.id || "(unknown strategy)"}
                          </span>
                          <span className="kbot-strategy-library__identity-item">
                            {row.revision_id}
                          </span>
                          <span className="kbot-strategy-library__identity-item">
                            {row.created_at || "(unknown date)"}
                          </span>
                        </p>
                      </div>
                      <div className="kbot-strategy-library__row-actions">
                        <button
                          type="button"
                          className="kbot-strategy-library__reopen"
                          onClick={() => {
                            handleReopen(row);
                          }}
                          disabled={openingRevision !== null}
                        >
                          Reopen
                        </button>
                        <button
                          type="button"
                          className="kbot-strategy-library__compare"
                          data-testid="library-row-compare"
                          aria-label={`Compare revisions of ${row.label || row.strategy_id || row.id || "(untitled)"}`}
                          aria-keyshortcuts="Control+Alt+C Meta+Alt+C"
                          onClick={() => {
                            setCompareRow(row);
                          }}
                        >
                          Compare
                        </button>
                        {onCopyAsNew ? (
                          <button
                            type="button"
                            className="kbot-strategy-library__copy"
                            data-testid="library-copy-as-new"
                            onClick={() => {
                              handleCopyAsNew(row);
                            }}
                            disabled={
                              openingRevision !== null &&
                              (reopeningRevision !== null || copying)
                            }
                            aria-busy={copying || undefined}
                          >
                            {copying ? "Copying as new…" : "Copy as new"}
                          </button>
                        ) : null}
                      </div>
                      {onCopyAsNew ? (
                        <span
                          className="kbot-strategy-library__row-busy-status"
                          aria-live="polite"
                        >
                          {copying ? "Copying as new…" : ""}
                        </span>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            </section>
          ))
        : null}
      {compareRow !== null && phase === "ready" ? (
        <RevisionCompare
          // The revision that opened the surface owns it: a Compare click
          // on a different revision replaces the instance (fresh
          // parent/child or parentless defaults, old results/error/loading
          // discarded, pending reads retired by the unmount cleanup), while
          // the same revision keeps the user's manual picks across rerenders
          // that merely create new row object identities.
          key={compareRow.revision_id}
          client={client}
          rows={rows}
          row={compareRow}
          onClose={() => {
            setCompareRow(null);
          }}
        />
      ) : null}
      {reopenError !== null ? (
        <p
          className="kbot-strategy-library__error"
          role="alert"
          data-testid="library-reopen-error"
        >
          Reopen failed: {reopenError}
        </p>
      ) : null}
      {copyError !== null ? (
        <p
          className="kbot-strategy-library__error"
          role="alert"
          data-testid="library-copy-error"
        >
          Copy as new failed: {copyError}
        </p>
      ) : null}
      {exportError !== null ? (
        <p
          className="kbot-strategy-library__error"
          role="alert"
          data-testid="library-export-error"
        >
          Export failed: {exportError}
        </p>
      ) : null}
    </section>
  );
}

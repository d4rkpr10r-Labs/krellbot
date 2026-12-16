import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type JSX,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { createPortal } from "react-dom";
import "./JobsDrawer.signal.css";
import { JobsDrawerCsvExport } from "../features/studio/JobsDrawerCsvExport";
import { getCsrf } from "../session";
import { summarizeJobsKind } from "./jobsKindLabel";

export type JobRow = {
  id: string;
  kind: string;
  state: string;
};

export type JobsClient = {
  list(): Promise<JobRow[]>;
};

const LOADING_TEXT = "Loading jobs…";
const EMPTY_TITLE = "No jobs";
const EMPTY_TEXT = "No jobs yet.";
const LIST_ERROR_TEXT = "Could not load jobs — check the workstation is running.";
const BLOCKED_TEXT = "Jobs blocked — local-only preview.";
const RETRY_TEXT = "Retry";

/** Bounded periodic refresh while the drawer is open (#98). */
const JOBS_REFRESH_INTERVAL_MS = 2000;

/**
 * A read the local loopback API refuses (HTTP 403) is a blocked read, not a
 * generic load failure: the workstation is running but this surface is
 * local-only. Every other failure keeps the "check the workstation" copy.
 */
function isBlockedRead(message: string): boolean {
  return /\b403\b|forbidden|blocked/i.test(message);
}

function failureMessage(err: unknown): string {
  return err instanceof Error ? err.message : "the request failed";
}

async function listJobs(): Promise<JobRow[]> {
  const response = await fetch("/api/v1/jobs", {
    method: "GET",
    credentials: "include",
    headers: { "X-Krellbot-CSRF": getCsrf() },
  });
  if (!response.ok) {
    throw new Error(`jobs failed: ${response.status}`);
  }
  const body: unknown = await response.json();
  if (body === null || typeof body !== "object") {
    throw new Error("jobs response is not an object");
  }
  const jobs = (body as { jobs?: unknown }).jobs;
  if (!Array.isArray(jobs)) {
    throw new Error("jobs response has no jobs array");
  }
  return jobs.map((row) => {
    if (row === null || typeof row !== "object") {
      throw new Error("jobs response has a malformed row");
    }
    const item = row as { id?: unknown; kind?: unknown; state?: unknown };
    if (
      !isNonemptyString(item.id) ||
      !isNonemptyString(item.kind) ||
      !isNonemptyString(item.state)
    ) {
      throw new Error("jobs response has a malformed row");
    }
    return { id: item.id, kind: item.kind, state: item.state };
  });
}

function isNonemptyString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

export type JobsDrawerProps = {
  client?: JobsClient;
  onOpenResult?: (jobId: string) => void;
  onOpenResearch?: () => void;
};

export function JobsDrawer({ client, onOpenResult, onOpenResearch }: JobsDrawerProps = {}): JSX.Element {
  const [open, setOpen] = useState(false);
  const [jobs, setJobs] = useState<JobRow[] | null>(null);
  const [error, setError] = useState<{ blocked: boolean; detail: string } | null>(null);
  const requestIdRef = useRef(0);
  const readInFlightRef = useRef(false);
  const mountedRef = useRef(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  /**
   * Reads are sequenced at start and only the newest read may apply its
   * result, so a late resolution of an abandoned read (closed drawer,
   * unmounted drawer, replaced client, superseded request) is discarded.
   * A "replace" read (open, manual Refresh, Retry) clears the visible rows
   * first; a background refresh keeps the current rows until a fresh
   * snapshot lands so the list never flashes empty between reads.
   */
  const startRead = useCallback(
    (mode: "replace" | "background"): void => {
      const requestId = ++requestIdRef.current;
      readInFlightRef.current = true;
      if (mode === "replace") {
        setJobs(null);
        setError(null);
      }
      const list = client?.list ?? listJobs;
      void list()
        .then(
          (rows) => {
            if (!mountedRef.current || requestId !== requestIdRef.current) {
              return;
            }
            setJobs(rows);
            setError(null);
          },
          (err: unknown) => {
            if (!mountedRef.current || requestId !== requestIdRef.current) {
              return;
            }
            const detail = failureMessage(err);
            setJobs(null);
            setError({ blocked: isBlockedRead(detail), detail });
          },
        )
        .then(() => {
          if (requestId === requestIdRef.current) {
            readInFlightRef.current = false;
          }
        });
    },
    [client],
  );

  const load = useCallback((): void => {
    startRead("replace");
  }, [startRead]);

  const startReadRef = useRef(startRead);
  useEffect(() => {
    startReadRef.current = startRead;
  }, [startRead]);

  const close = useCallback((): void => {
    requestIdRef.current += 1;
    setJobs(null);
    setError(null);
    setOpen(false);
  }, []);

  /**
   * Closing the dialog (visible Close button or Escape) also returns real
   * DOM focus to the Jobs trigger so keyboard users are not dropped to the
   * body after the dialog unmounts.
   */
  const closeAndRefocusTrigger = useCallback((): void => {
    close();
    triggerRef.current?.focus();
  }, [close]);

  /**
   * Escape dismisses the open dialog through the normal close path. The
   * handler lives on this component's own elements (trigger + dialog), so
   * Escape owned by any other overlay or surface is never intercepted, and
   * only an ordinary unmodified, non-composing, not-yet-prevented Escape is
   * claimed.
   */
  const onKeyDown = useCallback(
    (event: ReactKeyboardEvent<HTMLElement>): void => {
      if (!open || event.key !== "Escape" || event.defaultPrevented) {
        return;
      }
      const native = event.nativeEvent;
      if (
        native.isComposing ||
        native.keyCode === 229 ||
        native.ctrlKey ||
        native.altKey ||
        native.metaKey ||
        native.shiftKey
      ) {
        return;
      }
      event.preventDefault();
      closeAndRefocusTrigger();
    },
    [open, closeAndRefocusTrigger],
  );

  useEffect(() => {
    if (!open) {
      return;
    }
    load();
  }, [open, load]);

  // While the drawer stays open, follow the jobs list on a bounded cadence
  // so a running job reaches its terminal state without a manual reload.
  // The timer only reads, and never starts a read while one is in flight.
  useEffect(() => {
    if (!open) {
      return;
    }
    const timer = window.setInterval(() => {
      if (readInFlightRef.current) {
        return;
      }
      startReadRef.current("background");
    }, JOBS_REFRESH_INTERVAL_MS);
    return () => {
      window.clearInterval(timer);
    };
  }, [open]);

  return (
    <div className="kbot-shell__jobs-root">
      <button
        type="button"
        ref={triggerRef}
        className="kbot-jobs__trigger"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls="kbot-jobs-drawer"
        onKeyDown={onKeyDown}
        onClick={() => {
          if (open) {
            return;
          }
          requestIdRef.current += 1;
          setJobs(null);
          setError(null);
          setOpen(true);
        }}
      >
        Jobs
      </button>
      {/* The drawer is portaled to <body> (M41.3): the brand bar's
          backdrop-filter makes it the containing block for fixed children,
          which squeezed the drawer into a 56px sliver. Its own root class
          keeps the scoped Signal styles. */}
      {open && typeof document !== "undefined" ? createPortal(
        <div className="kbot-shell__jobs-root kbot-jobs__portal">
          <div
            id="kbot-jobs-drawer"
            className="kbot-jobs__scrim"
            role="dialog"
            aria-modal="true"
            aria-label="Jobs"
            onClick={(event) => {
              if (event.target === event.currentTarget) closeAndRefocusTrigger();
            }}
            onKeyDown={(event) => {
              onKeyDown(event);
              if (event.key !== "Tab" || event.defaultPrevented || event.ctrlKey ||
                  event.altKey || event.metaKey || event.nativeEvent.isComposing) return;
              // The job list can change while open, so read the boundaries
              // at the time of the keypress, including the current retry row.
              const items = event.currentTarget.querySelectorAll<HTMLElement>(
                'button:enabled, [tabindex="0"]',
              );
              const first = items[0];
              const last = items[items.length - 1];
              if (event.target === (event.shiftKey ? first : last)) {
                event.preventDefault();
                (event.shiftKey ? last : first)?.focus();
              }
            }}
          >
            <div className="kbot-jobs__dialog" data-testid="kbot-jobs-dialog">
              <div className="kbot-jobs__head">
                <h2 className="kbot-jobs__title">Jobs</h2>
                <button
                  type="button"
                  className="kbot-jobs__close"
                  aria-label="Close jobs drawer"
                  autoFocus
                  onClick={closeAndRefocusTrigger}
                >
                  Close
                </button>
              </div>
              <div className="kbot-jobs__toolbar">
                <button
                  type="button"
                  className="kbot-jobs__refresh"
                  data-testid="jobs-refresh"
                  onClick={load}
                >
                  Refresh jobs
                </button>
                <JobsDrawerCsvExport jobs={jobs ?? []} />
              </div>
              {error ? (
                <div className="kbot-jobs__row-result" role="alert" data-testid="jobs-error">
                  <p className="kbot-jobs__row-result-text">
                    {error.blocked ? BLOCKED_TEXT : LIST_ERROR_TEXT}
                  </p>
                  <p className="kbot-jobs__row-result-detail">{error.detail}</p>
                  <button type="button" className="kbot-jobs__retry" onClick={load}>
                    {RETRY_TEXT}
                  </button>
                </div>
              ) : null}
              {jobs === null && !error ? (
                <p className="kbot-jobs__loading" role="status" data-testid="jobs-loading">
                  {LOADING_TEXT}
                </p>
              ) : null}
              {jobs !== null && !error ? (
                jobs.length === 0 ? (
                  <div className="kbot-jobs__empty" data-testid="jobs-empty">
                    <p className="kbot-jobs__empty-title">{EMPTY_TITLE}</p>
                    <p className="kbot-jobs__empty-detail">
                      {onOpenResearch ? "Start a backtest in Research. You can track its progress here and open the result when it’s ready." : EMPTY_TEXT}
                    </p>
                    {onOpenResearch && (
                      <button type="button" onClick={() => {
                        closeAndRefocusTrigger();
                        onOpenResearch();
                      }}>
                        Open Research
                      </button>
                    )}
                  </div>
                ) : (
                  <ul className="kbot-jobs__list">
                    {jobs.map((job) => (
                      <li
                        key={job.id}
                        className="kbot-jobs__row"
                        data-testid="job-row"
                        tabIndex={0}
                        role={onOpenResult && job.kind === "research.backtest" && job.state === "succeeded" ? "button" : undefined}
                        aria-label={onOpenResult && job.kind === "research.backtest" && job.state === "succeeded" ? `Open research result ${job.id}` : undefined}
                        onClick={() => {
                          if (onOpenResult && job.kind === "research.backtest" && job.state === "succeeded") {
                            closeAndRefocusTrigger();
                            onOpenResult(job.id);
                          }
                        }}
                        onKeyDown={(event) => {
                          if (event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) {
                            event.preventDefault();
                            event.currentTarget.click();
                          }
                        }}
                      >
                        <span className="kbot-jobs__id">{job.id}</span>{" "}
                        <span className="kbot-jobs__kind">
                          {summarizeJobsKind(job.kind).label}
                        </span>{" "}
                        <span className="kbot-jobs__state">({job.state})</span>
                      </li>
                    ))}
                  </ul>
                )
              ) : null}
            </div>
          </div>
        </div>,
        document.body,
      ) : null}
    </div>
  );
}

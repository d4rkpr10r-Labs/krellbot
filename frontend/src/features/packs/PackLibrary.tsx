import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type JSX,
} from "react";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import type {
  PackEvidenceRecord,
  PackLibraryClient,
  PackRow,
  RefundResult,
} from "./client";
import { PackLibraryHttpError } from "./client";
import { PackBillingForms } from "./PackBillingForms";
import { PackEvidencePanel } from "./PackEvidencePanel";
import "./PackLibrary.signal.css";

export type {
  ActivationRedeemResult,
  ActivationRedeemStatus,
  PackLibraryClient,
  PackRow,
  RefundResult,
  RefundStatus,
} from "./client";

export type PackLibraryProps = {
  /** Library client; refund form appears when billing forms are shown and ``requestRefund`` is present. */
  client: PackLibraryClient & {
    requestRefund?(sku: string): Promise<RefundResult>;
    /** Evidence read for a row's Advanced "Evidence" disclosure; rows show none without it. */
    getPackEvidence?(pack_id: string): Promise<PackEvidenceRecord>;
  };
  /**
   * Show inline activation redeem and refund forms inside PackLibrary.
   * Defaults to ``false`` because billing forms live under Settings → Trust & billing.
   */
  showBillingForms?: boolean;
};

const BUCKET_LABELS: Record<PackRow["bucket"], string> = {
  deployed: "Deployed",
  configured: "Configured",
  installed: "Installed",
  // No worker fetches these files; the label must not imply a download is running.
  download_pending: "Not downloaded",
  purchased: "Purchased",
};

const ALL_BUCKETS = "all";

const COPY_FEEDBACK_MS = 2000;

function bucketLabel(bucket: PackRow["bucket"]): string {
  return BUCKET_LABELS[bucket] ?? bucket;
}

function failureMessage(err: unknown): string {
  if (err instanceof PackLibraryHttpError) {
    return `Pack library failed (HTTP ${err.status})`;
  }
  return "Pack library failed";
}

/**
 * Local, read-only view query over the already-loaded records. Matches the
 * real pack_id, version and permission strings; never fetches or mutates.
 */
function rowMatchesQuery(row: PackRow, query: string): boolean {
  if (query === "") {
    return true;
  }
  const haystacks = [row.pack_id];
  if (row.version !== null) {
    haystacks.push(row.version);
  }
  haystacks.push(...row.permissions);
  return haystacks.some((value) => value.toLowerCase().includes(query));
}

export function PackLibrary({
  client,
  showBillingForms = false,
}: PackLibraryProps): JSX.Element {
  const [rows, setRows] = useState<PackRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [copyErrorId, setCopyErrorId] = useState<string | null>(null);
  const copySeq = useRef(0);
  const [query, setQuery] = useState("");
  const [bucketFilter, setBucketFilter] = useState<string>(ALL_BUCKETS);
  // Bumped by Refresh so each row's evidence panel drops a record read before it.
  const [evidenceEpoch, setEvidenceEpoch] = useState(0);
  const requestSeq = useRef(0);
  const copyTimer = useRef<number | null>(null);

  useEffect(() => {
    const seq = (requestSeq.current += 1);
    let cancelled = false;
    client
      .listInstalled()
      .then((next) => {
        if (cancelled || seq !== requestSeq.current) return;
        setRows(next);
        setError(null);
      })
      .catch((err: unknown) => {
        if (cancelled || seq !== requestSeq.current) return;
        // Truthful failure: the refusal is surfaced, never masked as an
        // empty library, and there is no automatic retry.
        setError(failureMessage(err));
      });
    return () => {
      cancelled = true;
    };
  }, [client]);

  useEffect(() => {
    return () => {
      copySeq.current += 1;
      if (copyTimer.current !== null) {
        window.clearTimeout(copyTimer.current);
      }
    };
  }, []);

  const handleRefresh = useCallback((): void => {
    const seq = (requestSeq.current += 1);
    setRefreshing(true);
    setError(null);
    setEvidenceEpoch((epoch) => epoch + 1);
    client
      .listInstalled()
      .then((next) => {
        if (seq !== requestSeq.current) return;
        setRows(next);
        setError(null);
      })
      .catch((err: unknown) => {
        if (seq !== requestSeq.current) return;
        setError(failureMessage(err));
      })
      .finally(() => {
        if (seq === requestSeq.current) {
          setRefreshing(false);
        }
      });
  }, [client]);

  const refreshLibraryAfterBilling = useCallback((): void => {
    handleRefresh();
  }, [handleRefresh]);

  const handleCopy = useCallback((pack_id: string): void => {
    const seq = (copySeq.current += 1);
    if (copyTimer.current !== null) {
      window.clearTimeout(copyTimer.current);
      copyTimer.current = null;
    }
    setCopiedId(null);
    setCopyErrorId(null);
    const fail = (): void => {
      if (seq === copySeq.current) setCopyErrorId(pack_id);
    };
    const settle = (): void => {
      if (seq !== copySeq.current) return;
      setCopiedId(pack_id);
      copyTimer.current = window.setTimeout(() => {
        if (seq !== copySeq.current) return;
        setCopiedId(null);
        copyTimer.current = null;
      }, COPY_FEEDBACK_MS);
    };
    try {
      const clipboard = navigator.clipboard;
      if (!clipboard || typeof clipboard.writeText !== "function") {
        fail();
        return;
      }
      void clipboard.writeText(pack_id).then(settle, fail);
    } catch {
      fail();
    }
  }, []);

  // Buckets offered for filtering are only those the loaded records actually
  // report; the control never promises products the server did not send. The
  // one exception is the operator's own selection: when a refresh drops that
  // bucket from the inventory, it stays represented as an explicit option so
  // the control keeps showing the filter that is truthfully applied (0 of N)
  // instead of silently snapping to "all". It re-merges without duplication
  // once the bucket returns.
  const buckets = useMemo(() => {
    const seen = new Set<PackRow["bucket"]>();
    if (rows !== null) {
      for (const row of rows) {
        seen.add(row.bucket);
      }
    }
    if (bucketFilter !== ALL_BUCKETS && !seen.has(bucketFilter as PackRow["bucket"])) {
      seen.add(bucketFilter as PackRow["bucket"]);
    }
    return [...seen];
  }, [rows, bucketFilter]);

  const visibleRows = useMemo(() => {
    if (rows === null) {
      return [] as PackRow[];
    }
    const q = query.trim().toLowerCase();
    return rows.filter(
      (row) =>
        (bucketFilter === ALL_BUCKETS || row.bucket === bucketFilter) &&
        rowMatchesQuery(row, q),
    );
  }, [rows, query, bucketFilter]);

  const filtersActive = query.trim() !== "" || bucketFilter !== ALL_BUCKETS;

  const handleClearFilters = useCallback((): void => {
    setQuery("");
    setBucketFilter(ALL_BUCKETS);
  }, []);

  const loadEvidence = useMemo(() => {
    const getPackEvidence = client.getPackEvidence;
    return getPackEvidence === undefined
      ? null
      : (pack_id: string): Promise<PackEvidenceRecord> => getPackEvidence.call(client, pack_id);
  }, [client]);

  return (
    <section
      className="kbot-pack-library"
      role="region"
      aria-label="Pack library"
      data-testid="pack-library-panel"
    >
      <header className="kbot-pack-library__head">
        <h2 className="kbot-pack-library__title">Pack library</h2>
        <button
          type="button"
          className="kbot-pack-library__refresh"
          data-testid="pack-library-refresh"
          disabled={refreshing}
          aria-disabled={refreshing}
          aria-busy={refreshing}
          onClick={handleRefresh}
        >
          {refreshing ? "Refreshing…" : "Refresh"}
        </button>
        {/* Visually hidden polite status: mirrors the in-flight `refreshing`
            truth the button already carries, so AT hears the read in flight. */}
        <p
          data-testid="pack-library-refresh-status"
          role="status"
          aria-live="polite"
          className="kbot-pack-library__refresh-status"
          style={{
            position: "absolute",
            width: 1,
            height: 1,
            padding: 0,
            overflow: "hidden",
            clip: "rect(0 0 0 0)",
            whiteSpace: "nowrap",
          }}
        >
          {refreshing ? "Reading installed packs…" : ""}
        </p>
      </header>

      {showBillingForms ? (
        <PackBillingForms
          client={client}
          onUpdated={refreshLibraryAfterBilling}
        />
      ) : null}

      {rows !== null && rows.length > 0 ? (
        <div className="kbot-pack-library__toolbar">
          <label className="kbot-pack-library__search-label" htmlFor="pack-library-search">
            <span className="kbot-pack-library__search-caption">Search packs</span>
            <input
              id="pack-library-search"
              type="search"
              className="kbot-pack-library__search"
              data-testid="pack-library-search"
              placeholder="pack_id, version or permission"
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
              }}
            />
          </label>
          <label className="kbot-pack-library__bucket-label" htmlFor="pack-library-bucket">
            <span className="kbot-pack-library__bucket-caption">Filter by bucket</span>
            <select
              id="pack-library-bucket"
              className="kbot-pack-library__bucket-select"
              data-testid="pack-library-bucket-select"
              value={bucketFilter}
              onChange={(event) => {
                setBucketFilter(event.target.value);
              }}
            >
              <option value={ALL_BUCKETS}>All buckets</option>
              {buckets.map((bucket) => (
                <option key={bucket} value={bucket}>
                  {bucket}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="kbot-pack-library__clear"
            data-testid="pack-library-clear-filters"
            disabled={!filtersActive}
            aria-disabled={!filtersActive}
            onClick={handleClearFilters}
          >
            Clear search &amp; filter
          </button>
          <p
            className="kbot-pack-library__count"
            data-testid="pack-library-count"
            aria-live="polite"
          >
            {visibleRows.length} of {rows.length} packs shown
          </p>
        </div>
      ) : null}

      <div className="kbot-pack-library__body">
        {rows === null && error === null ? (
          <p className="kbot-pack-library__loading" data-testid="pack-library-loading">
            Loading…
          </p>
        ) : rows === null ? (
          <p className="kbot-pack-library__failed" data-testid="pack-library-failed">
            Pack list unavailable. Choose Refresh to try again.
          </p>
        ) : rows.length === 0 ? (
          <p className="kbot-pack-library__empty" data-testid="pack-library-empty">
            No packs. Install from the catalogue above or redeem an activation.
          </p>
        ) : visibleRows.length === 0 ? (
          <p
            className="kbot-pack-library__no-matches"
            role="status"
            data-testid="pack-library-no-matches"
          >
            No packs match the current search or bucket filter.
          </p>
        ) : (
          <ul className="kbot-pack-library__list" data-testid="pack-library-list">
            {visibleRows.map((row) => (
              <PackRowItem
                key={row.pack_id}
                row={row}
                copied={copiedId === row.pack_id}
                copyFailed={copyErrorId === row.pack_id}
                onCopy={() => {
                  handleCopy(row.pack_id);
                }}
                loadEvidence={loadEvidence}
                evidenceEpoch={evidenceEpoch}
              />
            ))}
          </ul>
        )}
        {error !== null ? (
          <p
            className="kbot-pack-library__error"
            role="alert"
            data-testid="pack-library-error"
          >
            {error}
          </p>
        ) : null}
      </div>
    </section>
  );
}

type PackRowItemProps = {
  row: PackRow;
  copied: boolean;
  copyFailed: boolean;
  onCopy: () => void;
  /** Reads the row's evidence record; `null` shows no evidence disclosure. */
  loadEvidence: ((pack_id: string) => Promise<PackEvidenceRecord>) | null;
  /** The library's refresh count; a change resets the row's evidence panel. */
  evidenceEpoch: number;
};

/**
 * Scroll whatever scrolls (the list, then the page) so `element` is back at
 * viewport `top`. Opening a row's evidence lifts the list's height cap, which
 * resets the list's own scroll; without this the clicked row jumps by that
 * much, often off screen.
 */
function restoreViewportTop(element: HTMLElement, top: number): void {
  let node: HTMLElement | null = element.parentElement;
  while (node !== null) {
    const delta = element.getBoundingClientRect().top - top;
    if (Math.abs(delta) < 1) {
      return;
    }
    if (isScroller(node)) {
      node.scrollTop += delta;
    }
    node = node.parentElement;
  }
  const delta = element.getBoundingClientRect().top - top;
  if (Math.abs(delta) >= 1) {
    window.scrollBy(0, delta);
  }
}

/** An element that scrolls its own content vertically right now. */
function isScroller(node: HTMLElement): boolean {
  const overflowY = window.getComputedStyle(node).overflowY;
  return (overflowY === "auto" || overflowY === "scroll") && node.scrollHeight > node.clientHeight;
}

/** True when a scrolling ancestor's visible box cuts `element` off, even in part. */
function clippedByScroller(element: HTMLElement): boolean {
  const rect = element.getBoundingClientRect();
  for (let node = element.parentElement; node !== null; node = node.parentElement) {
    if (!isScroller(node)) {
      continue;
    }
    const visibleTop = node.getBoundingClientRect().top + node.clientTop;
    if (rect.top < visibleTop || rect.bottom > visibleTop + node.clientHeight) {
      return true;
    }
  }
  return false;
}

/**
 * Keep an evidence toggle where it was clicked once the disclosure has opened
 * or closed. Closing the last open row caps the list again, and the clicked
 * point can then lie outside the list's visible box: only then is the toggle
 * scrolled into view, the least distance.
 */
function keepToggleInPlace(toggle: HTMLElement): void {
  const top = toggle.getBoundingClientRect().top;
  const afterLayout =
    typeof window.requestAnimationFrame === "function"
      ? (callback: () => void) => window.requestAnimationFrame(callback)
      : (callback: () => void) => window.setTimeout(callback, 0);
  afterLayout(() => {
    // The row went away between the click and this frame: nothing to keep in place.
    if (!toggle.isConnected) {
      return;
    }
    restoreViewportTop(toggle, top);
    if (clippedByScroller(toggle) && typeof toggle.scrollIntoView === "function") {
      toggle.scrollIntoView({ block: "nearest" });
    }
  });
}

function PackRowItem({
  row,
  copied,
  copyFailed,
  onCopy,
  loadEvidence,
  evidenceEpoch,
}: PackRowItemProps): JSX.Element {
  const copyErrorId = useId();
  const priorRevision =
    row.rollback_ref !== null ? row.rollback_ref.prior_revision_id : "—";
  // Screen-reader summary of the whole row, so AT hears one concise label
  // on the listitem instead of tabbing the bucket, id, copy and dl children.
  const rowSummary = `Pack ${row.pack_id}, bucket ${bucketLabel(row.bucket)}, version ${
    row.version ?? "unspecified"
  }, permissions ${
    row.permissions.length > 0 ? row.permissions.join(", ") : "none"
  }, prior revision ${priorRevision}`;
  return (
    <li
      className="kbot-pack-library__row"
      data-testid={`pack-library-row-${row.pack_id}`}
      aria-label={rowSummary}
    >
      <div className="kbot-pack-library__row-head">
        <span
          className={`kbot-pack-library__bucket kbot-pack-library__bucket--${row.bucket}`}
          data-testid={`pack-library-bucket-${row.pack_id}`}
        >
          {row.bucket} <span className="kbot-pack-library__bucket-label">({bucketLabel(row.bucket)})</span>
        </span>
        <span className="kbot-pack-library__id" data-testid={`pack-library-id-${row.pack_id}`}>
          {row.pack_id}
        </span>
        <button
          type="button"
          className="kbot-pack-library__row-copy"
          data-testid={`pack-library-copy-${row.pack_id}`}
          aria-label={`Copy pack_id ${row.pack_id}`}
          aria-describedby={copyFailed ? copyErrorId : undefined}
          title="Copy pack_id"
          onClick={onCopy}
        >
          <span
            className="kbot-pack-library__copy-feedback"
            data-testid={`pack-library-copy-feedback-${row.pack_id}`}
          >
            {copied ? "Copied" : "Copy"}
          </span>
        </button>
      </div>
      {copyFailed ? (
        <p id={copyErrorId} className="kbot-pack-library__error" role="alert">
          Could not copy pack_id {row.pack_id}. Clipboard access is unavailable or denied. Try Copy again.
        </p>
      ) : null}
      <dl className="kbot-pack-library__row-meta">
        <div className="kbot-pack-library__meta">
          <dt className="kbot-pack-library__meta-term">Version</dt>
          <dd
            className="kbot-pack-library__meta-value kbot-pack-library__version"
            data-testid={`pack-library-version-${row.pack_id}`}
          >
            {row.version ?? "—"}
          </dd>
        </div>
        <div className="kbot-pack-library__meta kbot-pack-library__meta--wide">
          <dt className="kbot-pack-library__meta-term">Permissions</dt>
          <dd
            className="kbot-pack-library__meta-value kbot-pack-library__permissions"
            data-testid={`pack-library-permissions-${row.pack_id}`}
          >
            {row.permissions.length > 0 ? row.permissions.join(", ") : "no permissions"}
          </dd>
        </div>
        <div className="kbot-pack-library__meta kbot-pack-library__meta--wide">
          <dt className="kbot-pack-library__meta-term">Prior revision</dt>
          <dd
            className="kbot-pack-library__meta-value kbot-pack-library__rollback-ref"
            data-testid={`pack-library-rollback-ref-${row.pack_id}`}
          >
            {priorRevision}
          </dd>
        </div>
      </dl>
      {loadEvidence !== null ? (
        // Advanced: a row's evidence stays collapsed and reads nothing until asked.
        // The wrapper only watches its toggle's clicks (capture) to keep the row in place.
        <div
          className="kbot-pack-library__evidence-slot"
          onClickCapture={(event) => {
            const toggle = (event.target as Element).closest(
              `[data-testid="pack-evidence-disclosure-${row.pack_id}-toggle"]`,
            );
            if (toggle instanceof HTMLElement) {
              keepToggleInPlace(toggle);
            }
          }}
        >
          <DisclosureSection
            bare
            title={`Evidence for ${row.pack_id}`}
            summary="Simulated results recorded for this pack, not market performance"
            badge="Advanced"
            badgeTone="advanced"
            className="kbot-pack-library__evidence"
            data-testid={`pack-evidence-disclosure-${row.pack_id}`}
          >
            <PackEvidencePanel
              packId={row.pack_id}
              loadEvidence={loadEvidence}
              refreshToken={evidenceEpoch}
            />
          </DisclosureSection>
        </div>
      ) : null}
    </li>
  );
}

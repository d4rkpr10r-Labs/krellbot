import { SpotRecorder } from "./SpotRecorder";
import { useEffect, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { readJson, SessionEnded } from "../markets/client";

type Level = [string, string];
type Book = {
  schema_version: string;
  venue: string;
  pair: string;
  status: string;
  observed_ms: number;
  asks: Level[];
  bids: Level[];
  source_sequence: string | null;
  max_levels_per_side: number;
  truncated: boolean;
  payload_sha256: string;
};

function levels(rows: Level[]) {
  return (
    Array.isArray(rows) &&
    rows.length > 0 &&
    rows.length <= 50 &&
    rows.every(
      (level) =>
        Array.isArray(level) &&
        level.length === 2 &&
        level.every((value) => typeof value === "string" && /^\d{1,12}(?:\.\d{1,18})?$/.test(value)),
    )
  );
}

// Codes only from the workstation. Each names what happened without provider text.
const GAPS = new Map([
  ["provider_unavailable", "Depth unavailable. The exchange did not send a book. Check the pair or try again later."],
  ["invalid_book", "Depth unavailable. The exchange sent a book that failed the checks."],
]);

function Depth({ label, rows }: { label: string; rows: Level[] }) {
  return (
    <div>
      <strong>
        {label} · {rows.length} {rows.length === 1 ? "level" : "levels"}
      </strong>
      <ol>
        {rows.map(([price, size]) => (
          <li key={price}>
            {size} at {price}
          </li>
        ))}
      </ol>
    </div>
  );
}

export function SpotBooks() {
  const [open, setOpen] = useState(false);
  return (
    <details className="kbot-paper-runs__export-details" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Spot order books</summary>
      {open && <SpotBookPreview />}
    </details>
  );
}

function SpotBookPreview() {
  const [venue, setVenue] = useState("kraken");
  const [pair, setPair] = useState("XXBTZUSD");
  const [book, setBook] = useState<Book | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  function clear() {
    setBook(null);
    setError("");
  }
  async function read() {
    // The button stays focusable while busy, so a repeated press must not send a second read.
    if (busy) return;
    clear();
    setBusy(true);
    const controller = new AbortController();
    active.current = controller;
    const url = "/api/v1/paper/spot-book?" + new URLSearchParams({ venue, pair });
    try {
      const row = await readJson<Book & { gap?: string }>(url, controller.signal);
      if (controller.signal.aborted) return;
      const gap =
        row.schema_version === "1" && row.status === "gap" && row.venue === venue && row.pair === pair
          ? GAPS.get(String(row.gap))
          : undefined;
      if (gap !== undefined) setError(gap);
      else if (
        row.schema_version !== "1" ||
        row.status !== "observed" ||
        row.venue !== venue ||
        row.pair !== pair ||
        !Number.isSafeInteger(row.observed_ms) ||
        row.observed_ms <= 0 ||
        !levels(row.asks) ||
        !levels(row.bids) ||
        row.max_levels_per_side !== 50 ||
        typeof row.truncated !== "boolean" ||
        !/^[0-9a-f]{64}$/.test(row.payload_sha256) ||
        (row.source_sequence !== null &&
          !(typeof row.source_sequence === "string" && /^[0-9]{1,20}$/.test(row.source_sequence)))
      ) {
        setError("Depth unavailable. The snapshot could not be verified.");
      } else setBook(row);
    } catch (failure) {
      if (controller.signal.aborted) return;
      setError(
        failure instanceof SessionEnded
          ? "This page's session has ended. Reload the page, log in again if asked, then read the book again."
          : "Depth unavailable. Check the pair and reconnect if needed.",
      );
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return (
    <>
      <p>
        Read one public snapshot from the selected exchange. Displayed sizes may change before an order
        arrives. No keys or orders.
      </p>
      <div className="kbot-paper-runs__filters">
        <label>
          Spot venue
          <select
            value={venue}
            aria-disabled={busy}
            onChange={(e) => {
              // A select cannot be read-only, so a change during a read is refused here.
              if (busy) return;
              clear();
              setVenue(e.target.value);
              setPair(e.target.value === "kraken" ? "XXBTZUSD" : "BTC-USD");
            }}
          >
            <option value="kraken">Kraken</option>
            <option value="coinbase">Coinbase</option>
          </select>
        </label>
        <label>
          Spot pair
          <input
            value={pair}
            readOnly={busy}
            maxLength={25}
            onChange={(e) => {
              clear();
              setPair(e.target.value.toUpperCase());
            }}
          />
        </label>
        <button
          type="button"
          className="kbot-paper-runs__action"
          onClick={read}
          disabled={!pair}
          aria-disabled={busy}
        >
          {busy ? "Reading…" : "Read public book"}
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {book && (
        <div>
          <p role="status">
            {book.venue} {book.pair} · Observed {plainTime(book.observed_ms).text} · Exchange sequence{" "}
            {book.source_sequence ?? "unknown"}
          </p>
          <p>
            Up to 50 levels per side.{" "}
            {book.truncated ? "The response included more levels." : "All returned levels are shown."}{" "}
            Deeper liquidity is unknown.
          </p>
          <div className="kbot-paper-runs__book" role="region" aria-label="Order book levels" tabIndex={0}>
            <Depth label="Bids" rows={book.bids} />
            <Depth label="Asks" rows={book.asks} />
          </div>
          <p>
            Response SHA-256 <code>{book.payload_sha256}</code>
          </p>
        </div>
      )}
      <SpotRecorder venue={venue} pair={pair} />
    </>
  );
}

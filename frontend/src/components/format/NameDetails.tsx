/**
 * The exact names behind a strategy's and a market's one name (M41.15,
 * owner decision 5 in M41): a closed "Details" with one row per thing, its
 * slug, or its venue and the venue's own symbol, each with a Copy button.
 * Contract: KRELL-SIGNAL-20261010.
 *
 * Copy copies exactly what the row shows, the way the pack library's Copy
 * does: "Copied" for a moment once the clipboard takes it, in the button's
 * name too and in a live line a screen reader reads out, and a plain line,
 * with the value left there to select, when it can't.
 */
import { useCallback, useEffect, useId, useRef, useState, type JSX } from "react";
import "./NameDetails.signal.css";

const COPIED_FOR_MS = 2000;

export type NameDetailsProps = {
  /** The strategy's slug, exactly as sent. */
  strategyId?: string | null;
  /** The market's venue and venue symbol, exactly as sent. */
  venue?: string | null;
  pair?: string | null;
  testId: string;
  /** A test id for the strategy id's value, where a screen pinned the slug's own element before. */
  strategyIdTestId?: string;
};

type Row = { id: "strategy-id" | "market-id"; term: string; value: string };

function rowsOf({ strategyId, venue, pair }: NameDetailsProps): Row[] {
  const rows: Row[] = [];
  if (typeof strategyId === "string" && strategyId !== "") {
    rows.push({ id: "strategy-id", term: "Strategy id", value: strategyId });
  }
  const market = [venue, pair].filter((part): part is string => typeof part === "string" && part !== "").join(" ");
  if (market !== "") {
    rows.push({ id: "market-id", term: "Venue symbol", value: market });
  }
  return rows;
}

export function NameDetails(props: NameDetailsProps): JSX.Element | null {
  const { testId, strategyIdTestId } = props;
  const rows = rowsOf(props);
  const ids = useId();
  const [copied, setCopied] = useState<Row["id"] | null>(null);
  const [failed, setFailed] = useState<Row["id"] | null>(null);
  const timer = useRef<number | null>(null);
  const attempt = useRef(0);

  useEffect(
    () => () => {
      if (timer.current !== null) {
        window.clearTimeout(timer.current);
      }
    },
    [],
  );

  const copy = useCallback((row: Row): void => {
    const seq = (attempt.current += 1);
    if (timer.current !== null) {
      window.clearTimeout(timer.current);
      timer.current = null;
    }
    setCopied(null);
    setFailed(null);
    const fail = (): void => {
      if (seq === attempt.current) setFailed(row.id);
    };
    const done = (): void => {
      if (seq !== attempt.current) return;
      setCopied(row.id);
      timer.current = window.setTimeout(() => {
        if (seq === attempt.current) setCopied(null);
        timer.current = null;
      }, COPIED_FOR_MS);
    };
    try {
      const clipboard = navigator.clipboard;
      if (!clipboard || typeof clipboard.writeText !== "function") {
        fail();
        return;
      }
      void clipboard.writeText(row.value).then(done, fail);
    } catch {
      fail();
    }
  }, []);

  if (rows.length === 0) {
    return null;
  }
  const copiedRow = rows.find((row) => row.id === copied);
  return (
    <details className="kbot-name-details" data-testid={testId}>
      <summary className="kbot-name-details__toggle">Details</summary>
      <dl className="kbot-name-details__rows">
        {rows.map((row) => {
          const errorId = `${ids}-${row.id}-error`;
          return (
            <div key={row.id} className="kbot-name-details__row" data-testid={`${testId}-${row.id}`}>
              <dt>{row.term}</dt>
              <dd>
                <code
                  className="kbot-name-details__value"
                  data-testid={row.id === "strategy-id" ? strategyIdTestId : undefined}
                >
                  {row.value}
                </code>
                <button
                  type="button"
                  className="kbot-name-details__copy"
                  aria-label={`${copied === row.id ? "Copied" : "Copy"} ${row.term.toLowerCase()} ${row.value}`}
                  aria-describedby={failed === row.id ? errorId : undefined}
                  onClick={() => copy(row)}
                >
                  {copied === row.id ? "Copied" : "Copy"}
                </button>
                {failed === row.id ? (
                  <span id={errorId} className="kbot-name-details__error" role="alert">
                    Couldn&apos;t copy {row.value}. Select it and copy it instead.
                  </span>
                ) : null}
              </dd>
            </div>
          );
        })}
      </dl>
      {/* Always there, so a screen reader hears it change: the button's own name change may go unsaid. */}
      <span className="kbot-name-details__status" aria-live="polite" aria-atomic="true">
        {copiedRow !== undefined ? `Copied ${copiedRow.term.toLowerCase()} ${copiedRow.value}` : ""}
      </span>
    </details>
  );
}

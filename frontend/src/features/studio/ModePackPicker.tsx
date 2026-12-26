import { useEffect, useState, type JSX } from "react";
import type { Pack } from "../strategies/client";
import {
  CONSUMER_STARTER_CARD_ORDER,
  STRUGGLE_COPY,
  type StruggleCopy,
} from "../strategies/consumerStarterCopy";
import {
  fetchModePacks,
  type ModePackCatalogue,
  type ModePackRow,
} from "./modePackClient";
import "./ModePackPicker.signal.css";

export type ModePackPickerProps = {
  onPick: (pack: Pack) => void;
  loadModes?: () => Promise<ModePackCatalogue>;
};

/**
 * Struggle lines for the modes the catalogue listed, in its order, then the
 * three starters. A mode the catalogue omitted gets no line.
 */
function struggleEntries(rows: ModePackRow[]): StruggleCopy[] {
  const ids = [
    ...rows.map((row) => row.id),
    ...CONSUMER_STARTER_CARD_ORDER,
  ];
  return ids.flatMap((id) => {
    const entry = STRUGGLE_COPY[id];
    return entry ? [entry] : [];
  });
}

/**
 * Studio control to open a built-in trading-mode pack as a real graph.
 * Selecting a mode replaces demo nodes with ``nodesFromPack`` output.
 */
export function ModePackPicker({
  onPick,
  loadModes = fetchModePacks,
}: ModePackPickerProps): JSX.Element {
  const [rows, setRows] = useState<ModePackRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setBusy(true);
    setError(null);
    void loadModes()
      .then((doc) => {
        if (cancelled) {
          return;
        }
        setRows(doc.modes);
        setBusy(false);
      })
      .catch((err: unknown) => {
        if (cancelled) {
          return;
        }
        setRows(null);
        setError(err instanceof Error ? err.message : String(err));
        setBusy(false);
      });
    return () => {
      cancelled = true;
    };
  }, [loadModes, retry]);

  return (
    <div className="kbot-mode-pack-picker" data-testid="studio-mode-pack-picker">
      <div>
        <h2 className="kbot-mode-pack-picker__eyebrow">Built-in modes</h2>
        <p className="kbot-mode-pack-picker__hint">
          Each example trades one position. Recurring buys and partial profit sales need a 1.1 plan with a
          budget schedule. Validate it in Strategies to see whether it opens in Run. Grid and basket plans do not open in Run.
        </p>
        <p className="kbot-mode-pack-picker__hint" data-testid="studio-mode-pack-plan-routes">
          A validated grid, basket or margin plan runs two ways in Strategies. A replay runs one recording from start
          to finish and keeps nothing. A forward paper account keeps its balance and moves only when you send the next
          closed bar, also while it closes.
        </p>
      </div>
      {busy ? (
        <p role="status" data-testid="studio-mode-pack-loading">Loading modes…</p>
      ) : null}
      {error ? (
        <div
          className="kbot-shell__error"
          role="alert"
          data-testid="studio-mode-pack-error"
        >
          <p>Couldn’t read the built-in modes.</p>
          <button type="button" onClick={() => setRetry((count) => count + 1)}>Try again</button>
          <details><summary>Details</summary>{error}</details>
        </div>
      ) : null}
      {rows && rows.length === 0 ? (
        <p data-testid="studio-mode-pack-empty">No modes available. Open a saved draft in Strategies to inspect its graph.</p>
      ) : null}
      {rows && rows.length > 0 ? (
        <ul className="kbot-mode-pack-picker__list">
          {rows.map((row) => (
            <li key={row.id}>
              <button
                type="button"
                className="kbot-mode-pack-picker__button"
                data-testid={`studio-mode-pack-${row.id}`}
                onClick={() => {
                  onPick(row.pack);
                }}
              >
                {STRUGGLE_COPY[row.id]?.title ?? row.label}
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {rows ? (
        <details
          className="kbot-mode-pack-picker__struggles"
          data-testid="studio-struggle-copy"
        >
          <summary>When each strategy tends to struggle</summary>
          <p className="kbot-mode-pack-picker__hint">
            Market conditions that work against each rule set. Not a forecast
            or a performance claim.
          </p>
          <dl className="kbot-mode-pack-picker__struggle-list">
            {struggleEntries(rows).map((entry) => (
              <div
                key={entry.id}
                className="kbot-mode-pack-picker__struggle-item"
                data-testid={`studio-struggle-${entry.id}`}
              >
                <dt className="kbot-mode-pack-picker__struggle-title">
                  {entry.title}
                </dt>
                <dd className="kbot-mode-pack-picker__struggle-text">
                  {entry.struggle}
                </dd>
              </div>
            ))}
          </dl>
        </details>
      ) : null}
    </div>
  );
}

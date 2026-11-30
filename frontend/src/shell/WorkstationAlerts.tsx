import { useEffect, useState, type JSX } from "react";
import { plainTimeFromSeconds } from "../components/format/timeFormat";
import type { AlertRow, OperationsClient } from "../features/operations/client";
import { summarizeAlertSeverity } from "../features/operations/alertSeverityLabel";
import { alertHeadline, alertMarket, alertTitle, alertWhen } from "./alertWords";
import "./WorkstationAlerts.signal.css";

export type WorkstationAlertsProps = {
  client: OperationsClient;
  selectedId?: string | null;
  onSelect: (alert: AlertRow | null) => void;
};

/**
 * Where and when, after the headline: "kraken SOLUSD · since Nov 29, 9:31 AM".
 * The local time carries its exact stamp in a title; an alert with no
 * stamp shows no time (never an invented one).
 */
function AlertMeta({ alert }: { alert: AlertRow }): JSX.Element | null {
  const market = alertMarket(alert);
  const when = alertWhen(alert);
  const shown = plainTimeFromSeconds(when.seconds);
  const lead = shown.iso === null ? (alert.count > 1 ? `${alert.count} times` : "") : when.lead;
  if (market === "" && lead === "" && shown.iso === null) {
    return null;
  }
  return (
    <span className="kbot-workstation-alerts__meta">
      {market}
      {market !== "" && (lead !== "" || shown.iso !== null) ? " · " : ""}
      {lead !== "" ? `${lead}${shown.iso !== null ? " " : ""}` : ""}
      {shown.iso !== null ? (
        <time dateTime={shown.iso} title={shown.iso}>
          {shown.text}
        </time>
      ) : null}
    </span>
  );
}

type LoadState =
  | { kind: "loading" }
  | { kind: "ready"; alerts: ReadonlyArray<AlertRow> }
  | { kind: "unavailable"; message: string };

/**
 * Compact unacknowledged-alert peek for the paper workstation, in plain
 * words (`alertWords`). Selection is reported to the shell inspector; this
 * list never invents alerts.
 */
export function WorkstationAlerts({
  client,
  selectedId = null,
  onSelect,
}: WorkstationAlertsProps): JSX.Element {
  const [state, setState] = useState<LoadState>({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    setState({ kind: "loading" });
    client
      .getOperations()
      .then((view) => {
        if (cancelled) {
          return;
        }
        const alerts = view.alerts.filter((row) => row.acknowledged !== true);
        setState({ kind: "ready", alerts });
      })
      .catch((err: unknown) => {
        if (cancelled) {
          return;
        }
        setState({
          kind: "unavailable",
          message: err instanceof Error ? err.message : String(err),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [client]);

  const toggle = (alert: AlertRow): void => {
    onSelect(selectedId === alert.id ? null : alert);
  };

  return (
    <section
      className="kbot-workstation-alerts"
      role="region"
      aria-label="Workstation alerts"
      data-testid="workstation-alerts"
    >
      <header className="kbot-workstation-alerts__head">
        <h3 className="kbot-workstation-alerts__title">Alerts</h3>
      </header>
      <div className="kbot-workstation-alerts__body">
        {state.kind === "loading" ? (
          <p
            className="kbot-workstation-alerts__empty"
            data-testid="workstation-alerts-loading"
          >
            Reading alerts…
          </p>
        ) : null}
        {state.kind === "unavailable" ? (
          <p
            className="kbot-workstation-alerts__empty"
            role="alert"
            data-testid="workstation-alerts-unavailable"
          >
            Alerts unavailable
            {state.message !== "" ? `: ${state.message}` : ""}
          </p>
        ) : null}
        {state.kind === "ready" && state.alerts.length === 0 ? (
          <p
            className="kbot-workstation-alerts__empty"
            data-testid="workstation-alerts-empty"
          >
            No unacknowledged alerts
          </p>
        ) : null}
        {state.kind === "ready" && state.alerts.length > 0 ? (
          <ul
            className="kbot-workstation-alerts__list"
            data-testid="workstation-alerts-list"
          >
            {state.alerts.map((alert) => {
              const selected = selectedId === alert.id;
              return (
                <li key={alert.id}>
                  <button
                    type="button"
                    className={`kbot-workstation-alerts__row${
                      selected ? " kbot-workstation-alerts__row--selected" : ""
                    }`}
                    data-testid="workstation-alert-row"
                    data-alert-id={alert.id}
                    title={alertTitle(alert)}
                    aria-pressed={selected}
                    onClick={() => {
                      toggle(alert);
                    }}
                  >
                    <span className="kbot-workstation-alerts__kind">
                      {alertHeadline(alert)}
                    </span>
                    <span className="kbot-workstation-alerts__severity">
                      {summarizeAlertSeverity(alert.severity).label}
                    </span>
                    <AlertMeta alert={alert} />
                  </button>
                </li>
              );
            })}
          </ul>
        ) : null}
      </div>
    </section>
  );
}

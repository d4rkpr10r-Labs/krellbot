/**
 * Settings → Usage (M39.8, owner decision 6). Contract: KRELL-SIGNAL-20261010.
 *
 * Krell's token counts live here, not in the chat: today and this month (the
 * person's local calendar), by model, input and output tokens exactly as the
 * engine's `GET /api/v1/krell/usage` returns them, which is what each
 * provider reported. A call the provider did not report is counted as "not
 * reported", never as zero, and the token limits do not count it. The
 * browser works out local midnight today and the local first of the month
 * and sends both as Unix seconds, so the engine stays timezone-free.
 *
 * Nothing here estimates a count, shows a dollar cost, or shows a key or
 * token value. A reply that does not hold exactly the numbers this screen
 * expects is refused, not guessed at. Usage stays on this computer.
 */
import { useCallback, useEffect, useId, useState, type JSX } from "react";
import { BudgetMeter } from "../krell/BudgetMeter";
import { toBudget, type KrellBudget } from "../krell/client";
import "./UsageSection.css";

export type UsageGroup = {
  connectionId: string | null;
  connectionLabel: string | null;
  modelId: string | null;
  /** The reported tokens; null when none of the group's calls was reported (unknown, never zero). */
  inputTokens: number | null;
  outputTokens: number | null;
  reportedCalls: number;
  unreportedCalls: number;
};

export type UsageWindow = { start: number; unreportedCalls: number; models: UsageGroup[] };

export type UsageReport = { today: UsageWindow; month: UsageWindow; budget: KrellBudget };

export type UsageRead = ({ ok: true } & UsageReport) | { ok: false; code: string; message: string };

export type UsageWindowStarts = { todayStart: number; monthStart: number };

const USAGE_URL = "/api/v1/krell/usage";
const NETWORK_MESSAGE = "Krellbot could not reach the local engine.";
const GENERIC_MESSAGE = "Krellbot could not load usage.";
const BAD_RESPONSE_MESSAGE = "Krellbot could not read the usage numbers the engine sent.";
const NOT_REPORTED = "Not reported";
const NO_MODEL = "Model not recorded";

/** Local midnight today and local midnight on the first of this month, as whole Unix seconds. */
export function usageWindowStarts(now: Date): UsageWindowStarts {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const month = new Date(now.getFullYear(), now.getMonth(), 1);
  return { todayStart: Math.floor(today.getTime() / 1000), monthStart: Math.floor(month.getTime() / 1000) };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function whole(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function text(value: unknown): string | null | undefined {
  if (value === null) return null;
  return typeof value === "string" ? value : undefined;
}

/** One group, or null when anything is off: reported tokens go with reported calls, and only then. */
function toGroup(raw: unknown): UsageGroup | null {
  if (!isRecord(raw)) return null;
  const connectionId = text(raw.connection_id);
  const connectionLabel = text(raw.connection_label);
  const modelId = text(raw.model_id);
  const reportedCalls = whole(raw.reported_calls);
  const unreportedCalls = whole(raw.unreported_calls);
  if (connectionId === undefined || connectionLabel === undefined || modelId === undefined) return null;
  if (reportedCalls === null || unreportedCalls === null || reportedCalls + unreportedCalls === 0) return null;
  if (reportedCalls === 0) {
    if (raw.input_tokens !== null || raw.output_tokens !== null) return null;
    return { connectionId, connectionLabel, modelId, inputTokens: null, outputTokens: null, reportedCalls, unreportedCalls };
  }
  const inputTokens = whole(raw.input_tokens);
  const outputTokens = whole(raw.output_tokens);
  if (inputTokens === null || outputTokens === null) return null;
  return { connectionId, connectionLabel, modelId, inputTokens, outputTokens, reportedCalls, unreportedCalls };
}

function toWindow(raw: unknown): UsageWindow | null {
  if (!isRecord(raw) || !Array.isArray(raw.models)) return null;
  const start = whole(raw.start);
  const models = raw.models.map(toGroup);
  if (start === null || models.some((group) => group === null)) return null;
  const groups = models as UsageGroup[];
  const unreportedCalls = groups.reduce((sum, group) => sum + group.unreportedCalls, 0);
  // The engine's total must be the sum of its own groups.
  if (whole(raw.unreported_calls) !== unreportedCalls) return null;
  return { start, unreportedCalls, models: groups };
}

export async function loadUsage(starts: UsageWindowStarts): Promise<UsageRead> {
  const query = `today_start=${starts.todayStart}&month_start=${starts.monthStart}`;
  let response: Response;
  try {
    response = await fetch(`${USAGE_URL}?${query}`, { credentials: "include" });
  } catch {
    return { ok: false, code: "network_error", message: NETWORK_MESSAGE };
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  const record = isRecord(body) ? body : {};
  if (!response.ok || record.ok !== true) {
    return {
      ok: false,
      code: typeof record.code === "string" ? record.code : `http_${response.status}`,
      message: typeof record.detail === "string" ? record.detail : GENERIC_MESSAGE,
    };
  }
  const today = toWindow(record.today);
  const month = toWindow(record.month);
  const budget = toBudget(record.budget);
  if (!today || !month || !budget) return { ok: false, code: "bad_response", message: BAD_RESPONSE_MESSAGE };
  return { ok: true, today, month, budget };
}

const NUMBER = new Intl.NumberFormat();

function tokens(value: number | null): string {
  return value === null ? NOT_REPORTED : NUMBER.format(value);
}

function notReported(calls: number): string {
  return `${NUMBER.format(calls)} ${calls === 1 ? "call" : "calls"} not reported by the provider`;
}

function UsageTable({ window, empty }: { window: UsageWindow; empty: string }): JSX.Element {
  if (window.models.length === 0) return <p className="kbot-usage__empty">{empty}</p>;
  return (
    <>
      <table className="kbot-usage__table">
        <thead>
          <tr>
            <th scope="col">Model</th>
            <th scope="col" className="kbot-usage__num">
              Input tokens
            </th>
            <th scope="col" className="kbot-usage__num">
              Output tokens
            </th>
          </tr>
        </thead>
        <tbody>
          {window.models.map((group) => (
            <tr key={`${group.connectionId ?? ""}\u0000${group.modelId ?? ""}`} data-testid="usage-model">
              <th scope="row" className="kbot-usage__model">
                <span className="kbot-usage__model-name" data-testid="usage-model-name">
                  {group.modelId ?? NO_MODEL}
                </span>
                {group.connectionLabel ? (
                  <span className="kbot-usage__connection" data-testid="usage-connection">
                    {group.connectionLabel}
                  </span>
                ) : null}
                {group.unreportedCalls > 0 ? (
                  <span className="kbot-usage__unreported" data-testid="usage-unreported">
                    {notReported(group.unreportedCalls)}
                  </span>
                ) : null}
              </th>
              <td className="kbot-usage__num" data-testid="usage-input">
                {tokens(group.inputTokens)}
              </td>
              <td className="kbot-usage__num" data-testid="usage-output">
                {tokens(group.outputTokens)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {window.models.length > 1 && window.unreportedCalls > 0 ? (
        <p className="kbot-usage__total" data-testid="usage-unreported-total">
          {notReported(window.unreportedCalls)}
        </p>
      ) : null}
    </>
  );
}

type Loaded = { status: "loading" } | { status: "failed"; message: string } | ({ status: "ready" } & UsageReport);

export function UsageSection({ enabled }: { enabled: boolean }): JSX.Element {
  const headingId = useId();
  const [loaded, setLoaded] = useState<Loaded>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!enabled) return;
    let live = true;
    setLoaded({ status: "loading" });
    void loadUsage(usageWindowStarts(new Date())).then((read) => {
      if (!live) return;
      setLoaded(read.ok ? { status: "ready", ...read } : { status: "failed", message: read.message });
    });
    return () => {
      live = false;
    };
  }, [enabled, attempt]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);

  let body: JSX.Element;
  if (loaded.status === "failed") {
    body = (
      <div className="kbot-settings__card">
        <p className="kbot-settings__error" role="alert">
          {loaded.message}
        </p>
        <div>
          <button type="button" className="kbot-settings__btn" onClick={retry}>
            Try again
          </button>
        </div>
      </div>
    );
  } else if (loaded.status === "loading") {
    body = (
      <p className="kbot-usage__status" role="status">
        Loading usage…
      </p>
    );
  } else {
    body = (
      <>
        <div className="kbot-settings__card" data-testid="usage-today">
          <h3 className="kbot-settings__subhead">Today</h3>
          <UsageTable window={loaded.today} empty="No requests today." />
        </div>
        <div className="kbot-settings__card" data-testid="usage-month">
          <h3 className="kbot-settings__subhead">This month</h3>
          <UsageTable window={loaded.month} empty="No requests this month." />
        </div>
        <div className="kbot-settings__card" data-testid="usage-limits">
          <h3 className="kbot-settings__subhead">Token limits</h3>
          <p className="kbot-usage__note">
            Krell's limits count only the tokens providers report. Calls the provider did not report are not
            counted toward the token limits. The monthly limit follows the calendar month in UTC.
          </p>
          <div className="kbot-usage__budget">
            <BudgetMeter budget={loaded.budget} />
          </div>
        </div>
      </>
    );
  }

  return (
    <section className="kbot-settings__panel kbot-usage" aria-labelledby={headingId} data-testid="settings-section-usage">
      <header className="kbot-settings__panel-head">
        <h2 className="kbot-settings__panel-title" id={headingId}>
          Usage
        </h2>
        <p className="kbot-settings__panel-note">
          The tokens your AI provider reported for Krell's requests. These numbers stay on this computer.
        </p>
      </header>
      {body}
    </section>
  );
}

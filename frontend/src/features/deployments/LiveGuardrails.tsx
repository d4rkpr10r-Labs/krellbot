/**
 * Live guardrails surface (M20.3) — Deploy preflight.
 * Contract: KRELL-SIGNAL-20261010.
 *
 * Shows active rails before arm: stop required, max account pct, kill
 * switch, grant expiry, and the release rail (the paper-only rail while the
 * engine reports one). Evaluate posts `live.guardrails` (journals
 * refusals). Read path uses GET live-guardrails.
 */
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
  type JSX,
} from "react";
import { getCsrf } from "../../session";
import { RELEASE_RAIL_LABELS } from "../../release/releaseCopy";
import { guardrailCodeSentence } from "./preflightCodeLabel";
import "./LiveGuardrails.signal.css";

export type LiveGuardrailRail = {
  id?: string;
  active?: boolean;
  blocking?: boolean;
  code?: string | null;
  message?: string;
  detail?: Record<string, unknown>;
};

export type LiveGuardrailsView = {
  schema_version?: string;
  venue?: string;
  pair?: string | null;
  pack?: {
    pack_id?: string;
    stop_present?: boolean;
    stop_ok?: boolean;
    max_account_pct?: number | string | null;
    max_account_pct_ok?: boolean;
  } | null;
  rails?: LiveGuardrailRail[];
  blocking_codes?: string[];
  ok?: boolean;
  code?: string;
  effect?: string;
  message?: string;
  journaled_codes?: string[];
};

export type LiveGuardrailsClient = {
  getLiveGuardrails?(venue: string, revisionId: string): Promise<LiveGuardrailsView>;
  evaluateLiveGuardrails?(
    venue: string,
    revisionId: string,
    journal: boolean,
  ): Promise<LiveGuardrailsView>;
};

const PANEL_TITLE = "Live guardrails";
const HELPER_TEXT =
  "Live arm checks every guardrail above first. Evaluate & journal checks them now and writes each refusal to the journal.";
const DEFAULT_VENUE = "kraken";

const RAIL_LABELS: Record<string, string> = {
  paper_only_rail: RELEASE_RAIL_LABELS.paperOnly,
  kill_switch: "Kill switch",
  grant_expiry: "Grant expiry",
  stop_required: "Stop required",
  max_account_pct: "Max account percent",
};

export type LiveGuardrailsProps = {
  client?: LiveGuardrailsClient;
};

async function defaultGet(venue: string, revisionId: string): Promise<LiveGuardrailsView> {
  const params = new URLSearchParams({ venue });
  if (revisionId.trim() !== "") {
    params.set("revision_id", revisionId.trim());
  }
  const response = await fetch(`/api/v1/operations/live-guardrails?${params.toString()}`, {
    method: "GET",
    credentials: "include",
    headers: { "X-Krellbot-CSRF": getCsrf() },
  });
  if (!response.ok) {
    throw new Error(`live guardrails failed: ${response.status}`);
  }
  return (await response.json()) as LiveGuardrailsView;
}

async function defaultEvaluate(
  venue: string,
  revisionId: string,
  journal: boolean,
): Promise<LiveGuardrailsView> {
  const payload: Record<string, unknown> = {
    venue,
    journal,
  };
  if (revisionId.trim() !== "") {
    payload.revision_id = revisionId.trim();
  }
  const response = await fetch("/api/v1/commands", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({
      schema_version: "1",
      command: "live.guardrails",
      payload,
    }),
  });
  if (!response.ok) {
    throw new Error(`live.guardrails failed: ${response.status}`);
  }
  return (await response.json()) as LiveGuardrailsView;
}

function railLabel(rail: LiveGuardrailRail): string {
  const id = rail.id;
  if (!id) {
    return "Rail";
  }
  // The engine turns the paper-only rail off once the release allows live.
  if (id === "paper_only_rail" && railState(rail) === "off") {
    return RELEASE_RAIL_LABELS.live;
  }
  return RAIL_LABELS[id] ?? id;
}

const CLEAR_SENTENCES: Record<string, string> = {
  paper_only_rail: RELEASE_RAIL_LABELS.liveSentence,
  kill_switch: "The kill switch is off",
  grant_expiry: "A live grant is active",
  stop_required: "The strategy has a stop",
  max_account_pct: "The strategy caps its share of the account",
};

type RailState = "blocking" | "unchecked" | "off" | "clear";

function railState(rail: LiveGuardrailRail): RailState {
  if (rail.blocking === true) return "blocking";
  if (rail.detail?.checked === false) return "unchecked";
  if (rail.active === false) return "off";
  return "clear";
}

const RAIL_STATE_WORDS: Record<RailState, string> = {
  blocking: "Blocking",
  unchecked: "Not checked",
  off: "Off",
  clear: "Clear",
};

/** One plain sentence for a rail. The engine's own message stays in Details. */
function railSentence(rail: LiveGuardrailRail): string {
  const state = railState(rail);
  if (state === "blocking") {
    return rail.code ? guardrailCodeSentence(rail.code) : "This guardrail blocks live arm";
  }
  if (state === "unchecked") return "Enter a revision ID to check it";
  if (state === "off") {
    return rail.id === "paper_only_rail" ? RELEASE_RAIL_LABELS.liveSentence : RELEASE_RAIL_LABELS.offSentence;
  }
  return (rail.id && CLEAR_SENTENCES[rail.id]) || "Clear";
}

function lowerFirst(text: string): string {
  return text.length === 0 ? text : text[0].toLowerCase() + text.slice(1);
}

type Verdict = "ready" | "unchecked" | "not_ready";

/**
 * The engine's `ok` only means nothing blocks. A rail it could not check (no
 * revision given) is not clear, so the verdict says Ready only when every
 * rail was checked. The engine's own `ok` stays in Details.
 */
function verdictOf(view: LiveGuardrailsView): Verdict {
  if (view.ok !== true) return "not_ready";
  const rails = view.rails ?? [];
  return rails.some((rail) => railState(rail) === "unchecked") ? "unchecked" : "ready";
}

function verdictSentence(view: LiveGuardrailsView): string {
  const verdict = verdictOf(view);
  if (verdict === "ready") return "Ready: every guardrail is clear.";
  if (verdict === "unchecked") return "Strategy not checked: enter a revision ID.";
  const first = view.blocking_codes?.[0];
  return first ? `Not ready: ${lowerFirst(guardrailCodeSentence(first))}.` : "Not ready.";
}

const VERDICT_CLASS: Record<Verdict, string> = {
  ready: "kbot-feature__live-guardrails-root__result-line--ok",
  unchecked: "kbot-feature__live-guardrails-root__result-line--unchecked",
  not_ready: "kbot-feature__live-guardrails-root__result-line--refused",
};

export function LiveGuardrails({ client }: LiveGuardrailsProps): JSX.Element {
  const [revisionId, setRevisionId] = useState("");
  const [view, setView] = useState<LiveGuardrailsView | null>(null);
  const [loading, setLoading] = useState(true);
  const [pending, setPending] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const requestRef = useRef(0);
  const intent = useRef(0);

  const load = useCallback(
    async (revisionForLoad: string): Promise<void> => {
      const requestId = ++requestRef.current;
      setLoading(true);
      setLoadError(null);
      try {
        const getter =
          client?.getLiveGuardrails !== undefined
            ? client.getLiveGuardrails.bind(client)
            : defaultGet;
        const next = await getter(DEFAULT_VENUE, revisionForLoad);
        if (requestId !== requestRef.current) {
          return;
        }
        setView(next);
      } catch (err) {
        if (requestId !== requestRef.current) {
          return;
        }
        setLoadError(err instanceof Error ? err.message : String(err));
      } finally {
        if (requestId === requestRef.current) {
          setLoading(false);
        }
      }
    },
    [client],
  );

  useEffect(() => {
    void load("");
  }, [load]);

  const handleRevisionChange = (event: ChangeEvent<HTMLInputElement>): void => {
    intent.current += 1;
    setErrorMessage(null);
    setRevisionId(event.target.value);
  };

  const handleEvaluate = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    const submittedIntent = ++intent.current;
    setPending(true);
    setErrorMessage(null);
    try {
      const evaluate =
        client?.evaluateLiveGuardrails !== undefined
          ? client.evaluateLiveGuardrails.bind(client)
          : defaultEvaluate;
      const next = await evaluate(DEFAULT_VENUE, revisionId, true);
      if (intent.current !== submittedIntent) {
        return;
      }
      setView(next);
    } catch (err) {
      if (intent.current !== submittedIntent) {
        return;
      }
      setErrorMessage(err instanceof Error ? err.message : String(err));
    } finally {
      if (intent.current === submittedIntent) {
        setPending(false);
      }
    }
  };

  const rails = view?.rails ?? [];
  const blocking = view?.blocking_codes ?? [];
  const journaled = view?.journaled_codes ?? [];

  return (
    <section
      className="kbot-feature__live-guardrails-root"
      role="region"
      aria-label="Live guardrails"
      data-testid="live-guardrails-panel"
    >
      <header className="kbot-feature__live-guardrails-root__head">
        <h2 className="kbot-feature__live-guardrails-root__title">{PANEL_TITLE}</h2>
        <button
          type="button"
          className="kbot-feature__live-guardrails-root__refresh"
          data-testid="live-guardrails-refresh"
          disabled={pending || loading}
          aria-busy={loading || undefined}
          onClick={() => {
            void load(revisionId);
          }}
        >
          {loading ? "Loading…" : "Refresh"}
        </button>
      </header>

      {loadError !== null ? (
        <p
          className="kbot-feature__live-guardrails-root__error"
          role="alert"
          data-testid="live-guardrails-load-error"
        >
          Could not load live guardrails — check the workstation is running. ({loadError})
        </p>
      ) : null}

      <form
        className="kbot-feature__live-guardrails-root__form"
        onSubmit={(event) => {
          void handleEvaluate(event);
        }}
      >
        <label
          className="kbot-feature__live-guardrails-root__field"
          htmlFor="live-guardrails-venue"
        >
          Venue
          <select
            id="live-guardrails-venue"
            className="kbot-feature__live-guardrails-root__input"
            data-testid="live-guardrails-venue"
            value={DEFAULT_VENUE}
            disabled={pending || loading}
            onChange={() => {
              /* Kraken-only for M20. */
            }}
          >
            <option value="kraken">kraken</option>
          </select>
        </label>
        <label
          className="kbot-feature__live-guardrails-root__field"
          htmlFor="live-guardrails-revision"
        >
          Revision ID
          <input
            id="live-guardrails-revision"
            className="kbot-feature__live-guardrails-root__input"
            data-testid="live-guardrails-revision"
            value={revisionId}
            disabled={pending || loading}
            onChange={handleRevisionChange}
            placeholder="optional — checks stop + max account pct"
          />
        </label>
        <button
          type="submit"
          className="kbot-feature__live-guardrails-root__action"
          data-testid="live-guardrails-evaluate"
          disabled={pending || loading}
          aria-busy={pending || undefined}
        >
          Evaluate &amp; journal
        </button>
      </form>

      {view !== null ? (
        <div
          className="kbot-feature__live-guardrails-root__result"
          data-testid="live-guardrails-result"
        >
          <p
            className={
              "kbot-feature__live-guardrails-root__result-line " + VERDICT_CLASS[verdictOf(view)]
            }
            data-testid="live-guardrails-ok"
            data-ok={view.ok === true ? "true" : "false"}
            data-verdict={verdictOf(view)}
          >
            {verdictSentence(view)}
          </p>
          {blocking.length > 0 ? (
            <div
              className="kbot-feature__live-guardrails-root__result-line kbot-feature__live-guardrails-root__result-line--refused"
              data-testid="live-guardrails-blocking"
            >
              <p>What blocks live arm:</p>
              <ul className="kbot-feature__live-guardrails-root__sentences">
                {blocking.map((code) => (
                  <li key={code}>{guardrailCodeSentence(code)}.</li>
                ))}
              </ul>
            </div>
          ) : null}
          {journaled.length > 0 ? (
            <div
              className="kbot-feature__live-guardrails-root__result-line"
              data-testid="live-guardrails-journaled"
            >
              <p>Written to the journal:</p>
              <ul className="kbot-feature__live-guardrails-root__sentences">
                {journaled.map((code) => (
                  <li key={code}>{guardrailCodeSentence(code)}.</li>
                ))}
              </ul>
            </div>
          ) : null}
          <ul
            className="kbot-feature__live-guardrails-root__rails"
            data-testid="live-guardrails-rails"
          >
            {rails.map((rail) => {
              const id = typeof rail.id === "string" ? rail.id : "rail";
              const state = railState(rail);
              const blocked = state === "blocking";
              return (
                <li
                  key={id}
                  className={
                    "kbot-feature__live-guardrails-root__rail" +
                    (blocked
                      ? " kbot-feature__live-guardrails-root__rail--blocking"
                      : "")
                  }
                  data-testid={`live-guardrails-rail-${id}`}
                  data-blocking={blocked ? "true" : "false"}
                  data-state={state}
                >
                  <span className="kbot-feature__live-guardrails-root__rail-label">
                    {railLabel(rail)}
                  </span>
                  <span className="kbot-feature__live-guardrails-root__rail-state">
                    {RAIL_STATE_WORDS[state]}
                  </span>
                  <span className="kbot-feature__live-guardrails-root__rail-message">
                    {railSentence(rail)}.
                  </span>
                </li>
              );
            })}
          </ul>
          <details
            className="kbot-feature__live-guardrails-root__details"
            data-testid="live-guardrails-details"
          >
            <summary>Details</summary>
            <dl className="kbot-feature__live-guardrails-root__details-list">
              <dt>ok</dt>
              <dd>{view.ok === true ? "true" : "false"}</dd>
              {view.code ? (
                <>
                  <dt>code</dt>
                  <dd>{view.code}</dd>
                </>
              ) : null}
              {view.message ? (
                <>
                  <dt>message</dt>
                  <dd>{view.message}</dd>
                </>
              ) : null}
              {blocking.length > 0 ? (
                <>
                  <dt>blocking</dt>
                  <dd data-testid="live-guardrails-blocking-codes">{blocking.join(", ")}</dd>
                </>
              ) : null}
              {journaled.length > 0 ? (
                <>
                  <dt>journaled</dt>
                  <dd data-testid="live-guardrails-journaled-codes">{journaled.join(", ")}</dd>
                </>
              ) : null}
              {rails.map((rail) => {
                const id = typeof rail.id === "string" ? rail.id : "rail";
                return (
                  <div key={id} className="kbot-feature__live-guardrails-root__details-rail">
                    <dt>{id}</dt>
                    <dd>
                      {rail.code ? (
                        <span
                          className="kbot-feature__live-guardrails-root__rail-code"
                          data-testid={`live-guardrails-code-${id}`}
                        >
                          {rail.code}
                        </span>
                      ) : null}
                      {rail.code && rail.message ? " · " : null}
                      {rail.message}
                    </dd>
                  </div>
                );
              })}
            </dl>
          </details>
        </div>
      ) : null}

      {errorMessage !== null ? (
        <p
          className="kbot-feature__live-guardrails-root__error"
          role="alert"
          data-testid="live-guardrails-error"
        >
          {errorMessage}
        </p>
      ) : null}

      <p className="kbot-feature__live-guardrails-root__helper">{HELPER_TEXT}</p>
    </section>
  );
}

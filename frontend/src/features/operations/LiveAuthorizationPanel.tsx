import { useCallback, useEffect, useRef, useState, type JSX } from "react";
import "./LiveAuthorizationPanel.signal.css";
import type {
  LiveAuthorizationGrant,
  LiveAuthorizationView,
  OperationsClient,
} from "./client";
import {
  COINBASE_BTC_USD_VENUE_SYMBOL,
  COINBASE_WAVE_PAIR_OPTIONS,
  coinbaseWavePairLabel,
} from "../../markets/coinbaseBtcUsd";
import {
  KRAKEN_BTC_USD_VENUE_SYMBOL,
  KRAKEN_WAVE_PAIR_OPTIONS,
  krakenWavePairLabel,
} from "../../markets/krakenBtcUsd";
import {
  QUALIFIED_LIVE_VENUES,
  type QualifiedLiveVenue,
} from "../../markets/qualifiedLiveVenues";
import { LiveRiskDisclosure } from "../../release/LiveRiskDisclosure";
import {
  PAPER_ONLY_LIVE_AUTH_HEADING,
  PAPER_ONLY_REASON_FALLBACK,
  PAPER_ONLY_UNREAD_AUTHORIZATION_MESSAGE,
  UNVERIFIED_RELEASE_MESSAGE,
} from "../../release/releaseCopy";
import { useReleasePolicy } from "../../release/ReleasePolicyProvider";

const PANEL_TITLE = "Live authorization";
const LOADING_TEXT = "Loading live authorization…";
const LOAD_ERROR_PREFIX = "Could not load live authorization — check the workstation is running.";
const RETRY_TEXT = "Retry";
const EMPTY_TEXT = "No live authorization on file.";
const CONFIRM_LABEL = "Type LIVE to confirm";
const VENUE_LABEL = "Venue";
const PAIR_LABEL = "Pair";
const EXPIRY_LABEL = "Expires in (hours)";
const GRANT_LABEL = "Grant authorization";
const REVOKE_LABEL = "Revoke authorization";
const HELPER_TEXT =
  "Authorizes one exact venue and pair until expiry. Replaces the CLI typed LIVE prompt. For Kraken BTC/USD grant XXBTZUSD (not BTC/USD, BTCUSD, or XBTUSD). For Coinbase BTC/USD grant BTC-USD. Binance is paper-only and is not a live grant venue.";
const DEFAULT_VENUE: QualifiedLiveVenue = "kraken";
const DEFAULT_PAIR = KRAKEN_BTC_USD_VENUE_SYMBOL;
const DEFAULT_HOURS = "24";

function isQualifiedLiveVenue(value: string): value is QualifiedLiveVenue {
  return (QUALIFIED_LIVE_VENUES as readonly string[]).includes(value);
}

function defaultPairForVenue(venue: QualifiedLiveVenue): string {
  return venue === "coinbase" ? COINBASE_BTC_USD_VENUE_SYMBOL : KRAKEN_BTC_USD_VENUE_SYMBOL;
}

type LiveAuthPairOption = {
  readonly venueSymbol: string;
  readonly label: string;
};

function pairOptionsForVenue(venue: QualifiedLiveVenue): readonly LiveAuthPairOption[] {
  if (venue === "coinbase") {
    return COINBASE_WAVE_PAIR_OPTIONS.map((option) => ({
      venueSymbol: option.venueSymbol,
      label: coinbaseWavePairLabel(option.venueSymbol),
    }));
  }
  return KRAKEN_WAVE_PAIR_OPTIONS.map((option) => ({
    venueSymbol: option.venueSymbol,
    label: krakenWavePairLabel(option.venueSymbol),
  }));
}

export type LiveAuthorizationPanelProps = {
  client: OperationsClient;
};

function formatExpiry(expiresAt: number | null): string {
  if (expiresAt === null || !Number.isFinite(expiresAt)) {
    return "—";
  }
  try {
    return new Date(expiresAt * 1000).toISOString();
  } catch {
    return "—";
  }
}

/**
 * Grant or revoke live authorization for one venue and pair.
 *
 * A read belongs to the shell session it was made in. When the shell starts a
 * new session, the panel drops its read, its authorization line, its
 * disclosure and the typed LIVE, ignores any reply still on its way from the
 * old session (a read, a grant or a revoke), and reads again. Its controls stay disabled until the
 * release and the panel's own read have both been answered for the current
 * session.
 */
export function LiveAuthorizationPanel({ client }: LiveAuthorizationPanelProps): JSX.Element {
  const release = useReleasePolicy();
  // Read at load time, so a later flag read does not reload the panel.
  const releaseRef = useRef(release);
  releaseRef.current = release;
  const [view, setView] = useState<LiveAuthorizationView | null>(null);
  // The panel could not read the engine, and the shell has not read the
  // release since it reconnected: neither posture is claimed.
  const [releaseUnverified, setReleaseUnverified] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [venue, setVenue] = useState<QualifiedLiveVenue>(DEFAULT_VENUE);
  const [pair, setPair] = useState(DEFAULT_PAIR);
  const [hours, setHours] = useState(DEFAULT_HOURS);
  const [confirmation, setConfirmation] = useState("");
  const [pending, setPending] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const requestRef = useRef(0);
  const inFlight = useRef(false);
  // Each grant or revoke; a new session makes any one still on its way stale.
  const operation = useRef(0);
  // The session the panel's read was answered in; null until one is.
  const [viewSession, setViewSession] = useState<number | null>(null);
  const viewSessionRef = useRef<number | null>(null);
  const seenSession = useRef(release.session);

  const load = useCallback(async (): Promise<void> => {
    if (typeof client.getLiveAuthorization !== "function") {
      // No reader: the controls stay disabled, and the release copy follows
      // what the app already knows about the release.
      setView({
        schema_version: "1",
        authorization: { active: false, expires_at: null, grants: [] },
        release_policy: releaseRef.current.paperOnly ? "paper_only" : "live_allowed",
        release_policy_code: releaseRef.current.paperOnly ? "live_disabled_paper_only_release" : "ok",
        release_policy_message: releaseRef.current.paperOnly
          ? PAPER_ONLY_UNREAD_AUTHORIZATION_MESSAGE
          : releaseRef.current.message,
        confirmation_required: "LIVE",
      });
      setReleaseUnverified(releaseRef.current.unverified);
      setError(null);
      setLoading(false);
      return;
    }
    const requestId = ++requestRef.current;
    const session = releaseRef.current.session;
    setLoading(true);
    setError(null);
    try {
      const next = await client.getLiveAuthorization();
      if (requestId !== requestRef.current || session !== releaseRef.current.session) {
        return;
      }
      setView(next);
      viewSessionRef.current = session;
      setViewSession(session);
      setReleaseUnverified(false);
    } catch (err) {
      if (requestId !== requestRef.current || session !== releaseRef.current.session) {
        return;
      }
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (requestId === requestRef.current) {
        setLoading(false);
      }
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (seenSession.current === release.session) {
      return;
    }
    seenSession.current = release.session;
    // A new session: the read, its disclosure and any grant or revoke still on
    // its way belong to the session the shell left.
    operation.current += 1;
    inFlight.current = false;
    viewSessionRef.current = null;
    setViewSession(null);
    setView(null);
    setReleaseUnverified(false);
    setError(null);
    setFeedback(null);
    setPending(false);
    // The typed LIVE confirmed what the old engine said.
    setConfirmation("");
    void load();
  }, [release.session, load]);

  /** Both the release and this panel's read were answered for the current session. */
  const answeredNow = useCallback(
    (): boolean =>
      releaseRef.current.sessionVerified && viewSessionRef.current === releaseRef.current.session,
    [],
  );

  // Since a new session, until the release is answered for it: claim neither posture.
  const reconnecting = release.session > 0 && !release.sessionVerified;
  const paperOnly = view?.release_policy === "paper_only";
  const showUnverified = reconnecting || (paperOnly && releaseUnverified);
  const requiredConfirm = view?.confirmation_required ?? "LIVE";
  const unread = typeof client.getLiveAuthorization !== "function";
  const answered = release.sessionVerified && viewSession === release.session;
  const controlsDisabled = paperOnly || unread || !answered || pending || loading;

  const handleGrant = useCallback(async (): Promise<void> => {
    if (
      inFlight.current ||
      !answeredNow() ||
      paperOnly ||
      typeof client.grantLiveAuthorization !== "function" ||
      confirmation.trim() !== requiredConfirm
    ) {
      return;
    }
    const hoursNum = Number(hours);
    if (!Number.isFinite(hoursNum) || hoursNum <= 0) {
      setFeedback("Expires in (hours) must be a positive number.");
      return;
    }
    const op = ++operation.current;
    inFlight.current = true;
    setPending(true);
    setFeedback(null);
    try {
      const expiresAt = Math.floor(Date.now() / 1000) + Math.floor(hoursNum * 3600);
      const result = await client.grantLiveAuthorization(venue, pair, expiresAt, confirmation);
      if (op !== operation.current) {
        return;
      }
      setFeedback(
        typeof result.message === "string"
          ? result.message
          : result.ok
            ? "Live authorization granted."
            : "Live authorization refused.",
      );
      await load();
    } catch (err) {
      if (op !== operation.current) {
        return;
      }
      setFeedback(`Grant failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      if (op === operation.current) {
        inFlight.current = false;
        setPending(false);
      }
    }
  }, [answeredNow, client, confirmation, hours, load, pair, paperOnly, requiredConfirm, venue]);

  const handleRevoke = useCallback(async (grant: LiveAuthorizationGrant): Promise<void> => {
    if (
      inFlight.current ||
      !answeredNow() ||
      paperOnly ||
      typeof client.revokeLiveAuthorization !== "function"
    ) {
      return;
    }
    const op = ++operation.current;
    inFlight.current = true;
    setPending(true);
    setFeedback(null);
    try {
      const result = await client.revokeLiveAuthorization(grant.venue, grant.pair);
      if (op !== operation.current) {
        return;
      }
      setFeedback(
        typeof result.message === "string"
          ? result.message
          : result.ok
            ? "Live authorization revoked."
            : "Revoke refused.",
      );
      await load();
    } catch (err) {
      if (op !== operation.current) {
        return;
      }
      setFeedback(`Revoke failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      if (op === operation.current) {
        inFlight.current = false;
        setPending(false);
      }
    }
  }, [answeredNow, client, load, paperOnly]);

  return (
    <div className="kbot-ops__live-auth" data-testid="ops-live-authorization">
      <div className="kbot-ops__live-auth-head">
        <h3 className="kbot-ops__panel-title">{PANEL_TITLE}</h3>
        <button
          type="button"
          className="kbot-ops__live-auth-refresh"
          data-testid="ops-live-auth-refresh"
          disabled={pending || loading}
          aria-busy={loading || undefined}
          onClick={() => {
            void load();
          }}
        >
          {loading ? "Loading…" : RETRY_TEXT}
        </button>
      </div>

      {loading && view === null ? (
        <p className="kbot-ops__live-auth-status" data-testid="ops-live-auth-loading">
          {LOADING_TEXT}
        </p>
      ) : null}

      {error !== null ? (
        <p className="kbot-ops__live-auth-error" role="alert" data-testid="ops-live-auth-error">
          {LOAD_ERROR_PREFIX} ({error})
        </p>
      ) : null}

      {showUnverified ? (
        <p
          className="kbot-ops__live-auth-paper-only"
          role="status"
          data-testid="ops-live-auth-unverified"
        >
          {UNVERIFIED_RELEASE_MESSAGE}
        </p>
      ) : null}

      {view !== null ? (
        <>
          {showUnverified ? null : paperOnly ? (
            <p
              className="kbot-ops__live-auth-paper-only"
              role="status"
              data-testid="ops-live-auth-paper-only"
            >
              <span data-testid="ops-live-auth-paper-only-heading">
                {PAPER_ONLY_LIVE_AUTH_HEADING}
              </span>{" "}
              <span data-testid="ops-live-auth-paper-only-reason">
                {view.release_policy_message ?? PAPER_ONLY_REASON_FALLBACK}
              </span>
            </p>
          ) : (
            <LiveRiskDisclosure
              message={view.release_policy_message}
              data-testid="ops-live-auth-live-risk"
            />
          )}

          {view.authorization.unreadable && (
            <p role="alert">A saved grant could not be read or has expired. Grant that market again.</p>
          )}
          <div className="kbot-ops__live-auth-status" data-testid="ops-live-auth-status">
            {!view.authorization.active || view.authorization.grants.length === 0
              ? EMPTY_TEXT
              : view.authorization.grants.map((grant) => {
                  const legacyExpiry = view.authorization.grants.length === 1 ? view.authorization.expires_at : null;
                  const market = `${grant.venue} ${grant.pair}`;
                  return (
                    <div key={JSON.stringify([grant.venue, grant.pair])}>
                      Authorized: {market} until {formatExpiry(grant.expires_at ?? legacyExpiry)}{" "}
                      <button
                        type="button"
                        className="kbot-ops__live-auth-revoke"
                        data-testid="ops-live-auth-revoke"
                        aria-label={`${REVOKE_LABEL} for ${market}`}
                        disabled={controlsDisabled}
                        aria-busy={pending || undefined}
                        onClick={() => void handleRevoke(grant)}
                      >
                        {REVOKE_LABEL}
                      </button>
                    </div>
                  );
                })}
          </div>

          <div className="kbot-ops__live-auth-form" data-testid="ops-live-auth-form">
            <div className="kbot-ops__live-auth-row">
              <label className="kbot-ops__live-auth-label" htmlFor="ops-live-auth-venue">
                {VENUE_LABEL}
              </label>
              <select
                id="ops-live-auth-venue"
                data-testid="ops-live-auth-venue"
                value={venue}
                disabled={controlsDisabled}
                onChange={(event) => {
                  const next = event.target.value;
                  if (!isQualifiedLiveVenue(next)) {
                    return;
                  }
                  setVenue(next);
                  setPair(defaultPairForVenue(next));
                }}
              >
                {QUALIFIED_LIVE_VENUES.map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
            </div>
            <div className="kbot-ops__live-auth-row">
              <label className="kbot-ops__live-auth-label" htmlFor="ops-live-auth-pair">
                {PAIR_LABEL}
              </label>
              <select
                id="ops-live-auth-pair"
                data-testid="ops-live-auth-pair"
                value={pair}
                disabled={controlsDisabled}
                onChange={(event) => setPair(event.target.value)}
              >
                {pairOptionsForVenue(venue).map((option) => (
                  <option key={option.venueSymbol} value={option.venueSymbol}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="kbot-ops__live-auth-row">
              <label className="kbot-ops__live-auth-label" htmlFor="ops-live-auth-hours">
                {EXPIRY_LABEL}
              </label>
              <input
                id="ops-live-auth-hours"
                data-testid="ops-live-auth-hours"
                type="number"
                min={1}
                step={1}
                value={hours}
                disabled={controlsDisabled}
                onChange={(event) => setHours(event.target.value)}
              />
            </div>
            <div className="kbot-ops__live-auth-row">
              <label className="kbot-ops__live-auth-label" htmlFor="ops-live-auth-confirm">
                {CONFIRM_LABEL}
              </label>
              <input
                id="ops-live-auth-confirm"
                data-testid="ops-live-auth-confirm"
                type="text"
                value={confirmation}
                disabled={controlsDisabled}
                autoComplete="off"
                spellCheck={false}
                onChange={(event) => setConfirmation(event.target.value)}
                placeholder={requiredConfirm}
              />
            </div>
            <div className="kbot-ops__live-auth-buttons">
              <button
                type="button"
                className="kbot-ops__live-auth-grant"
                data-testid="ops-live-auth-grant"
                disabled={
                  controlsDisabled ||
                  confirmation.trim() !== requiredConfirm ||
                  venue.trim() === "" ||
                  pair.trim() === ""
                }
                aria-busy={pending || undefined}
                onClick={() => {
                  void handleGrant();
                }}
              >
                {GRANT_LABEL}
              </button>
              {(!view.authorization.active || view.authorization.grants.length === 0) && (
                <button type="button" className="kbot-ops__live-auth-revoke" data-testid="ops-live-auth-revoke" disabled>
                  {REVOKE_LABEL}
                </button>
              )}
            </div>
          </div>

          {feedback !== null ? (
            <p className="kbot-ops__live-auth-feedback" role="status" data-testid="ops-live-auth-feedback">
              {feedback}
            </p>
          ) : null}

          <p className="kbot-ops__live-auth-helper">{HELPER_TEXT}</p>
        </>
      ) : null}
    </div>
  );
}

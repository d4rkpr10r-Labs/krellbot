/**
 * Live arm + confirm (M20.1) — Deploy/Operations.
 * Contract: KRELL-SIGNAL-20261010.
 *
 * End-to-end workstation live arm on each qualified live venue
 * (`QUALIFIED_LIVE_VENUES`): choose the venue, type LIVE, then `live.arm`.
 * Choosing another venue drops the typed LIVE and any verdict, so LIVE is
 * always typed for the venue shown. Honest paper-only refusals leave every
 * control disabled, the venue choice included. Once the
 * engine says the release allows live trading, the live risk disclosure and
 * the site's risk page show above the confirm form. No CLI stdin path.
 * Fake-transport CI covers the command; this panel never places a real
 * order by itself.
 *
 * A read belongs to the shell session it was made in. When the shell starts a
 * new session, the panel drops its read, its disclosure and the typed LIVE,
 * ignores any reply still on its way from the old session (a read or an arm),
 * and reads again. The form stays disabled until the release and the panel's
 * own read have both been answered for the current session.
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
import {
  QUALIFIED_LIVE_VENUES,
  type QualifiedLiveVenue,
} from "../../markets/qualifiedLiveVenues";
import { LiveRiskDisclosure } from "../../release/LiveRiskDisclosure";
import {
  PAPER_ONLY_LIVE_ARM_HEADING,
  PAPER_ONLY_REASON_FALLBACK,
  PAPER_ONLY_UNREAD_ARM_MESSAGE,
  UNVERIFIED_RELEASE_MESSAGE,
} from "../../release/releaseCopy";
import { useReleasePolicy } from "../../release/ReleasePolicyProvider";
import { whenSessionReady } from "../../api/sessionReady";
import { getCsrf } from "../../session";
import "./LiveArmConfirm.signal.css";

export type LiveArmConfirmResult = {
  schema_version?: string;
  code?: string;
  ok?: boolean;
  message?: string;
  effect?: string;
  detail?: string;
  venue?: string;
  pair?: string;
};

export type LiveArmConfirmAuthView = {
  release_policy?: string;
  release_policy_code?: string;
  release_policy_message?: string | null;
  confirmation_required?: string;
};

export type LiveArmConfirmClient = {
  getLiveAuthorization?(): Promise<LiveArmConfirmAuthView>;
  armLive?(
    revisionId: string,
    venue: string,
    confirmation: string,
  ): Promise<LiveArmConfirmResult>;
};

const PANEL_TITLE = "Live arm";
const HELPER_TEXT =
  "Arms one strategy on the venue you choose after you type LIVE below. Grant live authorization on Operations first, for the same venue and pair. You confirm here; nothing asks again in a terminal.";
const CONFIRM_LABEL = "Type LIVE to confirm";
const DEFAULT_VENUE: QualifiedLiveVenue = "kraken";
const REQUIRED_CONFIRM = "LIVE";

export type LiveArmConfirmProps = {
  client?: LiveArmConfirmClient;
};

async function defaultLoadAuth(): Promise<LiveArmConfirmAuthView> {
  // A deep link mounts Deploy before the page's session is up: the read waits for it.
  await whenSessionReady();
  const response = await fetch("/api/v1/operations/live-authorization", {
    method: "GET",
    credentials: "include",
    headers: { "X-Krellbot-CSRF": getCsrf() },
  });
  if (!response.ok) {
    throw new Error(`live authorization failed: ${response.status}`);
  }
  return (await response.json()) as LiveArmConfirmAuthView;
}

async function defaultArmLive(
  revisionId: string,
  venue: string,
  confirmation: string,
): Promise<LiveArmConfirmResult> {
  const response = await fetch("/api/v1/commands", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({
      schema_version: "1",
      command: "live.arm",
      payload: {
        venue,
        revision_id: revisionId,
        mode: "live",
        confirmation,
      },
    }),
  });
  let body: LiveArmConfirmResult = {};
  try {
    body = (await response.json()) as LiveArmConfirmResult;
  } catch {
    body = {};
  }
  if (!response.ok) {
    return {
      schema_version: typeof body.schema_version === "string" ? body.schema_version : "1",
      code: typeof body.code === "string" ? body.code : `http_${response.status}`,
      ok: false,
      effect: typeof body.effect === "string" ? body.effect : "refused",
      message:
        typeof body.message === "string"
          ? body.message
          : typeof body.detail === "string"
            ? body.detail
            : `live.arm refused: ${response.status}`,
      detail: typeof body.detail === "string" ? body.detail : undefined,
      venue: typeof body.venue === "string" ? body.venue : undefined,
      pair: typeof body.pair === "string" ? body.pair : undefined,
    };
  }
  return body;
}

export function LiveArmConfirm({ client }: LiveArmConfirmProps): JSX.Element {
  const release = useReleasePolicy();
  // Read at load time, so a later flag read does not reload the panel.
  const releaseRef = useRef(release);
  releaseRef.current = release;
  const [auth, setAuth] = useState<LiveArmConfirmAuthView | null>(null);
  // The read failed, and the shell has not read the release since it
  // reconnected: neither posture is claimed.
  const [releaseUnverified, setReleaseUnverified] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [venue, setVenue] = useState<QualifiedLiveVenue>(DEFAULT_VENUE);
  const [revisionId, setRevisionId] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<LiveArmConfirmResult | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const requestRef = useRef(0);
  const intent = useRef(0);
  // The session the panel's read was answered in; null until one is.
  const [authSession, setAuthSession] = useState<number | null>(null);
  const authSessionRef = useRef<number | null>(null);
  const seenSession = useRef(release.session);

  const load = useCallback(async (): Promise<void> => {
    const requestId = ++requestRef.current;
    const session = releaseRef.current.session;
    setLoading(true);
    setLoadError(null);
    try {
      const loader =
        client?.getLiveAuthorization !== undefined
          ? client.getLiveAuthorization.bind(client)
          : defaultLoadAuth;
      const next = await loader();
      if (requestId !== requestRef.current || session !== releaseRef.current.session) {
        return;
      }
      setAuth(next);
      authSessionRef.current = session;
      setAuthSession(session);
      setReleaseUnverified(false);
    } catch (err) {
      if (requestId !== requestRef.current || session !== releaseRef.current.session) {
        return;
      }
      setLoadError(err instanceof Error ? err.message : String(err));
      // Unread: the controls stay disabled, and the release copy follows
      // what the app already knows about the release.
      setAuth(
        releaseRef.current.paperOnly
          ? {
              release_policy: "paper_only",
              release_policy_code: "live_disabled_paper_only_release",
              release_policy_message: PAPER_ONLY_UNREAD_ARM_MESSAGE,
              confirmation_required: REQUIRED_CONFIRM,
            }
          : {
              release_policy: "live_allowed",
              release_policy_message: releaseRef.current.message,
              confirmation_required: REQUIRED_CONFIRM,
            },
      );
      setReleaseUnverified(releaseRef.current.unverified);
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
    // A new session: the read, its disclosure and any reply still on its way
    // belong to the session the shell left.
    intent.current += 1;
    authSessionRef.current = null;
    setAuthSession(null);
    setAuth(null);
    setReleaseUnverified(false);
    setLoadError(null);
    setResult(null);
    setErrorMessage(null);
    setPending(false);
    // The typed LIVE confirmed what the old engine said.
    setConfirmation("");
    void load();
  }, [release.session, load]);

  /** Both the release and this panel's read were answered for the current session. */
  const answeredNow = (): boolean =>
    releaseRef.current.sessionVerified && authSessionRef.current === releaseRef.current.session;

  // Since a new session, until the release is answered for it: claim neither posture.
  const reconnecting = release.session > 0 && !release.sessionVerified;
  const showUnverified = reconnecting || (auth?.release_policy === "paper_only" && releaseUnverified);
  const paperOnly = auth?.release_policy === "paper_only";
  const liveAllowed = auth?.release_policy === "live_allowed";
  const requiredConfirm = auth?.confirmation_required ?? REQUIRED_CONFIRM;
  const confirmReady = confirmation.trim() === requiredConfirm;
  const answered = release.sessionVerified && authSession === release.session;
  const controlsDisabled = paperOnly || !answered || loadError !== null || pending || loading;

  const invalidate = (): void => {
    intent.current += 1;
    setResult(null);
    setErrorMessage(null);
  };

  const handleVenueChange = (event: ChangeEvent<HTMLSelectElement>): void => {
    const next = QUALIFIED_LIVE_VENUES.find((id) => id === event.target.value);
    if (next === undefined) {
      return;
    }
    invalidate();
    setVenue(next);
    // The typed LIVE confirmed an arm on the venue chosen when it was typed.
    setConfirmation("");
  };

  const handleRevisionChange = (event: ChangeEvent<HTMLInputElement>): void => {
    invalidate();
    setRevisionId(event.target.value);
  };

  const handleConfirmChange = (event: ChangeEvent<HTMLInputElement>): void => {
    invalidate();
    setConfirmation(event.target.value);
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    if (controlsDisabled || !answeredNow() || !confirmReady || revisionId.trim() === "") {
      return;
    }
    const submittedIntent = ++intent.current;
    setPending(true);
    setResult(null);
    setErrorMessage(null);
    try {
      const arm =
        client?.armLive !== undefined ? client.armLive.bind(client) : defaultArmLive;
      const verdict = await arm(revisionId.trim(), venue, confirmation.trim());
      if (intent.current !== submittedIntent) {
        return;
      }
      setResult(verdict);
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

  const verdictModifier =
    result?.ok === true
      ? "kbot-feature__live-arm-confirm-root__result-line--ok"
      : "kbot-feature__live-arm-confirm-root__result-line--refused";

  return (
    <section
      className="kbot-feature__live-arm-confirm-root"
      role="region"
      aria-label={PANEL_TITLE}
      data-testid="live-arm-confirm-panel"
    >
      <header className="kbot-feature__live-arm-confirm-root__head">
        <h2 className="kbot-feature__live-arm-confirm-root__title">{PANEL_TITLE}</h2>
        <button
          type="button"
          className="kbot-feature__live-arm-confirm-root__refresh"
          data-testid="live-arm-confirm-refresh"
          disabled={pending || loading}
          aria-busy={loading || undefined}
          onClick={() => {
            void load();
          }}
        >
          {loading ? "Loading…" : "Retry"}
        </button>
      </header>

      {showUnverified ? (
        <p
          className="kbot-feature__live-arm-confirm-root__paper-only"
          role="status"
          data-testid="live-arm-confirm-unverified"
        >
          {UNVERIFIED_RELEASE_MESSAGE}
        </p>
      ) : paperOnly ? (
        <p
          className="kbot-feature__live-arm-confirm-root__paper-only"
          role="status"
          data-testid="live-arm-confirm-paper-only"
        >
          <span data-testid="live-arm-confirm-paper-only-heading">
            {PAPER_ONLY_LIVE_ARM_HEADING}
          </span>{" "}
          <span data-testid="live-arm-confirm-paper-only-reason">
            {auth?.release_policy_message ?? PAPER_ONLY_REASON_FALLBACK}
          </span>
        </p>
      ) : null}

      {liveAllowed && !showUnverified ? (
        <LiveRiskDisclosure
          message={auth?.release_policy_message}
          data-testid="live-arm-confirm-live-risk"
        />
      ) : null}

      {loadError !== null ? (
        <p
          className="kbot-feature__live-arm-confirm-root__error"
          role="alert"
          data-testid="live-arm-confirm-load-error"
        >
          Could not load live authorization — check the workstation is running. ({loadError})
        </p>
      ) : null}

      <form
        className="kbot-feature__live-arm-confirm-root__form"
        onSubmit={(event) => {
          void handleSubmit(event);
        }}
      >
        <label
          className="kbot-feature__live-arm-confirm-root__field"
          htmlFor="live-arm-confirm-venue"
        >
          Venue
          <select
            id="live-arm-confirm-venue"
            className="kbot-feature__live-arm-confirm-root__input"
            data-testid="live-arm-confirm-venue"
            value={venue}
            disabled={controlsDisabled}
            onChange={handleVenueChange}
          >
            {QUALIFIED_LIVE_VENUES.map((id) => (
              <option key={id} value={id}>
                {id}
              </option>
            ))}
          </select>
        </label>
        <label
          className="kbot-feature__live-arm-confirm-root__field"
          htmlFor="live-arm-confirm-revision"
        >
          Revision ID
          <input
            id="live-arm-confirm-revision"
            className="kbot-feature__live-arm-confirm-root__input"
            data-testid="live-arm-confirm-revision"
            value={revisionId}
            disabled={controlsDisabled}
            onChange={handleRevisionChange}
          />
        </label>
        <label
          className="kbot-feature__live-arm-confirm-root__field"
          htmlFor="live-arm-confirm-live"
        >
          {CONFIRM_LABEL}
          <input
            id="live-arm-confirm-live"
            className="kbot-feature__live-arm-confirm-root__input"
            data-testid="live-arm-confirm-live"
            type="text"
            value={confirmation}
            disabled={controlsDisabled}
            autoComplete="off"
            spellCheck={false}
            placeholder={requiredConfirm}
            onChange={handleConfirmChange}
          />
        </label>
        <button
          type="submit"
          className="kbot-feature__live-arm-confirm-root__action"
          data-testid="live-arm-confirm-submit"
          disabled={controlsDisabled || !confirmReady || revisionId.trim() === ""}
          aria-busy={pending || undefined}
        >
          Arm live
        </button>
      </form>

      {result !== null ? (
        <div
          className="kbot-feature__live-arm-confirm-root__result"
          data-testid="live-arm-confirm-result"
        >
          <p
            className={
              "kbot-feature__live-arm-confirm-root__result-line " + verdictModifier
            }
          >
            code: {result.code ?? "unknown"}
          </p>
          <p
            className={
              "kbot-feature__live-arm-confirm-root__result-line " + verdictModifier
            }
          >
            ok: {result.ok === true ? "true" : "false"}
          </p>
          <p className="kbot-feature__live-arm-confirm-root__result-line">
            message: {result.message}
          </p>
          {result.venue !== undefined ? (
            <p className="kbot-feature__live-arm-confirm-root__result-line kbot-feature__live-arm-confirm-root__result-line--tech">
              venue: {result.venue}
            </p>
          ) : null}
          {result.pair !== undefined ? (
            <p className="kbot-feature__live-arm-confirm-root__result-line kbot-feature__live-arm-confirm-root__result-line--tech">
              pair: {result.pair}
            </p>
          ) : null}
        </div>
      ) : null}

      {errorMessage !== null ? (
        <p
          className="kbot-feature__live-arm-confirm-root__error"
          role="alert"
          data-testid="live-arm-confirm-error"
        >
          {errorMessage}
        </p>
      ) : null}

      <p className="kbot-feature__live-arm-confirm-root__helper">{HELPER_TEXT}</p>
    </section>
  );
}

/**
 * Shared AI connection copy and status (M38.13), and the ChatGPT re-sign-in
 * form (M38.23).
 *
 * Connecting a new model is the connect wizard's job
 * (`features/ai-connect/ConnectWizard.tsx`, M39.11), on the Krell tab, in
 * first run and in Settings → AI model. What stays here:
 *
 * - The copy and status line both use: the capability line, the Claude
 *   note, the loopback hint, the sign-in notes and the egress disclosure.
 * - `AiConnectForm`, which signs an existing ChatGPT connection in again
 *   (its saved account and registration) from Settings → AI model. It uses
 *   the same sign-in hook as the wizard, so its start, waiting, cancel and
 *   done pattern is the M38.23 one. A sign-in that did not allow ChatGPT plan
 *   use is kept but not probed. A connection's first plan-enabled sign-in
 *   shows "You're using your ChatGPT plan" once; the engine remembers that
 *   it was shown. The buttons are text labels: no OpenAI logo asset ships
 *   with Krellbot (owner branding review).
 */
import { useId, useState, type JSX } from "react";
import {
  activateConnection,
  listConnections,
  markChatgptWelcome,
  probeConnection,
  type AiCapability,
  type AiChatgptAccount,
  type AiConnection,
  type AiProbe,
  type AiProvider,
} from "./aiClient";
import { SIGNIN_COPY, useAiSignin } from "../ai-connect/useAiSignin";

export { SIGNIN_POLL_MS } from "../ai-connect/useAiSignin";

export const CLAUDE_NOTE =
  "Use an Anthropic API key, or use Krellbot from Claude Desktop or Claude Code through MCP (Settings → Agents & limits).";

export const LOOPBACK_HINT =
  "Plain http:// works only for this computer (127.0.0.1, localhost or ::1). Other endpoints need https://.";

export const SIGNIN_NOTE =
  "Or sign in with OpenRouter: Krellbot opens OpenRouter in a new tab, and the key OpenRouter returns goes straight to your keychain.";
export const CHATGPT_NOTE =
  "Or continue with ChatGPT to use your ChatGPT plan instead of an API key. Krellbot opens OpenAI's sign-in in a new tab, and the sign-in is kept in your keychain.";
export const CHATGPT_PLAN_DISABLED =
  "You signed in with ChatGPT, but ChatGPT plan use was not allowed, so Krell cannot use this connection. Choose Continue with ChatGPT again and allow plan use, or use an OpenAI API key instead.";
const CHATGPT_REAUTH_SIGNIN =
  "This ChatGPT sign-in has ended. Continue with ChatGPT to sign in again with the same account.";
const CHATGPT_REAUTH_PLAN =
  "ChatGPT plan use is not allowed for this sign-in. Continue with ChatGPT and allow it, or connect an OpenAI API key instead.";
export const CHATGPT_WELCOME_TITLE = "You're using your ChatGPT plan";
export const CHATGPT_WELCOME_BODY =
  "Krell's requests on this connection use your ChatGPT plan. You can review and manage that usage in ChatGPT settings.";

/**
 * "Continue as <email>" for a saved account. When the email would not tell
 * two saved accounts apart (the same email, or none), a short suffix from the
 * account's random id, stable across reloads, makes each label distinct.
 */
export function continueAsLabel(account: AiChatgptAccount, all: readonly AiChatgptAccount[]): string {
  const twins = all.filter((other) => other.id !== account.id && other.email === account.email);
  if (account.email && twins.length === 0) return `Continue as ${account.email}`;
  const short = account.id.slice(0, 6);
  const suffix = twins.some((other) => other.id.slice(0, 6) === short) ? account.id : short;
  return account.email
    ? `Continue as ${account.email} (${suffix})`
    : `Continue as saved ChatGPT account ${suffix}`;
}

export const COPY_TOOLS = "Ready for Krell";
const COPY_CHAT_ONLY = "Chat only: Krell can explain but not use tools";
const COPY_UNPROBED = "Not known yet: re-check";
const COPY_FAILED_FALLBACK = "The last check failed. Re-check to try again.";

/** Status line for a probe result. `failed` shows the server's message. */
export function capabilityCopy(
  capability: AiCapability,
  message?: string,
): string {
  switch (capability) {
    case "tools":
      return COPY_TOOLS;
    case "chat_only":
      return COPY_CHAT_ONLY;
    case "failed":
      return message || COPY_FAILED_FALLBACK;
    default:
      return COPY_UNPROBED;
  }
}

export function AiCapabilityStatus(props: {
  capability: AiCapability;
  message?: string;
}): JSX.Element {
  return (
    <p
      className={
        props.capability === "failed"
          ? "kbot-settings__error"
          : "kbot-settings__card-copy"
      }
      role="status"
      data-testid={`ai-capability-${props.capability}`}
    >
      {capabilityCopy(props.capability, props.message)}
    </p>
  );
}

function hostOf(url: string): string | null {
  try {
    const host = new URL(url).hostname;
    return host ? host.replace(/^\[|\]$/g, "") : null;
  } catch {
    return null;
  }
}

/** Where Krell's conversation goes, before anything is connected. */
export function disclosureFor(provider: AiProvider, baseUrl: string): string {
  const host = provider.custom ? hostOf(baseUrl.trim()) : hostOf(provider.baseUrl ?? "");
  const where = host
    ? `${provider.label} (${host})`
    : "the endpoint you enter below";
  return `Your conversation with Krell and the Krellbot data she reads are sent to ${where}. Nothing is sent to krellbot.dev.`;
}

/** "You're using your ChatGPT plan", shown once in place of the form until Got it. */
export function ChatgptWelcome(props: { titleId: string; onGotIt(): void }): JSX.Element {
  return (
    <div
      className="kbot-settings__welcome"
      role="dialog"
      aria-labelledby={props.titleId}
      data-testid="ai-chatgpt-welcome"
    >
      <h3 className="kbot-settings__welcome-title" id={props.titleId}>
        {CHATGPT_WELCOME_TITLE}
      </h3>
      <p className="kbot-settings__card-copy">{CHATGPT_WELCOME_BODY}</p>
      <button
        type="button"
        className="kbot-settings__btn kbot-settings__btn--primary"
        onClick={props.onGotIt}
        autoFocus
      >
        Got it
      </button>
    </div>
  );
}

export type AiConnectFormProps = {
  /** The ChatGPT connection to sign in again (its saved account and registration). */
  reauth: AiConnection;
  /**
   * Fires only when Krell is ready on this connection: its capability is
   * `tools` or `chat_only` AND it is the active connection (just
   * auto-activated, or already active).
   */
  onConnected(conn: AiConnection): void;
  /** Fires once the sign-in stored the connection again, whatever its check said. */
  onAdded?(
    conn: AiConnection,
    probe: { capability: AiCapability; message: string },
  ): void;
  onCancel?(): void;
};

/** Sign an existing ChatGPT connection in again (Settings → AI model). */
export function AiConnectForm(props: AiConnectFormProps): JSX.Element {
  const { onConnected, onAdded, onCancel, reauth } = props;
  const ids = useId();
  const [probe, setProbe] = useState<AiProbe | null>(null);
  // A ChatGPT sign-in that did not allow plan use.
  const [planNote, setPlanNote] = useState<string | null>(null);
  // "You're using your ChatGPT plan", waiting for Got it.
  const [welcome, setWelcome] = useState<{ connectionId: string; done(): void } | null>(null);
  const signin = useAiSignin(finishSignin);
  const error = signin.error;
  const setError = signin.setError;

  /** Show the probe, auto-activate a usable connection when none is active, then report it. */
  async function finishAdded(added: { connection: AiConnection; probe: AiProbe }): Promise<void> {
    setProbe(added.probe);
    let conn = added.connection;
    let ready = false;
    if (conn.capability === "tools" || conn.capability === "chat_only") {
      const current = await listConnections();
      if (!current.ok) {
        setError(`${current.message} (${current.code})`);
      } else if (current.active === null) {
        const activated = await activateConnection(conn.id);
        if (activated.ok) {
          conn = activated.connection;
          ready = true;
        } else {
          setError(`${activated.message} (${activated.code})`);
        }
      } else if (current.active === conn.id) {
        conn = { ...conn, active: true };
        ready = true;
      }
    }
    onAdded?.(conn, added.probe);
    if (ready) onConnected(conn);
  }

  async function storedConnection(connectionId: string): Promise<AiConnection | undefined> {
    const listed = await listConnections();
    return listed.ok ? listed.connections.find((c) => c.id === connectionId) : undefined;
  }

  function showWelcome(connectionId: string): Promise<void> {
    return new Promise((done) => setWelcome({ connectionId, done }));
  }

  /**
   * The sign-in stored the connection: probe it and finish. A sign-in
   * without plan use is not probed (the engine would refuse it); a
   * connection's first plan-enabled sign-in shows the welcome first.
   */
  async function finishSignin(
    connectionId: string,
    plan: "enabled" | "disabled" | null,
    isLive: () => boolean,
  ): Promise<void> {
    if (plan === "disabled") {
      setPlanNote(CHATGPT_PLAN_DISABLED);
      const stored = await storedConnection(connectionId);
      if (stored && isLive()) {
        onAdded?.(stored, { capability: stored.capability, message: CHATGPT_PLAN_DISABLED });
      }
      return;
    }
    const probed = await probeConnection(connectionId);
    if (!isLive()) return;
    if (!probed.ok) setError(`${probed.message} (${probed.code})`);
    const stored = probed.ok
      ? probed.connection
      : plan === "enabled"
        ? await storedConnection(connectionId)
        : undefined;
    if (stored?.chatgpt?.welcome && isLive()) {
      await showWelcome(connectionId);
      if (!isLive()) return;
    }
    if (probed.ok) {
      const chatgpt = probed.connection.chatgpt;
      await finishAdded({
        ...probed,
        connection: { ...probed.connection, chatgpt: chatgpt && { ...chatgpt, welcome: false } },
      });
      return;
    }
    const known = stored ?? (await storedConnection(connectionId));
    if (known && isLive()) {
      onAdded?.(known, { capability: "unprobed", message: probed.message });
    }
  }

  async function gotIt(): Promise<void> {
    if (!welcome) return;
    const { connectionId, done } = welcome;
    const marked = await markChatgptWelcome(connectionId);
    if (!marked.ok) setError(`${marked.message} (${marked.code})`);
    setWelcome(null);
    done();
  }

  function start(): void {
    setProbe(null);
    setPlanNote(null);
    void signin.start({ kind: "chatgpt", connectionId: reauth.id });
  }

  const locked = signin.busy || signin.flow !== null;

  return (
    <div className="kbot-settings__card" data-testid="ai-chatgpt-reauth">
      {welcome ? (
        <ChatgptWelcome titleId={`${ids}-welcome-title`} onGotIt={() => void gotIt()} />
      ) : (
        <>
          <p className="kbot-settings__card-copy">
            {reauth.chatgpt?.plan === "disabled" ? CHATGPT_REAUTH_PLAN : CHATGPT_REAUTH_SIGNIN}
          </p>
          {signin.unavailable.chatgpt ? (
            <p className="kbot-settings__card-copy" data-testid="ai-signin-unavailable">
              {signin.unavailable.chatgpt}
            </p>
          ) : null}
          {signin.flow ? (
            <SigninWaiting
              kind={signin.flow.kind}
              authorizeUrl={signin.flow.authorizeUrl}
              onStop={signin.busy ? undefined : () => void signin.stopWaiting()}
            />
          ) : null}
          {error ? (
            <p className="kbot-settings__error" role="alert">
              {error}
            </p>
          ) : null}
          {planNote ? (
            <p className="kbot-settings__card-copy" role="status" data-testid="ai-chatgpt-plan-disabled">
              {planNote}
            </p>
          ) : null}
          {probe ? <AiCapabilityStatus capability={probe.capability} message={probe.message} /> : null}
          <div className="kbot-settings__inline-actions">
            <button
              type="button"
              className="kbot-settings__btn"
              data-oai-siwc-button=""
              onClick={start}
              disabled={locked || signin.unavailable.chatgpt !== undefined}
            >
              Continue with ChatGPT
            </button>
            {onCancel ? (
              <button
                type="button"
                className="kbot-settings__btn"
                onClick={onCancel}
                disabled={signin.busy}
              >
                Cancel
              </button>
            ) : null}
          </div>
        </>
      )}
    </div>
  );
}

/** "Waiting for …" with the page to open again, and Stop waiting when it can stop. */
export function SigninWaiting(props: {
  kind: "openrouter" | "chatgpt";
  authorizeUrl: string;
  onStop?: () => void;
}): JSX.Element {
  return (
    <div data-testid="ai-signin-waiting">
      <p className="kbot-settings__card-copy" role="status">
        {SIGNIN_COPY[props.kind].waiting}
      </p>
      <div className="kbot-settings__inline-actions">
        <a
          className="kbot-settings__link-btn"
          href={props.authorizeUrl}
          target="_blank"
          rel="noopener noreferrer"
        >
          {SIGNIN_COPY[props.kind].open}
        </a>
        {props.onStop ? (
          <button type="button" className="kbot-settings__link-btn" onClick={props.onStop}>
            Stop waiting
          </button>
        ) : null}
      </div>
    </div>
  );
}

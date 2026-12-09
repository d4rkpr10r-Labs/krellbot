/**
 * One-time loopback session for the wizard and the shell.
 *
 * The bootstrap meta is single-use. Cold open used to redeem it only
 * inside WorkstationShell, so the wizard's starter and paper calls
 * were refused. Callers share one in-flight redeem. A failed start can
 * be retried without a reload (KQ-04).
 */
import { recoverCsrf, redeemBootstrap } from "./session";

const BOOTSTRAP_META = "krellbot-bootstrap";

let inflight: Promise<boolean> | null = null;

function consumeBootstrapToken(): string | null {
  if (typeof document === "undefined") {
    return null;
  }
  const meta = document.querySelector(`meta[name="${BOOTSTRAP_META}"]`);
  if (meta === null) {
    return null;
  }
  const token = meta.getAttribute("content") ?? "";
  meta.remove();
  return token;
}

function track(run: Promise<boolean>): Promise<boolean> {
  const shared = run.finally(() => {
    if (inflight === shared) {
      inflight = null;
    }
  });
  inflight = shared;
  return shared;
}

async function redeemToken(token: string): Promise<boolean> {
  try {
    await redeemBootstrap(token);
    return true;
  } catch {
    return false;
  }
}

async function recoverOnly(): Promise<boolean> {
  try {
    return (await recoverCsrf()) === true;
  } catch {
    return false;
  }
}

/**
 * Redeem a present bootstrap meta immediately. Callers that arrive
 * after the meta is gone share that in-flight redeem instead of
 * recovering a session that does not exist yet.
 */
export function ensureLoopbackSession(): Promise<boolean> {
  const token = consumeBootstrapToken();
  if (token) {
    return track(redeemToken(token));
  }
  if (inflight) {
    return inflight;
  }
  return track(recoverOnly());
}

/** Whether a read of `/` came back as the shell's HTML page. */
function isShellPage(response: Response): boolean {
  const type = response.headers.get("Content-Type")?.split(";", 1)[0]?.trim().toLowerCase();
  return response.status === 200 && type === "text/html";
}

/** The one non-empty bootstrap token a shell page carries, if it carries exactly one. */
function shellTokenOf(html: string): string | null {
  // An inert parse: nothing is mounted, run or navigated.
  const parsed = new DOMParser().parseFromString(html, "text/html");
  const metas = parsed.querySelectorAll(`meta[name="${BOOTSTRAP_META}"]`);
  if (metas.length !== 1) {
    return null;
  }
  const token = metas[0]?.getAttribute("content")?.trim() ?? "";
  return token.length > 0 ? token : null;
}

/**
 * The bootstrap token a fresh read of the shell still carries. The server
 * serves it only until one redeem succeeds, so a start that failed before
 * redeeming can try again. Same-origin read, no redirects.
 */
async function unusedShellToken(): Promise<string | null> {
  try {
    const response = await fetch("/", {
      method: "GET",
      credentials: "include",
      cache: "no-store",
      redirect: "error",
    });
    if (!isShellPage(response)) {
      return null;
    }
    return shellTokenOf(await response.text());
  } catch {
    return null;
  }
}

async function retryOnce(): Promise<boolean> {
  if (await recoverOnly()) {
    return true;
  }
  const token = await unusedShellToken();
  if (token === null) {
    return false;
  }
  return redeemToken(token);
}

/**
 * Try the session again after `ensureLoopbackSession` resolved false.
 * Shares an in-flight attempt. Otherwise it re-reads an existing
 * session's CSRF, then redeems the shell's still-unused bootstrap token.
 * It never sends a command; callers send theirs only after `true`.
 */
export function retryLoopbackSession(): Promise<boolean> {
  const token = consumeBootstrapToken();
  if (token) {
    return track(redeemToken(token));
  }
  if (inflight) {
    return inflight;
  }
  return track(retryOnce());
}

/**
 * Why a session start failed, as far as this browser can tell:
 * - `no_session`: Krellbot answered, this browser has no session, and the
 *   shell offers no unused bootstrap token, so no retry here can work;
 * - `unreachable`: a network error, the deadline, or an answer other than
 *   403, so a retry may work later;
 * - `retryable`: the shell still offers an unused bootstrap token, or this
 *   browser's session answers now, so a retry can work.
 * A page off loopback (Tailscale Serve) is not classified at all.
 */
export type LoopbackSessionProblem = "no_session" | "unreachable";
export type LoopbackSessionProbe = LoopbackSessionProblem | "retryable";

/**
 * How long a session start may take before the screen says why it failed:
 * the same 10 s as the existing session's CSRF read (`recoverCsrf`).
 */
export const SESSION_START_DEADLINE_MS = 10000;

function onLoopbackPage(): boolean {
  try {
    const origin = new URL(location.origin);
    return origin.protocol === "http:" && ["127.0.0.1", "localhost"].includes(origin.hostname);
  } catch {
    return false;
  }
}

const PROBE_READ: RequestInit = {
  method: "GET",
  credentials: "include",
  cache: "no-store",
  redirect: "error",
};

async function readSessionProblem(signal: AbortSignal): Promise<LoopbackSessionProbe> {
  try {
    const shell = await fetch("/", { ...PROBE_READ, signal });
    if (!isShellPage(shell)) {
      return "unreachable";
    }
    // Only whether a token is on offer; its value is dropped here.
    if (shellTokenOf(await shell.text()) !== null) {
      return "retryable";
    }
    const session = await fetch("/api/v1/session/csrf", { ...PROBE_READ, signal });
    // The body would carry this session's CSRF: it is never read.
    void session.body?.cancel().catch(() => undefined);
    if (session.status === 403) {
      return "no_session";
    }
    return session.status === 200 ? "retryable" : "unreachable";
  } catch {
    return "unreachable";
  }
}

/**
 * Explain a failed session start without trying to start one. Two
 * same-origin GETs on a loopback page only: the shell (does it still offer
 * an unused bootstrap token?) and the session's CSRF read (403 or not). It
 * never redeems, stores, replays or returns a token, never reads the CSRF
 * body, and contacts nothing at all off loopback or once `budgetMs` is
 * spent. At the deadline it aborts its read and answers `unreachable`.
 * Off loopback it answers `null`: no classification, so each screen keeps
 * the notice and controls it shows for an unexplained failure.
 */
export function probeLoopbackSession(
  budgetMs: number = SESSION_START_DEADLINE_MS,
): Promise<LoopbackSessionProbe | null> {
  if (!onLoopbackPage()) {
    return Promise.resolve(null);
  }
  if (!(budgetMs > 0)) {
    return Promise.resolve("unreachable");
  }
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | null = null;
  const deadline = new Promise<LoopbackSessionProbe>((resolve) => {
    timer = setTimeout(() => {
      timer = null;
      controller.abort();
      resolve("unreachable");
    }, budgetMs);
  });
  return Promise.race([readSessionProblem(controller.signal), deadline]).finally(() => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  });
}

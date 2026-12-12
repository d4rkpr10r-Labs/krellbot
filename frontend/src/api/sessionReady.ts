/**
 * Session readiness for the loopback API's reads.
 *
 * A page the engine serves with its one-time bootstrap token starts its
 * loopback session on its first render: `App` calls `ensureLoopbackSession`,
 * which redeems the token, and the engine sets the session cookie in its
 * answer. A view opened by deep link (`/?view=krell`, `/?view=deployments`)
 * mounts on that same render, so a read it sends at once goes out before the
 * cookie is set, and the engine refuses it ("session required"). Opened from
 * the nav, a view usually mounts after that start has ended.
 *
 * `whenSessionReady` lets such a read wait for that start. It only watches
 * the CSRF token the page holds (`getCsrf`), which each way of starting or
 * recovering the session sets when the engine grants a session. It sends no
 * request: it never redeems a token, never reads, recovers or reconnects a
 * session, and never sets or clears the token, so the shell's account of the
 * session stays true. Starting the session again stays with the page's own
 * retry, recovery and reconnect. The engine's session, CSRF, origin and host
 * checks are unchanged.
 *
 * - A CSRF token is held: it answers true at once.
 * - The page was served without a bootstrap token (the engine serves it only
 *   until it is redeemed, so a reload or another tab usually has none): the
 *   page's start redeems nothing and sets no cookie, and a read carries the
 *   cookie the browser already holds. It answers false at once.
 * - The page is `SESSION_WAIT_DEADLINE_MS` old: it answers false at once, so
 *   a start that failed or never ended holds up no read made after that.
 * - Otherwise it looks for a token every `SESSION_POLL_MS`, and answers true
 *   when one appears, whoever set it, or false when the page reaches that
 *   age. It cannot tell a start that failed from one still on its way, so
 *   after a start that failed early, such a read waits until then.
 *
 * Whether the page was served with a bootstrap token is read once, when this
 * module is first evaluated: `main.tsx` imports the app, and with it every
 * view that reads through this module, before the first render takes the
 * token from the page.
 *
 * It never rejects. The caller sends its read either way, so a real refusal
 * is the engine's own answer, shown by the view as before; nothing here
 * retries a read or hides one.
 */
import { getCsrf } from "../session";

/** How old the page may be, in ms since its navigation began, while a read still waits. */
export const SESSION_WAIT_DEADLINE_MS = 10_000;

/** How often a waiting read looks for the session's CSRF token. */
export const SESSION_POLL_MS = 50;

const SERVED_WITH_BOOTSTRAP_TOKEN =
  typeof document !== "undefined" &&
  (document.querySelector('meta[name="krellbot-bootstrap"]')?.getAttribute("content") ?? "") !== "";

export function whenSessionReady(): Promise<boolean> {
  return new Promise<boolean>((resolve) => {
    const look = (): void => {
      if (getCsrf() !== "") {
        resolve(true);
        return;
      }
      const left = SESSION_WAIT_DEADLINE_MS - performance.now();
      if (!SERVED_WITH_BOOTSTRAP_TOKEN || left <= 0) {
        resolve(false);
        return;
      }
      setTimeout(look, Math.min(SESSION_POLL_MS, left));
    };
    look();
  });
}

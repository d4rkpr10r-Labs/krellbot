/**
 * Session readiness for the loopback API's reads.
 *
 * The page starts its loopback session on its first render (`App` calls
 * `ensureLoopbackSession`, which redeems the one-time bootstrap token). A
 * view opened by deep link (`/?view=krell`, `/?view=deployments`) mounts on
 * that same render, so a read it sends at once goes out before the engine
 * has set the session cookie, and the engine refuses it ("session
 * required"). Opened from the nav, the view mounts after the session is up.
 *
 * `whenSessionReady` lets such a read wait for that start. It only waits,
 * through `ensureLoopbackSession`; the engine's session, CSRF, origin and
 * host checks are unchanged.
 *
 * - A CSRF token is held: the session is up. It answers at once and sends
 *   nothing.
 * - Otherwise it shares the page's session start still on its way and
 *   answers with its outcome. With none on its way (the page's start ended
 *   without a session), `ensureLoopbackSession` reads the existing session's
 *   CSRF once (`GET /api/v1/session/csrf`), the read a reload makes, and
 *   keeps that token when the session cookie still names a session. Once
 *   the page's start has taken the bootstrap token, nothing here redeems a
 *   token, fetches the shell or sends a command.
 * - It stops waiting after `SESSION_WAIT_DEADLINE_MS`, the deadline the CSRF
 *   recovery read keeps, so a start the engine never answers cannot leave a
 *   view loading. The start itself is left alone and ends as it would have.
 *
 * It answers false when no session started in time, and never rejects. The
 * caller sends its read either way, so a real refusal is the engine's own
 * answer, shown by the view as before; nothing here retries a read or hides
 * one.
 */
import { ensureLoopbackSession } from "../loopbackSession";
import { getCsrf } from "../session";

/** The longest a read waits for the page's session before it is sent anyway. */
export const SESSION_WAIT_DEADLINE_MS = 10_000;

export function whenSessionReady(): Promise<boolean> {
  if (getCsrf() !== "") {
    return Promise.resolve(true);
  }
  let start: Promise<boolean>;
  try {
    start = ensureLoopbackSession();
  } catch {
    return Promise.resolve(false);
  }
  return new Promise<boolean>((resolve) => {
    const timer = setTimeout(() => {
      resolve(false);
    }, SESSION_WAIT_DEADLINE_MS);
    const answer = (ok: boolean): void => {
      clearTimeout(timer);
      resolve(ok);
    };
    start.then(
      (ok) => {
        answer(ok === true);
      },
      () => {
        answer(false);
      },
    );
  });
}
